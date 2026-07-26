"""Provider availability-exception management (spec section 9)."""

from __future__ import annotations

import datetime
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends

from app.core.envelope import ErrorEnvelope, success
from app.core.exceptions import PermissionDeniedError
from app.modules.appointments.api.deps import (
    CurrentAuth,
    CurrentProviderId,
    DbSession,
    flush_and_refresh,
    get_availability_exception_service,
    get_slot_generation_service,
)
from app.modules.appointments.application.availability_exception_service import AvailabilityExceptionService
from app.modules.appointments.application.schemas import (
    AffectedAppointmentOut,
    CreateExceptionRequest,
    CreateExceptionResponseOut,
    ExceptionOut,
)
from app.modules.appointments.application.slot_generation_service import SlotGenerationService
from app.modules.identity.domain.enums import PermissionCode

router = APIRouter(
    prefix="/appointments/provider/availability-exceptions",
    tags=["Appointments — Provider Schedule"],
    responses={401: {"model": ErrorEnvelope}, 403: {"model": ErrorEnvelope}},
)


def _require(auth: CurrentAuth, code: str) -> None:
    if code not in auth.claims.permissions:
        raise PermissionDeniedError()


def _exception_out(exc) -> ExceptionOut:
    return ExceptionOut.model_validate(exc, from_attributes=True)


@router.post("", summary="Create an availability exception")
async def create_exception(
    body: CreateExceptionRequest,
    auth: CurrentAuth,
    provider_id: CurrentProviderId,
    db: DbSession,
    service: Annotated[AvailabilityExceptionService, Depends(get_availability_exception_service)],
    generation: Annotated[SlotGenerationService, Depends(get_slot_generation_service)],
):
    _require(auth, PermissionCode.PROVIDER_AVAILABILITY_MANAGE_SELF.value)
    exception, affected = await service.create_exception(
        provider_id=provider_id,
        exception_type=body.exception_type,
        start_at=body.start_at,
        end_at=body.end_at,
        timezone=body.timezone,
        service_id=body.service_id,
        location_id=body.location_id,
        delivery_mode=body.delivery_mode,
        reason_code=body.reason_code,
        reason=body.reason,
        slot_duration_minutes=body.slot_duration_minutes,
        capacity=body.capacity,
        created_by=auth.user.id,
    )
    await generation.generate_for_exception(exception)
    await flush_and_refresh(db, exception)
    out = CreateExceptionResponseOut(
        exception=_exception_out(exception),
        affected_appointments=[AffectedAppointmentOut.model_validate(a, from_attributes=True) for a in affected],
    )
    return success(out.model_dump(by_alias=True, mode="json"))


@router.get("", summary="List the current provider's availability exceptions")
async def list_exceptions(
    auth: CurrentAuth,
    provider_id: CurrentProviderId,
    service: Annotated[AvailabilityExceptionService, Depends(get_availability_exception_service)],
):
    _require(auth, PermissionCode.PROVIDER_AVAILABILITY_MANAGE_SELF.value)
    exceptions = await service.list_exceptions(provider_id)
    return success([_exception_out(e).model_dump(by_alias=True, mode="json") for e in exceptions])


@router.delete("/{exception_id}", summary="Cancel an availability exception")
async def cancel_exception(
    exception_id: uuid.UUID,
    auth: CurrentAuth,
    provider_id: CurrentProviderId,
    db: DbSession,
    service: Annotated[AvailabilityExceptionService, Depends(get_availability_exception_service)],
):
    _require(auth, PermissionCode.PROVIDER_AVAILABILITY_MANAGE_SELF.value)
    exception = await service.get_exception(exception_id, provider_id)
    exception = await service.cancel_exception(exception, now=datetime.datetime.now(datetime.UTC))
    await flush_and_refresh(db, exception)
    return success(_exception_out(exception).model_dump(by_alias=True, mode="json"))
