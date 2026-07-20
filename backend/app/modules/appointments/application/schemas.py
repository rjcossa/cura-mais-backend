"""Pydantic request/response DTOs for every Appointments endpoint. All
subclass `CamelModel` (`app.core.schema_base`) for automatic camelCase
aliasing, same convention as every other module's `schemas.py`.
"""

from __future__ import annotations

import datetime
import uuid

from pydantic import Field

from app.core.schema_base import CamelModel

# --- Availability rules (spec 8) ----------------------------------------------


class CreateAvailabilityRuleRequest(CamelModel):
    service_id: uuid.UUID
    delivery_mode: str
    location_id: uuid.UUID | None = None
    timezone: str
    days_of_week: list[str] = Field(min_length=1)
    local_start_time: datetime.time
    local_end_time: datetime.time
    effective_from: datetime.date
    effective_until: datetime.date | None = None
    slot_duration_minutes: int = Field(ge=5, le=480)
    buffer_before_minutes: int = 0
    buffer_after_minutes: int = 0
    minimum_booking_notice_minutes: int = 0
    maximum_advance_booking_days: int = 60
    capacity: int = Field(default=1, ge=1, le=1000)


class UpdateAvailabilityRuleRequest(CamelModel):
    local_start_time: datetime.time | None = None
    local_end_time: datetime.time | None = None
    effective_until: datetime.date | None = None
    slot_duration_minutes: int | None = None
    buffer_before_minutes: int | None = None
    buffer_after_minutes: int | None = None
    minimum_booking_notice_minutes: int | None = None
    maximum_advance_booking_days: int | None = None
    capacity: int | None = None
    version: int


class AvailabilityRuleOut(CamelModel):
    id: uuid.UUID
    provider_id: uuid.UUID
    service_id: uuid.UUID | None
    location_id: uuid.UUID | None
    delivery_mode: str | None
    timezone: str
    days_of_week: list[str]
    local_start_time: datetime.time
    local_end_time: datetime.time
    effective_from: datetime.date
    effective_until: datetime.date | None
    slot_duration_minutes: int
    buffer_before_minutes: int
    buffer_after_minutes: int
    minimum_booking_notice_minutes: int
    maximum_advance_booking_days: int
    capacity: int
    status: str
    slots_generated_until: datetime.date | None
    created_at: datetime.datetime
    updated_at: datetime.datetime
    version: int


# --- Availability exceptions (spec 9) ------------------------------------------


class CreateExceptionRequest(CamelModel):
    exception_type: str
    reason_code: str | None = None
    reason: str | None = None
    start_at: datetime.datetime
    end_at: datetime.datetime
    timezone: str
    service_id: uuid.UUID | None = None
    location_id: uuid.UUID | None = None
    delivery_mode: str | None = None
    slot_duration_minutes: int | None = None
    capacity: int | None = None


class ExceptionOut(CamelModel):
    id: uuid.UUID
    provider_id: uuid.UUID
    exception_type: str
    reason_code: str | None
    reason: str | None
    start_at: datetime.datetime
    end_at: datetime.datetime
    timezone: str
    service_id: uuid.UUID | None
    location_id: uuid.UUID | None
    delivery_mode: str | None
    active: bool
    created_at: datetime.datetime


class AffectedAppointmentOut(CamelModel):
    id: uuid.UUID
    appointment_number: str
    start_at: datetime.datetime
    end_at: datetime.datetime
    status: str


class CreateExceptionResponseOut(CamelModel):
    exception: ExceptionOut
    affected_appointments: list[AffectedAppointmentOut]


# --- Public availability search (spec 11) --------------------------------------


class AvailableSlotOut(CamelModel):
    slot_id: uuid.UUID
    start_at: datetime.datetime
    end_at: datetime.datetime
    local_start_at: datetime.datetime
    local_end_at: datetime.datetime
    delivery_mode: str
    available_capacity: int
    price: float | None
    currency: str | None
    pro_bono: bool


class AvailabilitySearchOut(CamelModel):
    provider_id: uuid.UUID
    service_id: uuid.UUID
    timezone: str
    slots: list[AvailableSlotOut]


# --- Slot holds (spec 12) -------------------------------------------------------


class CreateHoldRequest(CamelModel):
    slot_id: uuid.UUID
    patient_id: uuid.UUID
    participant_count: int = Field(default=1, ge=1)


class HoldSlotOut(CamelModel):
    start_at: datetime.datetime
    end_at: datetime.datetime


class HoldPricingOut(CamelModel):
    amount: float | None
    currency: str | None
    payment_required: bool


class HoldOut(CamelModel):
    hold_id: uuid.UUID
    hold_token: str | None
    expires_at: datetime.datetime
    slot: HoldSlotOut
    pricing: HoldPricingOut


# --- Appointment booking (spec 13) ----------------------------------------------


class CreateAppointmentRequest(CamelModel):
    hold_id: uuid.UUID
    hold_token: str
    patient_id: uuid.UUID
    dependant_id: uuid.UUID | None = None
    screening_response_id: uuid.UUID | None = None
    reason_for_visit: str | None = None
    accept_cancellation_policy: bool
    requested_display_timezone: str | None = None


class AppointmentCreatedOut(CamelModel):
    appointment_id: uuid.UUID
    appointment_number: str
    status: str
    payment_status: str
    payment_deadline: datetime.datetime | None = None
    amount: float | None = None
    currency: str | None = None
    payment_reference: str | None = None


# --- Appointment retrieval (spec 16) --------------------------------------------


class AppointmentProviderRefOut(CamelModel):
    id: uuid.UUID
    display_name: str | None


class AppointmentServiceRefOut(CamelModel):
    id: uuid.UUID
    name: str


class AppointmentOut(CamelModel):
    id: uuid.UUID
    appointment_number: str
    status: str
    payment_status: str
    provider: AppointmentProviderRefOut
    service: AppointmentServiceRefOut
    start_at: datetime.datetime
    end_at: datetime.datetime
    local_start_at: datetime.datetime
    timezone: str
    delivery_mode: str
    location: dict | None
    screening_required: bool
    screening_completed: bool
    check_in_available: bool
    cancellation_allowed: bool
    reschedule_count: int
    version: int


class AppointmentSummaryOut(CamelModel):
    id: uuid.UUID
    appointment_number: str
    status: str
    payment_status: str
    provider_id: uuid.UUID
    service_id: uuid.UUID
    start_at: datetime.datetime
    end_at: datetime.datetime
    delivery_mode: str


class PagedAppointmentsOut(CamelModel):
    content: list[AppointmentSummaryOut]
    page: int
    size: int
    total_elements: int
    total_pages: int


class ProviderCalendarEntryOut(CamelModel):
    id: uuid.UUID
    appointment_number: str
    status: str
    start_at: datetime.datetime
    end_at: datetime.datetime
    delivery_mode: str
    service_id: uuid.UUID


# --- Provider decisions (spec 17) -----------------------------------------------


class DeclineAppointmentRequest(CamelModel):
    reason_code: str = Field(min_length=1)
    comments: str | None = None


# --- Rescheduling (spec 18) ------------------------------------------------------


class RescheduleRequest(CamelModel):
    new_hold_id: uuid.UUID
    new_hold_token: str
    reason_code: str | None = None
    comments: str | None = None


class ProposeRescheduleRequest(CamelModel):
    proposed_start_at: datetime.datetime
    comments: str | None = None


# --- Cancellation (spec 19) -------------------------------------------------------


class CancelAppointmentRequest(CamelModel):
    reason_code: str = Field(min_length=1)
    comments: str | None = None


class CancellationOut(CamelModel):
    appointment_id: uuid.UUID
    status: str
    cancellation_fee: float | None
    refund_amount: float | None
    currency: str | None


# --- Check-in (spec 20) -----------------------------------------------------------


class CheckInRequest(CamelModel):
    device_timezone: str | None = None
    location_confirmation: str | None = None


# --- Waitlist (spec 27) -----------------------------------------------------------


class JoinWaitlistRequest(CamelModel):
    provider_id: uuid.UUID
    service_id: uuid.UUID
    patient_id: uuid.UUID
    date_from: datetime.date
    date_to: datetime.date
    preferred_delivery_modes: list[str] | None = None
    preferred_location_ids: list[uuid.UUID] | None = None
    preferred_time_periods: list[str] | None = None


class WaitlistEntryOut(CamelModel):
    id: uuid.UUID
    provider_id: uuid.UUID
    service_id: uuid.UUID
    date_from: datetime.date
    date_to: datetime.date
    status: str
    created_at: datetime.datetime


# --- Back office (spec 26) --------------------------------------------------------


class ManualConfirmRequest(CamelModel):
    reason: str = Field(min_length=1)


class CreateManualAppointmentRequest(CamelModel):
    slot_id: uuid.UUID
    patient_id: uuid.UUID
    reason: str = Field(min_length=1)
    screening_response_id: uuid.UUID | None = None


class BlockProviderTimeRequest(CamelModel):
    start_at: datetime.datetime
    end_at: datetime.datetime
    timezone: str
    reason_code: str = Field(min_length=1)
    reason: str | None = None


class CorrectStatusRequest(CamelModel):
    new_status: str
    reason: str = Field(min_length=1)
    evidence: str | None = None


class StatusHistoryEntryOut(CamelModel):
    id: uuid.UUID
    previous_status: str | None
    new_status: str
    changed_by: uuid.UUID | None
    reason_code: str | None
    comments: str | None
    created_at: datetime.datetime


class SimulatePaymentEventRequest(CamelModel):
    outcome: str  # COMPLETED | FAILED
    payment_reference: str
    amount: float | None = None
    currency: str | None = None
    reason: str | None = None


class SimulateConsultationEventRequest(CamelModel):
    outcome: str  # STARTED | COMPLETED
