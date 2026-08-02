"""Waitlist (spec section 27)."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends

from app.core.envelope import ErrorEnvelope, success
from app.core.exceptions import PermissionDeniedError
from app.modules.appointments.api.deps import CurrentAuth, DbSession, flush_and_refresh, get_waitlist_service
from app.modules.appointments.application.schemas import JoinWaitlistRequest, WaitlistEntryOut
from app.modules.appointments.application.waitlist_service import WaitlistService
from app.modules.identity.domain.enums import PermissionCode

router = APIRouter(
    prefix="/appointments/waitlist",
    tags=["Appointments — Waitlist"],
    responses={401: {"model": ErrorEnvelope}, 403: {"model": ErrorEnvelope}},
)


def _require(auth: CurrentAuth, code: str) -> None:
    if code not in auth.claims.permissions:
        raise PermissionDeniedError()


@router.post("", summary="Join a provider's waitlist")
async def join_waitlist(
    body: JoinWaitlistRequest,
    auth: CurrentAuth,
    db: DbSession,
    service: Annotated[WaitlistService, Depends(get_waitlist_service)],
):
    _require(auth, PermissionCode.APPOINTMENT_WAITLIST_MANAGE_SELF.value)
    entry = await service.join(
        provider_id=body.provider_id,
        service_id=body.service_id,
        patient_id=body.patient_id,
        created_by_user_id=auth.user.id,
        date_from=body.date_from,
        date_to=body.date_to,
        preferred_delivery_modes=body.preferred_delivery_modes,
        preferred_location_ids=body.preferred_location_ids,
        preferred_time_periods=body.preferred_time_periods,
    )
    await flush_and_refresh(db, entry)
    out = WaitlistEntryOut(
        id=entry.id,
        provider_id=entry.provider_id,
        service_id=entry.service_id,
        date_from=entry.date_from,
        date_to=entry.date_to,
        status=entry.status,
        created_at=entry.created_at,
    )
    return success(out.model_dump(by_alias=True, mode="json"))


@router.delete("/{entry_id}", summary="Leave a waitlist")
async def leave_waitlist(
    entry_id: uuid.UUID,
    auth: CurrentAuth,
    db: DbSession,
    service: Annotated[WaitlistService, Depends(get_waitlist_service)],
):
    _require(auth, PermissionCode.APPOINTMENT_WAITLIST_MANAGE_SELF.value)
    entry = await service.get_entry(entry_id, auth.user.id)
    entry = await service.leave(entry)
    await flush_and_refresh(db, entry)
    return success({"id": str(entry.id), "status": entry.status})
