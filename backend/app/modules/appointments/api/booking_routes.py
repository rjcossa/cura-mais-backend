"""Appointment booking and retrieval (spec sections 13, 16.1, 16.2)."""

from __future__ import annotations

import datetime
import math
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Query, Request
from fastapi.responses import JSONResponse

from app.core.envelope import ErrorEnvelope, success
from app.core.exceptions import PermissionDeniedError
from app.core.idempotency import get_idempotent_response, save_idempotent_response
from app.modules.appointments.api.deps import (
    CurrentAuth,
    DbSession,
    flush_and_refresh,
    get_appointment_query_service,
    get_booking_service,
)
from app.modules.appointments.application.appointment_query_service import AppointmentQueryService
from app.modules.appointments.application.booking_service import BookingService
from app.modules.appointments.application.schemas import (
    AppointmentCreatedOut,
    AppointmentOut,
    AppointmentProviderRefOut,
    AppointmentServiceRefOut,
    AppointmentSummaryOut,
    CreateAppointmentRequest,
    PagedAppointmentsOut,
)
from app.modules.appointments.domain.models import Appointment
from app.modules.appointments.infrastructure.providers_adapter import ProvidersAdapter
from app.modules.identity.domain.enums import PermissionCode

router = APIRouter(prefix="/appointments", tags=["Appointments — Booking"], responses={401: {"model": ErrorEnvelope}})


def _require(auth: CurrentAuth, code: str) -> None:
    if code not in auth.claims.permissions:
        raise PermissionDeniedError()


async def _to_appointment_out(appointment: Appointment, db: DbSession) -> dict:
    providers = ProvidersAdapter(db)
    provider = await providers.get_provider(appointment.provider_id)
    service = await providers.get_service(appointment.service_id)
    now = datetime.datetime.now(datetime.UTC)
    out = AppointmentOut(
        id=appointment.id,
        appointment_number=appointment.appointment_number,
        status=appointment.status,
        payment_status=appointment.payment_status,
        provider=AppointmentProviderRefOut(
            id=appointment.provider_id, display_name=provider.display_name if provider else None
        ),
        service=AppointmentServiceRefOut(id=appointment.service_id, name=service.name if service else ""),
        start_at=appointment.start_at,
        end_at=appointment.end_at,
        local_start_at=appointment.start_at,
        timezone=appointment.provider_timezone,
        delivery_mode=appointment.delivery_mode,
        location=appointment.location_snapshot,
        screening_required=appointment.screening_required,
        screening_completed=appointment.screening_completed,
        check_in_available=appointment.check_in_opens_at is not None and now >= appointment.check_in_opens_at,
        cancellation_allowed=appointment.status
        in {"PENDING_PAYMENT", "PENDING_CONFIRMATION", "CONFIRMED", "CHECK_IN_OPEN", "CHECKED_IN"},
        reschedule_count=appointment.reschedule_count,
        version=appointment.version,
    )
    return out.model_dump(by_alias=True, mode="json")


@router.post("", summary="Book an appointment")
async def create_appointment(
    request: Request,
    body: CreateAppointmentRequest,
    auth: CurrentAuth,
    db: DbSession,
    service: Annotated[BookingService, Depends(get_booking_service)],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
):
    _require(auth, PermissionCode.APPOINTMENT_BOOK_SELF.value)

    raw_body = await request.body()
    if idempotency_key:
        cached = await get_idempotent_response(db, "appointments.book", idempotency_key, raw_body)
        if cached is not None:
            return JSONResponse(status_code=cached.status, content=cached.body)

    appointment = await service.create_appointment(
        hold_id=body.hold_id,
        hold_token=body.hold_token,
        booked_by_user_id=auth.user.id,
        patient_id=body.patient_id,
        dependant_id=body.dependant_id,
        screening_response_id=body.screening_response_id,
        reason_for_visit=body.reason_for_visit,
        accept_cancellation_policy=body.accept_cancellation_policy,
        requested_display_timezone=body.requested_display_timezone,
        now=datetime.datetime.now(datetime.UTC),
    )
    await flush_and_refresh(db, appointment)
    out = AppointmentCreatedOut(
        appointment_id=appointment.id,
        appointment_number=appointment.appointment_number,
        status=appointment.status,
        payment_status=appointment.payment_status,
        payment_deadline=appointment.payment_deadline,
        amount=float(appointment.price_amount) if appointment.price_amount is not None else None,
        currency=appointment.price_currency,
        payment_reference=appointment.payment_reference,
    )
    body_out = success(out.model_dump(by_alias=True, mode="json", exclude_none=True))

    if idempotency_key:
        await save_idempotent_response(db, "appointments.book", idempotency_key, raw_body, 200, body_out)
    return body_out


@router.get("/me", summary="Get the current user's appointments")
async def get_my_appointments(
    auth: CurrentAuth,
    query_service: Annotated[AppointmentQueryService, Depends(get_appointment_query_service)],
    status: str | None = None,
    date_from: datetime.date | None = Query(default=None, alias="dateFrom"),
    date_to: datetime.date | None = Query(default=None, alias="dateTo"),
    page: int = Query(default=0, ge=0),
    size: int = Query(default=20, ge=1, le=100),
    sort: str = "startAt,asc",
):
    _require(auth, PermissionCode.APPOINTMENT_READ_SELF.value)
    statuses = status.split(",") if status else None
    date_from_dt = datetime.datetime.combine(date_from, datetime.time.min, tzinfo=datetime.UTC) if date_from else None
    date_to_dt = (
        datetime.datetime.combine(date_to + datetime.timedelta(days=1), datetime.time.min, tzinfo=datetime.UTC)
        if date_to
        else None
    )
    ascending = not sort.endswith("desc")

    appointments, total = await query_service.get_appointments_for_patient(
        auth.user.id,
        status=statuses,
        date_from=date_from_dt,
        date_to=date_to_dt,
        page=page,
        size=size,
        sort_ascending=ascending,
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


@router.get("/{appointment_id}", summary="Get an appointment")
async def get_appointment(
    appointment_id: uuid.UUID,
    auth: CurrentAuth,
    db: DbSession,
    query_service: Annotated[AppointmentQueryService, Depends(get_appointment_query_service)],
):
    appointment = await query_service.get_appointment(appointment_id)

    is_patient = "APPOINTMENT_READ_SELF" in auth.claims.permissions and await query_service.is_patient_of(
        appointment_id, auth.user.id
    )
    is_provider = False
    if "PROVIDER_APPOINTMENT_READ_SELF" in auth.claims.permissions:
        provider = await ProvidersAdapter(db).get_provider_by_user_id(auth.user.id)
        is_provider = provider is not None and provider.id == appointment.provider_id
    is_back_office = "APPOINTMENT_READ" in auth.claims.permissions

    if not (is_patient or is_provider or is_back_office):
        raise PermissionDeniedError()

    return success(await _to_appointment_out(appointment, db))
