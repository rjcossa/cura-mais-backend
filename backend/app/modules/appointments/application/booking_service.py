"""Appointment booking (spec sections 13, 14).

Follows the booking transaction exactly: lock hold → validate → lock slot
→ create appointment/participants → consume hold → bump booked capacity →
status history → reminders → outbox events — all inside one DB
transaction. Per spec 14 ("payment-provider communication must not occur
while holding database locks"), the payment *reference* shown in the
synchronous response is generated deterministically in-process
(`PAY-{appointmentNumber}`, matching spec 13.1's own example exactly) —
the actual mocked `PaymentPort.request_payment` call happens later, via
outbox delivery, never inline here.
"""

from __future__ import annotations

import datetime
import uuid
from decimal import Decimal

from app.core.config import Settings
from app.modules.appointments.application.reminder_service import ReminderService
from app.modules.appointments.application.slot_hold_service import verify_hold_token
from app.modules.appointments.domain.enums import AppointmentStatus, PaymentStatus
from app.modules.appointments.domain.events import AppointmentEvent
from app.modules.appointments.domain.exceptions import AppointmentError
from app.modules.appointments.domain.models import (
    Appointment,
    AppointmentParticipant,
    AppointmentStatusHistory,
)
from app.modules.appointments.domain.repositories import (
    AppointmentRepository,
    HoldRepository,
    OutboxRepository,
    ParticipantRepository,
    SlotRepository,
    StatusHistoryRepository,
)
from app.modules.appointments.domain.rules import (
    CancellationPolicy,
    compute_check_in_opens_at,
    compute_slot_status,
    is_patient_age_allowed,
)
from app.modules.appointments.infrastructure.identity_adapter import IdentityAdapter
from app.modules.appointments.infrastructure.providers_adapter import ProvidersAdapter
from app.shared.screening.port import ScreeningPort


class BookingService:
    def __init__(
        self,
        appointment_repo: AppointmentRepository,
        participant_repo: ParticipantRepository,
        status_history_repo: StatusHistoryRepository,
        hold_repo: HoldRepository,
        slot_repo: SlotRepository,
        outbox_repo: OutboxRepository,
        reminders: ReminderService,
        providers: ProvidersAdapter,
        identity: IdentityAdapter,
        screening: ScreeningPort,
        settings: Settings,
    ) -> None:
        self._appointments = appointment_repo
        self._participants = participant_repo
        self._status_history = status_history_repo
        self._holds = hold_repo
        self._slots = slot_repo
        self._outbox = outbox_repo
        self._reminders = reminders
        self._providers = providers
        self._identity = identity
        self._screening = screening
        self._settings = settings

    async def create_appointment(
        self,
        *,
        hold_id: uuid.UUID,
        hold_token: str,
        booked_by_user_id: uuid.UUID,
        patient_id: uuid.UUID,
        dependant_id: uuid.UUID | None,
        screening_response_id: uuid.UUID | None,
        reason_for_visit: str | None,
        accept_cancellation_policy: bool,
        requested_display_timezone: str | None,
        now: datetime.datetime,
    ) -> Appointment:
        if not accept_cancellation_policy:
            raise AppointmentError.for_code("APPOINTMENT_CANCELLATION_POLICY_NOT_ACCEPTED")
        if not await self._identity.is_user_active(booked_by_user_id):
            raise AppointmentError.for_code("APPOINTMENT_BOOKING_NOT_ALLOWED", "Your account is not active.")
        if not await self._identity.can_user_manage_patient(booked_by_user_id, patient_id):
            raise AppointmentError.for_code(
                "APPOINTMENT_BOOKING_NOT_ALLOWED", "You are not authorised to book for this patient."
            )

        hold = await self._holds.get_by_id_for_update(hold_id)
        if hold is None:
            raise AppointmentError.for_code("APPOINTMENT_HOLD_NOT_FOUND")
        if hold.booking_user_id != booked_by_user_id or not verify_hold_token(
            hold, hold_token, self._settings.token_hash_pepper
        ):
            raise AppointmentError.for_code("APPOINTMENT_HOLD_OWNERSHIP_INVALID")
        if hold.status == "CONSUMED":
            raise AppointmentError.for_code("APPOINTMENT_HOLD_ALREADY_CONSUMED")
        if hold.status != "ACTIVE" or hold.expires_at <= now:
            raise AppointmentError.for_code("APPOINTMENT_HOLD_EXPIRED")

        slot = await self._slots.get_by_id_for_update(hold.slot_id)
        if slot is None:
            raise AppointmentError.for_code("APPOINTMENT_SLOT_NOT_FOUND")

        provider = await self._providers.get_provider(slot.provider_id)
        if provider is None or not provider.bookable:
            raise AppointmentError.for_code("APPOINTMENT_PROVIDER_NOT_BOOKABLE")
        service = await self._providers.get_service(slot.service_id)
        if service is None or service.status != "ACTIVE":
            raise AppointmentError.for_code("APPOINTMENT_SERVICE_NOT_ACTIVE")
        if slot.delivery_mode not in service.delivery_modes:
            raise AppointmentError.for_code("APPOINTMENT_DELIVERY_MODE_INVALID")

        date_of_birth = await self._identity.get_patient_date_of_birth(patient_id)
        if not is_patient_age_allowed(
            date_of_birth=date_of_birth,
            minimum_age=service.minimum_patient_age,
            maximum_age=service.maximum_patient_age,
            reference_date=now.date(),
        ):
            raise AppointmentError.for_code("APPOINTMENT_PATIENT_AGE_NOT_ALLOWED")

        screening_completed = False
        if service.requires_pre_screening:
            eligibility = await self._screening.validate_screening_eligibility(
                patient_id=patient_id, service_id=service.id, screening_response_id=screening_response_id
            )
            if not eligibility.completed:
                raise AppointmentError.for_code("APPOINTMENT_SCREENING_REQUIRED")
            if not eligibility.eligible:
                raise AppointmentError.for_code("APPOINTMENT_SCREENING_NOT_ELIGIBLE")
            screening_completed = True

        conflict = await self._appointments.find_patient_conflict(patient_id, slot.start_at, slot.end_at)
        if conflict is not None:
            raise AppointmentError.for_code("APPOINTMENT_PATIENT_CONFLICT")

        location_snapshot = None
        if slot.location_id is not None:
            locations = await self._providers.get_provider_locations(slot.provider_id)
            location = next((loc for loc in locations if loc.id == slot.location_id), None)
            if location is None:
                raise AppointmentError.for_code("APPOINTMENT_LOCATION_INVALID")
            location_snapshot = {"id": str(location.id), "name": location.name, "locationType": location.location_type}

        appointment_number = await self._generate_appointment_number(now)
        pro_bono = service.pro_bono
        status = AppointmentStatus.CONFIRMED.value if pro_bono else AppointmentStatus.PENDING_PAYMENT.value
        payment_status = PaymentStatus.NOT_REQUIRED.value if pro_bono else PaymentStatus.PENDING.value
        payment_deadline = (
            None if pro_bono else now + datetime.timedelta(minutes=self._settings.appointment_hold_duration_minutes)
        )
        payment_reference = None if pro_bono else f"PAY-{appointment_number}"

        policy = CancellationPolicy(
            free_cancellation_hours_before=self._settings.appointment_free_cancellation_hours_before,
            late_cancellation_fee_percentage=self._settings.appointment_late_cancellation_fee_percentage,
            no_show_fee_percentage=self._settings.appointment_no_show_fee_percentage,
            max_reschedule_count=self._settings.appointment_max_reschedule_count,
            reschedule_notice_hours=self._settings.appointment_reschedule_notice_hours,
        )

        appointment = Appointment(
            appointment_number=appointment_number,
            slot_id=slot.id,
            provider_id=slot.provider_id,
            service_id=slot.service_id,
            location_id=slot.location_id,
            booked_by_user_id=booked_by_user_id,
            delivery_mode=slot.delivery_mode,
            start_at=slot.start_at,
            end_at=slot.end_at,
            provider_timezone=slot.provider_timezone,
            requested_display_timezone=requested_display_timezone,
            status=status,
            payment_status=payment_status,
            # `service.price` is the cross-module `ServiceSummary` DTO's
            # `float` (Providers' own port boundary already normalises
            # Decimal -> float there); `Decimal(str(...))` recovers the
            # exact decimal value rather than the float's binary
            # approximation before it lands in this Numeric column.
            price_amount=None if pro_bono else Decimal(str(service.price)) if service.price is not None else None,
            price_currency=None if pro_bono else service.currency,
            pro_bono=pro_bono,
            payment_reference=payment_reference,
            payment_deadline=payment_deadline,
            screening_required=service.requires_pre_screening,
            screening_completed=screening_completed,
            screening_response_id=screening_response_id,
            cancellation_policy_snapshot=policy.to_snapshot(),
            service_snapshot={"id": str(service.id), "name": service.name, "durationMinutes": service.duration_minutes},
            provider_snapshot={"id": str(provider.id), "displayName": provider.display_name},
            location_snapshot=location_snapshot,
            check_in_opens_at=compute_check_in_opens_at(start_at=slot.start_at, delivery_mode=slot.delivery_mode),
        )
        if status == AppointmentStatus.CONFIRMED.value:
            appointment.confirmed_at = now
        await self._appointments.add(appointment)

        await self._participants.add(
            AppointmentParticipant(
                appointment_id=appointment.id,
                participant_type="DEPENDANT" if dependant_id else "PATIENT",
                user_id=booked_by_user_id,
                patient_id=patient_id,
                dependant_id=dependant_id,
                attendance_status="EXPECTED",
            )
        )

        hold.status = "CONSUMED"
        hold.consumed_at = now
        slot.held_capacity = max(0, slot.held_capacity - hold.participant_count)
        slot.booked_capacity += hold.participant_count
        slot.status = compute_slot_status(
            capacity=slot.capacity,
            held_capacity=slot.held_capacity,
            booked_capacity=slot.booked_capacity,
            current_status=slot.status,
        )
        await self._slots.flush()

        await self._status_history.add(
            AppointmentStatusHistory(
                appointment_id=appointment.id,
                previous_status=None,
                new_status=status,
                changed_by=booked_by_user_id,
                actor_type="PATIENT",
                source_type="BOOKING",
            )
        )

        if status == AppointmentStatus.CONFIRMED.value:
            await self._reminders.schedule_for_appointment(appointment, now=now)

        await self._outbox.enqueue(
            AppointmentEvent.BOOKING_CREATED,
            {
                "appointmentId": str(appointment.id),
                "appointmentNumber": appointment_number,
                "providerId": str(slot.provider_id),
                "serviceId": str(slot.service_id),
                "startAt": slot.start_at.isoformat(),
                "endAt": slot.end_at.isoformat(),
                "deliveryMode": slot.delivery_mode,
            },
            aggregate_id=appointment.id,
        )
        if pro_bono:
            await self._outbox.enqueue(
                AppointmentEvent.CONFIRMED,
                {
                    "appointmentId": str(appointment.id),
                    "appointmentNumber": appointment_number,
                    "providerId": str(slot.provider_id),
                    "serviceId": str(slot.service_id),
                    "startAt": slot.start_at.isoformat(),
                    "endAt": slot.end_at.isoformat(),
                    "deliveryMode": slot.delivery_mode,
                },
                aggregate_id=appointment.id,
            )
        else:
            await self._outbox.enqueue(
                AppointmentEvent.PAYMENT_REQUESTED,
                {
                    "appointmentId": str(appointment.id),
                    "payerUserId": str(booked_by_user_id),
                    "amount": float(service.price) if service.price is not None else 0.0,
                    "currency": service.currency,
                    "paymentDeadline": payment_deadline.isoformat() if payment_deadline else None,
                    "idempotencyReference": appointment_number,
                    "proBono": False,
                },
                aggregate_id=appointment.id,
            )

        return appointment

    async def _generate_appointment_number(self, now: datetime.datetime) -> str:
        # A tiny race window exists between this count and the row's
        # INSERT under real concurrency (two simultaneous bookings could
        # compute the same number) — the column's UNIQUE constraint turns
        # that into a clean failure rather than silent data corruption,
        # and this endpoint is idempotency-key-protected at the route
        # layer, so a client-visible retry is always safe. Not worth a
        # dedicated sequence for this stage — same trade-off noted
        # wherever else this codebase generates a human-facing number.
        year = now.year
        count = await self._appointments.count_for_year(year)
        return f"APT-{year}-{count + 1:06d}"
