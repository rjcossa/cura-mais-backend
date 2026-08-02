"""Appointment rescheduling (spec section 18)."""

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
    get_appointment_query_service,
    get_reschedule_service,
)
from app.modules.appointments.application.appointment_query_service import AppointmentQueryService
from app.modules.appointments.application.reschedule_service import RescheduleService
from app.modules.appointments.application.schemas import ProposeRescheduleRequest, RescheduleRequest
from app.modules.appointments.domain.exceptions import AppointmentError
from app.modules.identity.domain.enums import PermissionCode

router = APIRouter(
    prefix="/appointments",
    tags=["Appointments — Booking"],
    responses={401: {"model": ErrorEnvelope}, 403: {"model": ErrorEnvelope}},
)
provider_router = APIRouter(
    prefix="/appointments/provider",
    tags=["Appointments — Provider"],
    responses={401: {"model": ErrorEnvelope}, 403: {"model": ErrorEnvelope}},
)


def _require(auth: CurrentAuth, code: str) -> None:
    if code not in auth.claims.permissions:
        raise PermissionDeniedError()


@router.post("/{appointment_id}/reschedule", summary="Reschedule an appointment (patient)")
async def reschedule_appointment(
    appointment_id: uuid.UUID,
    body: RescheduleRequest,
    auth: CurrentAuth,
    db: DbSession,
    query_service: Annotated[AppointmentQueryService, Depends(get_appointment_query_service)],
    service: Annotated[RescheduleService, Depends(get_reschedule_service)],
):
    _require(auth, PermissionCode.APPOINTMENT_RESCHEDULE_SELF.value)
    appointment = await query_service.get_appointment(appointment_id)
    if not await query_service.is_patient_of(appointment_id, auth.user.id):
        raise PermissionDeniedError()

    appointment = await service.reschedule(
        appointment,
        new_hold_id=body.new_hold_id,
        new_hold_token=body.new_hold_token,
        requested_by=auth.user.id,
        requester_type="PATIENT",
        reason_code=body.reason_code,
        comments=body.comments,
        now=datetime.datetime.now(datetime.UTC),
    )
    await flush_and_refresh(db, appointment)
    return success(
        {
            "id": str(appointment.id),
            "status": appointment.status,
            "startAt": appointment.start_at.isoformat(),
            "rescheduleCount": appointment.reschedule_count,
        }
    )


@provider_router.post("/{appointment_id}/propose-reschedule", summary="Propose a new time for an appointment")
async def propose_reschedule(
    appointment_id: uuid.UUID,
    body: ProposeRescheduleRequest,
    auth: CurrentAuth,
    provider_id: CurrentProviderId,
    query_service: Annotated[AppointmentQueryService, Depends(get_appointment_query_service)],
    service: Annotated[RescheduleService, Depends(get_reschedule_service)],
):
    _require(auth, PermissionCode.PROVIDER_APPOINTMENT_RESCHEDULE_SELF.value)
    appointment = await query_service.get_appointment(appointment_id)
    if appointment.provider_id != provider_id:
        raise AppointmentError.for_code("APPOINTMENT_NOT_FOUND")

    await service.propose_reschedule(
        appointment, provider_user_id=auth.user.id, proposed_start_at=body.proposed_start_at, comments=body.comments
    )
    return success({"id": str(appointment.id), "proposedStartAt": body.proposed_start_at.isoformat()})
