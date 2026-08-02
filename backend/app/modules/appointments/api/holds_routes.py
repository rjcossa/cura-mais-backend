"""Slot-hold management (spec section 12)."""

from __future__ import annotations

import datetime
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Request
from fastapi.responses import JSONResponse

from app.core.envelope import ErrorEnvelope, success
from app.core.exceptions import PermissionDeniedError
from app.core.idempotency import get_idempotent_response, save_idempotent_response
from app.modules.appointments.api.deps import CurrentAuth, DbSession, flush_and_refresh, get_slot_hold_service
from app.modules.appointments.application.schemas import (
    CreateHoldRequest,
    HoldOut,
    HoldPricingOut,
    HoldSlotOut,
)
from app.modules.appointments.application.slot_hold_service import SlotHoldService
from app.modules.appointments.infrastructure.repositories import SqlAlchemySlotRepository
from app.modules.identity.domain.enums import PermissionCode

router = APIRouter(
    prefix="/appointments/holds", tags=["Appointments — Holds"], responses={401: {"model": ErrorEnvelope}}
)


def _require(auth: CurrentAuth, code: str) -> None:
    if code not in auth.claims.permissions:
        raise PermissionDeniedError()


@router.post("", summary="Create a temporary slot hold")
async def create_hold(
    request: Request,
    body: CreateHoldRequest,
    auth: CurrentAuth,
    db: DbSession,
    service: Annotated[SlotHoldService, Depends(get_slot_hold_service)],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
):
    _require(auth, PermissionCode.APPOINTMENT_HOLD_CREATE.value)

    raw_body = await request.body()
    if idempotency_key:
        # This is what actually makes hold creation idempotent end-to-end
        # (spec 34, 37.4's "Duplicate Idempotent Hold"): it replays the
        # *exact* original response, one-time token included — the
        # service's own `find_by_idempotency_key` fallback (see its
        # docstring) can't do that, since only the token's hash survives
        # past the original request.
        cached = await get_idempotent_response(db, "appointments.holds.create", idempotency_key, raw_body)
        if cached is not None:
            return JSONResponse(status_code=cached.status, content=cached.body)

    now = datetime.datetime.now(datetime.UTC)
    hold, token = await service.create_hold(
        slot_id=body.slot_id,
        booking_user_id=auth.user.id,
        patient_id=body.patient_id,
        participant_count=body.participant_count,
        idempotency_key=idempotency_key,
        now=now,
    )
    await flush_and_refresh(db, hold)
    slot = await SqlAlchemySlotRepository(db).get_by_id(hold.slot_id)
    out = HoldOut(
        hold_id=hold.id,
        hold_token=token,
        expires_at=hold.expires_at,
        slot=HoldSlotOut(start_at=slot.start_at, end_at=slot.end_at) if slot else HoldSlotOut(start_at=now, end_at=now),
        pricing=HoldPricingOut(amount=None, currency=None, payment_required=False),
    )
    body_out = success(out.model_dump(by_alias=True, mode="json"))

    if idempotency_key:
        await save_idempotent_response(db, "appointments.holds.create", idempotency_key, raw_body, 200, body_out)
    return body_out


@router.delete("/{hold_id}", summary="Release a slot hold")
async def release_hold(
    hold_id: uuid.UUID,
    auth: CurrentAuth,
    db: DbSession,
    service: Annotated[SlotHoldService, Depends(get_slot_hold_service)],
):
    _require(auth, PermissionCode.APPOINTMENT_HOLD_RELEASE_SELF.value)
    hold = await service.get_hold(hold_id)
    hold = await service.release_hold(hold, requested_by=auth.user.id, now=datetime.datetime.now(datetime.UTC))
    await flush_and_refresh(db, hold)
    return success({"holdId": str(hold.id), "status": hold.status})
