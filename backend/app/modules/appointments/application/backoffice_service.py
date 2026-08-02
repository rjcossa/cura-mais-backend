"""Back-office operations (spec section 26).

`create_manual_appointment` reuses `SlotHoldService`/`BookingService`
rather than duplicating their validation (spec 26.4: "Manual booking must
still enforce: Provider availability... Participant conflict rules...
Payment rules") — it creates a hold and immediately consumes it through
the exact same booking transaction a patient's own request would go
through, then appends an audit trail entry recording who actually
performed it. Since there's no dependant/back-office-proxy concept in
`IdentityAdapter` (see its own docstring), the manual booking is recorded
as the patient booking themself, with the real actor captured in the
follow-up status-history row instead.
"""

from __future__ import annotations

import datetime
import uuid

from app.modules.appointments.application.booking_service import BookingService
from app.modules.appointments.application.slot_hold_service import SlotHoldService
from app.modules.appointments.domain.enums import AppointmentStatus, PaymentStatus
from app.modules.appointments.domain.events import AppointmentEvent
from app.modules.appointments.domain.exceptions import AppointmentError
from app.modules.appointments.domain.models import (
    Appointment,
    AppointmentStatusHistory,
    ProviderAvailabilityException,
)
from app.modules.appointments.domain.repositories import (
    AppointmentRepository,
    AvailabilityExceptionRepository,
    OutboxRepository,
    StatusHistoryRepository,
)


class BackOfficeService:
    def __init__(
        self,
        appointment_repo: AppointmentRepository,
        status_history_repo: StatusHistoryRepository,
        exception_repo: AvailabilityExceptionRepository,
        outbox_repo: OutboxRepository,
        hold_service: SlotHoldService,
        booking_service: BookingService,
    ) -> None:
        self._appointments = appointment_repo
        self._status_history = status_history_repo
        self._exceptions = exception_repo
        self._outbox = outbox_repo
        self._holds = hold_service
        self._booking = booking_service

    async def search(
        self,
        *,
        appointment_number: str | None = None,
        provider_id: uuid.UUID | None = None,
        patient_id: uuid.UUID | None = None,
        service_id: uuid.UUID | None = None,
        status: str | None = None,
        payment_status: str | None = None,
        date_from: datetime.datetime | None = None,
        date_to: datetime.datetime | None = None,
        delivery_mode: str | None = None,
        institution_id: uuid.UUID | None = None,
        page: int = 0,
        size: int = 20,
    ) -> tuple[list[Appointment], int]:
        return await self._appointments.search(
            appointment_number=appointment_number,
            provider_id=provider_id,
            patient_id=patient_id,
            service_id=service_id,
            status=status,
            payment_status=payment_status,
            date_from=date_from,
            date_to=date_to,
            delivery_mode=delivery_mode,
            institution_id=institution_id,
            page=page,
            size=size,
        )

    async def manually_confirm(
        self, appointment: Appointment, *, performed_by: uuid.UUID, reason: str, now: datetime.datetime
    ) -> Appointment:
        if appointment.status not in {
            AppointmentStatus.PENDING_PAYMENT.value,
            AppointmentStatus.PENDING_CONFIRMATION.value,
        }:
            raise AppointmentError.for_code(
                "APPOINTMENT_STATE_INVALID", "Only a pending appointment can be manually confirmed."
            )
        previous = appointment.status
        appointment.status = AppointmentStatus.CONFIRMED.value
        appointment.confirmed_at = now
        if appointment.payment_status == PaymentStatus.PENDING.value:
            appointment.payment_status = PaymentStatus.AUTHORISED.value  # an override, not a real payment capture

        await self._status_history.add(
            AppointmentStatusHistory(
                appointment_id=appointment.id,
                previous_status=previous,
                new_status=appointment.status,
                changed_by=performed_by,
                actor_type="BACK_OFFICE",
                reason_code="MANUAL_OVERRIDE",
                comments=reason,
                source_type="BACK_OFFICE_OVERRIDE",
            )
        )
        await self._outbox.enqueue(
            AppointmentEvent.CONFIRMED,
            {
                "appointmentId": str(appointment.id),
                "appointmentNumber": appointment.appointment_number,
                "manualOverride": True,
            },
            aggregate_id=appointment.id,
        )
        return appointment

    async def correct_status(
        self,
        appointment: Appointment,
        *,
        new_status: str,
        performed_by: uuid.UUID,
        reason: str,
        evidence: str | None,
    ) -> Appointment:
        # Spec 26.6 — an elevated, audited escape hatch. Deliberately does
        # NOT run through `domain.enums.is_transition_allowed`: the whole
        # point of an administrative correction is fixing a status that
        # got stuck via a path the normal state machine doesn't cover.
        # Spec's "must not silently bypass payment or clinical processes"
        # is satisfied by requiring `reason`/`evidence`/an elevated
        # permission at the route layer, not by re-deriving the normal
        # transition rules here.
        previous = appointment.status
        appointment.status = new_status
        await self._status_history.add(
            AppointmentStatusHistory(
                appointment_id=appointment.id,
                previous_status=previous,
                new_status=new_status,
                changed_by=performed_by,
                actor_type="BACK_OFFICE",
                reason_code="ADMIN_CORRECTION",
                comments=f"{reason} | evidence: {evidence}" if evidence else reason,
                source_type="ADMIN_CORRECTION",
            )
        )
        return appointment

    async def block_provider_time(
        self,
        *,
        provider_id: uuid.UUID,
        start_at: datetime.datetime,
        end_at: datetime.datetime,
        timezone: str,
        reason_code: str,
        reason: str | None,
        created_by: uuid.UUID,
    ) -> ProviderAvailabilityException:
        if end_at <= start_at:
            raise AppointmentError.for_code("AVAILABILITY_RULE_INVALID", "The end time must be after the start time.")
        exception = ProviderAvailabilityException(
            provider_id=provider_id,
            exception_type="ADMINISTRATIVE_BLOCK",
            reason_code=reason_code,
            reason=reason,
            start_at=start_at,
            end_at=end_at,
            timezone=timezone,
            source_type="BACK_OFFICE",
            created_by=created_by,
        )
        await self._exceptions.add(exception)
        return exception

    async def create_manual_appointment(
        self,
        *,
        slot_id: uuid.UUID,
        patient_id: uuid.UUID,
        performed_by: uuid.UUID,
        reason: str,
        screening_response_id: uuid.UUID | None,
        now: datetime.datetime,
    ) -> Appointment:
        hold, token = await self._holds.create_hold(
            slot_id=slot_id,
            booking_user_id=patient_id,
            patient_id=patient_id,
            participant_count=1,
            idempotency_key=None,
            now=now,
        )
        appointment = await self._booking.create_appointment(
            hold_id=hold.id,
            hold_token=token,
            booked_by_user_id=patient_id,
            patient_id=patient_id,
            dependant_id=None,
            screening_response_id=screening_response_id,
            reason_for_visit=None,
            accept_cancellation_policy=True,
            requested_display_timezone=None,
            now=now,
        )
        await self._status_history.add(
            AppointmentStatusHistory(
                appointment_id=appointment.id,
                previous_status=appointment.status,
                new_status=appointment.status,
                changed_by=performed_by,
                actor_type="BACK_OFFICE",
                reason_code="MANUAL_BOOKING",
                comments=reason,
                source_type="BACK_OFFICE_MANUAL",
            )
        )
        return appointment
