"""Check-in (spec sections 20.2-20.3)."""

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
    get_checkin_service,
)
from app.modules.appointments.application.appointment_query_service import AppointmentQueryService
from app.modules.appointments.application.checkin_service import CheckInService
from app.modules.appointments.application.schemas import CheckInRequest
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


@router.post("/{appointment_id}/check-in", summary="Patient check-in")
async def check_in_patient(
    appointment_id: uuid.UUID,
    body: CheckInRequest,
    auth: CurrentAuth,
    db: DbSession,
    query_service: Annotated[AppointmentQueryService, Depends(get_appointment_query_service)],
    service: Annotated[CheckInService, Depends(get_checkin_service)],
):
    _require(auth, PermissionCode.APPOINTMENT_CHECK_IN_SELF.value)
    appointment = await query_service.get_appointment(appointment_id)
    if not await query_service.is_patient_of(appointment_id, auth.user.id):
        raise PermissionDeniedError()

    appointment = await service.check_in_patient(
        appointment, patient_id=auth.user.id, now=datetime.datetime.now(datetime.UTC)
    )
    await flush_and_refresh(db, appointment)
    return success(
        {
            "id": str(appointment.id),
            "status": appointment.status,
            "patientCheckedInAt": appointment.patient_checked_in_at.isoformat(),
        }
    )


@provider_router.post("/{appointment_id}/check-in", summary="Provider check-in")
async def check_in_provider(
    appointment_id: uuid.UUID,
    auth: CurrentAuth,
    provider_id: CurrentProviderId,
    db: DbSession,
    query_service: Annotated[AppointmentQueryService, Depends(get_appointment_query_service)],
    service: Annotated[CheckInService, Depends(get_checkin_service)],
):
    _require(auth, PermissionCode.PROVIDER_APPOINTMENT_CHECK_IN_SELF.value)
    appointment = await query_service.get_appointment(appointment_id)
    if appointment.provider_id != provider_id:
        raise AppointmentError.for_code("APPOINTMENT_NOT_FOUND")

    appointment = await service.check_in_provider(
        appointment, provider_user_id=auth.user.id, now=datetime.datetime.now(datetime.UTC)
    )
    await flush_and_refresh(db, appointment)
    return success(
        {
            "id": str(appointment.id),
            "status": appointment.status,
            "providerCheckedInAt": appointment.provider_checked_in_at.isoformat(),
        }
    )
