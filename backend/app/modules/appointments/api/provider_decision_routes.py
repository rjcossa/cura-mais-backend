"""Provider booking decisions (spec section 17)."""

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
    get_provider_decision_service,
)
from app.modules.appointments.application.appointment_query_service import AppointmentQueryService
from app.modules.appointments.application.provider_decision_service import ProviderDecisionService
from app.modules.appointments.application.schemas import DeclineAppointmentRequest
from app.modules.appointments.domain.exceptions import AppointmentError
from app.modules.identity.domain.enums import PermissionCode

router = APIRouter(
    prefix="/appointments/provider",
    tags=["Appointments — Provider"],
    responses={401: {"model": ErrorEnvelope}, 403: {"model": ErrorEnvelope}},
)


def _require(auth: CurrentAuth, code: str) -> None:
    if code not in auth.claims.permissions:
        raise PermissionDeniedError()


async def _require_own_appointment(
    appointment_id: uuid.UUID, provider_id: uuid.UUID, query_service: AppointmentQueryService
):
    appointment = await query_service.get_appointment(appointment_id)
    if appointment.provider_id != provider_id:
        raise AppointmentError.for_code("APPOINTMENT_NOT_FOUND")
    return appointment


@router.post("/{appointment_id}/accept", summary="Accept a pending-confirmation appointment")
async def accept_appointment(
    appointment_id: uuid.UUID,
    auth: CurrentAuth,
    provider_id: CurrentProviderId,
    db: DbSession,
    query_service: Annotated[AppointmentQueryService, Depends(get_appointment_query_service)],
    service: Annotated[ProviderDecisionService, Depends(get_provider_decision_service)],
):
    _require(auth, PermissionCode.PROVIDER_APPOINTMENT_ACCEPT_SELF.value)
    appointment = await _require_own_appointment(appointment_id, provider_id, query_service)
    appointment = await service.accept(
        appointment, provider_user_id=auth.user.id, now=datetime.datetime.now(datetime.UTC)
    )
    await flush_and_refresh(db, appointment)
    return success({"id": str(appointment.id), "status": appointment.status})


@router.post("/{appointment_id}/decline", summary="Decline a pending-confirmation appointment")
async def decline_appointment(
    appointment_id: uuid.UUID,
    body: DeclineAppointmentRequest,
    auth: CurrentAuth,
    provider_id: CurrentProviderId,
    db: DbSession,
    query_service: Annotated[AppointmentQueryService, Depends(get_appointment_query_service)],
    service: Annotated[ProviderDecisionService, Depends(get_provider_decision_service)],
):
    _require(auth, PermissionCode.PROVIDER_APPOINTMENT_DECLINE_SELF.value)
    appointment = await _require_own_appointment(appointment_id, provider_id, query_service)
    appointment = await service.decline(
        appointment,
        provider_user_id=auth.user.id,
        reason_code=body.reason_code,
        comments=body.comments,
        now=datetime.datetime.now(datetime.UTC),
    )
    await flush_and_refresh(db, appointment)
    return success({"id": str(appointment.id), "status": appointment.status})
