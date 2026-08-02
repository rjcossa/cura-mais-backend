"""Back-office operations (spec section 26), platform cancellation (19.3),
and the two stand-in "simulate the missing module's webhook" endpoints
documented in `application/payment_event_service.py`'s and
`application/consultation_event_service.py`'s module docstrings — the
same back-office-permissioned-stand-in pattern Providers already
established for its own missing-Institution-module seam.
"""

from __future__ import annotations

import datetime
import math
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.core.envelope import ErrorEnvelope, success
from app.core.exceptions import PermissionDeniedError
from app.modules.appointments.api.deps import (
    CurrentAuth,
    DbSession,
    flush_and_refresh,
    get_appointment_query_service,
    get_backoffice_service,
    get_cancellation_service,
    get_consultation_event_service,
    get_no_show_service,
    get_payment_event_service,
)
from app.modules.appointments.application.appointment_query_service import AppointmentQueryService
from app.modules.appointments.application.backoffice_service import BackOfficeService
from app.modules.appointments.application.cancellation_service import CancellationService
from app.modules.appointments.application.consultation_event_service import ConsultationEventService
from app.modules.appointments.application.no_show_service import NoShowService
from app.modules.appointments.application.payment_event_service import PaymentEventService
from app.modules.appointments.application.schemas import (
    AppointmentSummaryOut,
    BlockProviderTimeRequest,
    CancelAppointmentRequest,
    CorrectStatusRequest,
    CreateManualAppointmentRequest,
    ManualConfirmRequest,
    PagedAppointmentsOut,
    SimulateConsultationEventRequest,
    SimulatePaymentEventRequest,
)
from app.modules.identity.domain.enums import PermissionCode

router = APIRouter(
    prefix="/back-office/appointments",
    tags=["Appointments — Back Office"],
    responses={401: {"model": ErrorEnvelope}, 403: {"model": ErrorEnvelope}},
)
provider_time_router = APIRouter(
    prefix="/back-office/providers",
    tags=["Appointments — Back Office"],
    responses={401: {"model": ErrorEnvelope}, 403: {"model": ErrorEnvelope}},
)


def _require(auth: CurrentAuth, code: str) -> None:
    if code not in auth.claims.permissions:
        raise PermissionDeniedError()


@router.get("", summary="Search appointments")
async def search_appointments(
    auth: CurrentAuth,
    service: Annotated[BackOfficeService, Depends(get_backoffice_service)],
    appointment_number: str | None = Query(default=None, alias="appointmentNumber"),
    provider_id: uuid.UUID | None = Query(default=None, alias="providerId"),
    patient_id: uuid.UUID | None = Query(default=None, alias="patientId"),
    service_id: uuid.UUID | None = Query(default=None, alias="serviceId"),
    status: str | None = None,
    payment_status: str | None = Query(default=None, alias="paymentStatus"),
    date_from: datetime.date | None = Query(default=None, alias="dateFrom"),
    date_to: datetime.date | None = Query(default=None, alias="dateTo"),
    delivery_mode: str | None = Query(default=None, alias="deliveryMode"),
    institution_id: uuid.UUID | None = Query(default=None, alias="institutionId"),
    page: int = Query(default=0, ge=0),
    size: int = Query(default=20, ge=1, le=100),
):
    _require(auth, PermissionCode.APPOINTMENT_SEARCH.value)
    date_from_dt = datetime.datetime.combine(date_from, datetime.time.min, tzinfo=datetime.UTC) if date_from else None
    date_to_dt = (
        datetime.datetime.combine(date_to + datetime.timedelta(days=1), datetime.time.min, tzinfo=datetime.UTC)
        if date_to
        else None
    )

    appointments, total = await service.search(
        appointment_number=appointment_number,
        provider_id=provider_id,
        patient_id=patient_id,
        service_id=service_id,
        status=status,
        payment_status=payment_status,
        date_from=date_from_dt,
        date_to=date_to_dt,
        delivery_mode=delivery_mode,
        institution_id=institution_id,
        page=page,
        size=size,
    )
    content = [
        AppointmentSummaryOut(
            id=a.id,
            appointment_number=a.appointment_number,
            status=a.status,
            payment_status=a.payment_status,
            provider_id=a.provider_id,
            service_id=a.service_id,
            start_at=a.start_at,
            end_at=a.end_at,
            delivery_mode=a.delivery_mode,
        ).model_dump(by_alias=True, mode="json")
        for a in appointments
    ]
    out = PagedAppointmentsOut(
        content=content, page=page, size=size, total_elements=total, total_pages=math.ceil(total / size) if size else 0
    )
    return success(out.model_dump(by_alias=True, mode="json"))


@router.get("/{appointment_id}", summary="Get appointment detail")
async def get_appointment_detail(
    appointment_id: uuid.UUID,
    auth: CurrentAuth,
    query_service: Annotated[AppointmentQueryService, Depends(get_appointment_query_service)],
):
    _require(auth, PermissionCode.APPOINTMENT_READ.value)
    appointment = await query_service.get_appointment(appointment_id)
    participants = await query_service.get_participants(appointment_id)
    return success(
        {
            "id": str(appointment.id),
            "appointmentNumber": appointment.appointment_number,
            "status": appointment.status,
            "paymentStatus": appointment.payment_status,
            "providerId": str(appointment.provider_id),
            "serviceId": str(appointment.service_id),
            "startAt": appointment.start_at.isoformat(),
            "endAt": appointment.end_at.isoformat(),
            "deliveryMode": appointment.delivery_mode,
            "priceAmount": float(appointment.price_amount) if appointment.price_amount is not None else None,
            "priceCurrency": appointment.price_currency,
            "proBono": appointment.pro_bono,
            "rescheduleCount": appointment.reschedule_count,
            "participants": [
                {"id": str(p.id), "participantType": p.participant_type, "attendanceStatus": p.attendance_status}
                for p in participants
            ],
            "version": appointment.version,
        }
    )


@router.post("/{appointment_id}/confirm", summary="Manually confirm an appointment")
async def manually_confirm(
    appointment_id: uuid.UUID,
    body: ManualConfirmRequest,
    auth: CurrentAuth,
    db: DbSession,
    query_service: Annotated[AppointmentQueryService, Depends(get_appointment_query_service)],
    service: Annotated[BackOfficeService, Depends(get_backoffice_service)],
):
    _require(auth, PermissionCode.APPOINTMENT_CONFIRM_OVERRIDE.value)
    appointment = await query_service.get_appointment(appointment_id)
    appointment = await service.manually_confirm(
        appointment, performed_by=auth.user.id, reason=body.reason, now=datetime.datetime.now(datetime.UTC)
    )
    await flush_and_refresh(db, appointment)
    return success({"id": str(appointment.id), "status": appointment.status})


@router.post("", summary="Create a manual appointment")
async def create_manual_appointment(
    body: CreateManualAppointmentRequest,
    auth: CurrentAuth,
    db: DbSession,
    service: Annotated[BackOfficeService, Depends(get_backoffice_service)],
):
    _require(auth, PermissionCode.APPOINTMENT_CREATE_MANUAL.value)
    appointment = await service.create_manual_appointment(
        slot_id=body.slot_id,
        patient_id=body.patient_id,
        performed_by=auth.user.id,
        reason=body.reason,
        screening_response_id=body.screening_response_id,
        now=datetime.datetime.now(datetime.UTC),
    )
    await flush_and_refresh(db, appointment)
    return success(
        {"id": str(appointment.id), "appointmentNumber": appointment.appointment_number, "status": appointment.status}
    )


@provider_time_router.post("/{provider_id}/block-time", summary="Block provider time")
async def block_provider_time(
    provider_id: uuid.UUID,
    body: BlockProviderTimeRequest,
    auth: CurrentAuth,
    db: DbSession,
    service: Annotated[BackOfficeService, Depends(get_backoffice_service)],
):
    _require(auth, PermissionCode.PROVIDER_TIME_BLOCK.value)
    exception = await service.block_provider_time(
        provider_id=provider_id,
        start_at=body.start_at,
        end_at=body.end_at,
        timezone=body.timezone,
        reason_code=body.reason_code,
        reason=body.reason,
        created_by=auth.user.id,
    )
    await flush_and_refresh(db, exception)
    return success(
        {
            "id": str(exception.id),
            "providerId": str(provider_id),
            "startAt": exception.start_at.isoformat(),
            "endAt": exception.end_at.isoformat(),
        }
    )


@router.post("/{appointment_id}/correct-status", summary="Administrative status correction")
async def correct_status(
    appointment_id: uuid.UUID,
    body: CorrectStatusRequest,
    auth: CurrentAuth,
    db: DbSession,
    query_service: Annotated[AppointmentQueryService, Depends(get_appointment_query_service)],
    service: Annotated[BackOfficeService, Depends(get_backoffice_service)],
):
    _require(auth, PermissionCode.APPOINTMENT_STATUS_CORRECT.value)
    appointment = await query_service.get_appointment(appointment_id)
    appointment = await service.correct_status(
        appointment, new_status=body.new_status, performed_by=auth.user.id, reason=body.reason, evidence=body.evidence
    )
    await flush_and_refresh(db, appointment)
    return success({"id": str(appointment.id), "status": appointment.status})


@router.post("/{appointment_id}/cancel", summary="Cancel an appointment (platform)")
async def cancel_appointment_platform(
    appointment_id: uuid.UUID,
    body: CancelAppointmentRequest,
    auth: CurrentAuth,
    db: DbSession,
    query_service: Annotated[AppointmentQueryService, Depends(get_appointment_query_service)],
    service: Annotated[CancellationService, Depends(get_cancellation_service)],
):
    _require(auth, PermissionCode.APPOINTMENT_CANCEL_OVERRIDE.value)
    appointment = await query_service.get_appointment(appointment_id)
    appointment, cancellation = await service.cancel(
        appointment,
        canceller_type="BACK_OFFICE",
        cancelled_by=auth.user.id,
        reason_code=body.reason_code,
        comments=body.comments,
        now=datetime.datetime.now(datetime.UTC),
    )
    await flush_and_refresh(db, appointment)
    return success(
        {
            "id": str(appointment.id),
            "status": appointment.status,
            "cancellationFee": float(cancellation.cancellation_fee)
            if cancellation.cancellation_fee is not None
            else None,
            "refundAmount": float(cancellation.refund_amount) if cancellation.refund_amount is not None else None,
        }
    )


@router.post("/{appointment_id}/no-show", summary="Mark a patient or provider no-show")
async def mark_no_show(
    appointment_id: uuid.UUID,
    party_type: Annotated[str, Query(alias="partyType")],
    auth: CurrentAuth,
    db: DbSession,
    query_service: Annotated[AppointmentQueryService, Depends(get_appointment_query_service)],
    service: Annotated[NoShowService, Depends(get_no_show_service)],
):
    _require(auth, PermissionCode.APPOINTMENT_STATUS_CORRECT.value)
    appointment = await query_service.get_appointment(appointment_id)
    now = datetime.datetime.now(datetime.UTC)
    if party_type == "PATIENT":
        appointment = await service.mark_patient_no_show(appointment, marked_by=auth.user.id, now=now, override=True)
    else:
        appointment = await service.mark_provider_no_show(appointment, marked_by=auth.user.id, now=now, override=True)
    await flush_and_refresh(db, appointment)
    return success({"id": str(appointment.id), "status": appointment.status})


@router.post(
    "/{appointment_id}/simulate-payment", summary="Simulate a payment webhook (stand-in for the Payments module)"
)
async def simulate_payment_event(
    appointment_id: uuid.UUID,
    body: SimulatePaymentEventRequest,
    auth: CurrentAuth,
    db: DbSession,
    service: Annotated[PaymentEventService, Depends(get_payment_event_service)],
):
    _require(auth, PermissionCode.APPOINTMENT_CONFIRM_OVERRIDE.value)
    now = datetime.datetime.now(datetime.UTC)
    if body.outcome == "COMPLETED":
        appointment = await service.handle_payment_completed(
            appointment_id=appointment_id,
            payment_reference=body.payment_reference,
            amount=body.amount or 0.0,
            currency=body.currency or "MZN",
            event_id=uuid.uuid4(),
            now=now,
        )
    else:
        appointment = await service.handle_payment_failed(
            appointment_id=appointment_id,
            payment_reference=body.payment_reference,
            reason=body.reason,
            event_id=uuid.uuid4(),
        )
    await flush_and_refresh(db, appointment)
    return success(
        {"id": str(appointment.id), "status": appointment.status, "paymentStatus": appointment.payment_status}
    )


@router.post(
    "/{appointment_id}/simulate-consultation-event",
    summary="Simulate a consultation event (stand-in for the Consultation module)",
)
async def simulate_consultation_event(
    appointment_id: uuid.UUID,
    body: SimulateConsultationEventRequest,
    auth: CurrentAuth,
    db: DbSession,
    service: Annotated[ConsultationEventService, Depends(get_consultation_event_service)],
):
    _require(auth, PermissionCode.APPOINTMENT_CONFIRM_OVERRIDE.value)
    now = datetime.datetime.now(datetime.UTC)
    if body.outcome == "STARTED":
        appointment = await service.handle_consultation_started(
            appointment_id=appointment_id, event_id=uuid.uuid4(), now=now
        )
    else:
        appointment = await service.handle_consultation_completed(
            appointment_id=appointment_id, event_id=uuid.uuid4(), now=now
        )
    await flush_and_refresh(db, appointment)
    return success({"id": str(appointment.id), "status": appointment.status})
