"""Patient and provider appointment cancellation (spec sections 19.1-19.2).
Platform cancellation (19.3) lives in `backoffice_routes.py` alongside
every other back-office endpoint.
"""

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
    get_cancellation_service,
)
from app.modules.appointments.application.appointment_query_service import AppointmentQueryService
from app.modules.appointments.application.cancellation_service import CancellationService
from app.modules.appointments.application.schemas import CancelAppointmentRequest, CancellationOut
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


def _out(appointment, cancellation) -> dict:
    return CancellationOut(
        appointment_id=appointment.id,
        status=appointment.status,
        cancellation_fee=float(cancellation.cancellation_fee) if cancellation.cancellation_fee is not None else None,
        refund_amount=float(cancellation.refund_amount) if cancellation.refund_amount is not None else None,
        currency=cancellation.currency,
    ).model_dump(by_alias=True, mode="json")


@router.post("/{appointment_id}/cancel", summary="Cancel an appointment (patient)")
async def cancel_appointment_patient(
    appointment_id: uuid.UUID,
    body: CancelAppointmentRequest,
    auth: CurrentAuth,
    db: DbSession,
    query_service: Annotated[AppointmentQueryService, Depends(get_appointment_query_service)],
    service: Annotated[CancellationService, Depends(get_cancellation_service)],
):
    _require(auth, PermissionCode.APPOINTMENT_CANCEL_SELF.value)
    appointment = await query_service.get_appointment(appointment_id)
    if not await query_service.is_patient_of(appointment_id, auth.user.id):
        raise PermissionDeniedError()

    appointment, cancellation = await service.cancel(
        appointment,
        canceller_type="PATIENT",
        cancelled_by=auth.user.id,
        reason_code=body.reason_code,
        comments=body.comments,
        now=datetime.datetime.now(datetime.UTC),
    )
    await flush_and_refresh(db, appointment)
    return success(_out(appointment, cancellation))


@provider_router.post("/{appointment_id}/cancel", summary="Cancel an appointment (provider)")
async def cancel_appointment_provider(
    appointment_id: uuid.UUID,
    body: CancelAppointmentRequest,
    auth: CurrentAuth,
    provider_id: CurrentProviderId,
    db: DbSession,
    query_service: Annotated[AppointmentQueryService, Depends(get_appointment_query_service)],
    service: Annotated[CancellationService, Depends(get_cancellation_service)],
):
    _require(auth, PermissionCode.PROVIDER_APPOINTMENT_CANCEL_SELF.value)
    appointment = await query_service.get_appointment(appointment_id)
    if appointment.provider_id != provider_id:
        raise AppointmentError.for_code("APPOINTMENT_NOT_FOUND")

    appointment, cancellation = await service.cancel(
        appointment,
        canceller_type="PROVIDER",
        cancelled_by=auth.user.id,
        reason_code=body.reason_code,
        comments=body.comments,
        now=datetime.datetime.now(datetime.UTC),
    )
    await flush_and_refresh(db, appointment)
    return success(_out(appointment, cancellation))
