"""Payment event handling (spec sections 15.2-15.5)."""

from __future__ import annotations

import datetime
import uuid
from decimal import Decimal

from app.modules.appointments.application.reminder_service import ReminderService
from app.modules.appointments.domain.enums import AppointmentStatus, PaymentStatus
from app.modules.appointments.domain.events import AppointmentEvent
from app.modules.appointments.domain.exceptions import AppointmentError
from app.modules.appointments.domain.models import Appointment, AppointmentStatusHistory
from app.modules.appointments.domain.repositories import (
    AppointmentRepository,
    OutboxRepository,
    ProcessedEventRepository,
    SlotRepository,
    StatusHistoryRepository,
)
from app.modules.appointments.domain.rules import compute_slot_status

_CENTS = Decimal("0.01")


class PaymentEventService:
    def __init__(
        self,
        appointment_repo: AppointmentRepository,
        status_history_repo: StatusHistoryRepository,
        slot_repo: SlotRepository,
        processed_event_repo: ProcessedEventRepository,
        reminders: ReminderService,
        outbox_repo: OutboxRepository,
    ) -> None:
        self._appointments = appointment_repo
        self._status_history = status_history_repo
        self._slots = slot_repo
        self._processed_events = processed_event_repo
        self._reminders = reminders
        self._outbox = outbox_repo

    async def handle_payment_completed(
        self,
        *,
        appointment_id: uuid.UUID,
        payment_reference: str,
        amount: float,
        currency: str,
        event_id: uuid.UUID,
        now: datetime.datetime,
    ) -> Appointment:
        if await self._processed_events.has_processed(event_id):
            return await self._require_appointment(appointment_id)  # spec 15.2 step 3 / 37.6 — idempotent replay.

        appointment = await self._appointments.get_by_id_for_update(appointment_id)
        if appointment is None:
            raise AppointmentError.for_code("APPOINTMENT_NOT_FOUND")
        if appointment.payment_reference != payment_reference:
            raise AppointmentError.for_code(
                "APPOINTMENT_PAYMENT_AMOUNT_MISMATCH", "This payment does not belong to this appointment."
            )

        # Spec 15.5 — validate against the *booked* price snapshot, never
        # recalculate from a later provider-service price. Comparing via
        # Decimal (not `round()` on the raw floats) avoids a false
        # mismatch from binary float imprecision on either side — `amount`
        # is external, wire-format input, so `Decimal(str(...))` is the
        # correct way to recover its decimal value.
        expected_amount = appointment.price_amount if appointment.price_amount is not None else Decimal("0.00")
        if Decimal(str(amount)).quantize(_CENTS) != expected_amount.quantize(_CENTS):
            await self._processed_events.mark_processed(event_id, "PaymentCompleted")
            raise AppointmentError.for_code("APPOINTMENT_PAYMENT_AMOUNT_MISMATCH")
        if appointment.price_currency and currency != appointment.price_currency:
            await self._processed_events.mark_processed(event_id, "PaymentCompleted")
            raise AppointmentError.for_code("APPOINTMENT_PAYMENT_CURRENCY_MISMATCH")

        if (
            appointment.status == AppointmentStatus.CONFIRMED.value
            and appointment.payment_status == PaymentStatus.PAID.value
        ):
            await self._processed_events.mark_processed(event_id, "PaymentCompleted")
            return appointment  # already applied

        previous_status = appointment.status
        appointment.payment_status = PaymentStatus.PAID.value
        appointment.status = AppointmentStatus.CONFIRMED.value
        appointment.confirmed_at = now

        await self._status_history.add(
            AppointmentStatusHistory(
                appointment_id=appointment.id,
                previous_status=previous_status,
                new_status=appointment.status,
                actor_type="SYSTEM",
                source_type="PAYMENT_COMPLETED",
                source_reference=payment_reference,
            )
        )
        await self._reminders.schedule_for_appointment(appointment, now=now)
        await self._processed_events.mark_processed(event_id, "PaymentCompleted")

        await self._outbox.enqueue(
            AppointmentEvent.CONFIRMED,
            {
                "appointmentId": str(appointment.id),
                "appointmentNumber": appointment.appointment_number,
                "providerId": str(appointment.provider_id),
                "serviceId": str(appointment.service_id),
                "startAt": appointment.start_at.isoformat(),
                "endAt": appointment.end_at.isoformat(),
                "deliveryMode": appointment.delivery_mode,
            },
            aggregate_id=appointment.id,
        )
        return appointment

    async def handle_payment_failed(
        self, *, appointment_id: uuid.UUID, payment_reference: str, reason: str | None, event_id: uuid.UUID
    ) -> Appointment:
        if await self._processed_events.has_processed(event_id):
            return await self._require_appointment(appointment_id)

        appointment = await self._appointments.get_by_id_for_update(appointment_id)
        if appointment is None:
            raise AppointmentError.for_code("APPOINTMENT_NOT_FOUND")

        # Spec 15.3 — may remain PENDING_PAYMENT until the deadline if
        # retry is permitted, so `status` is left untouched here; only the
        # payment status reflects the failed attempt. The scheduled
        # deadline-expiry job (`handle_payment_expiry`) is what eventually
        # moves the appointment out of PENDING_PAYMENT if no retry succeeds.
        if appointment.status == AppointmentStatus.PENDING_PAYMENT.value:
            appointment.payment_status = PaymentStatus.FAILED.value

        await self._processed_events.mark_processed(event_id, "PaymentFailed")
        return appointment

    async def handle_payment_expiry(self, *, now: datetime.datetime) -> int:
        """Spec 15.4 — scheduled job."""
        expired = await self._appointments.list_payment_deadline_expired(now=now)
        count = 0
        for appointment in expired:
            previous_status = appointment.status
            appointment.status = AppointmentStatus.EXPIRED.value
            appointment.payment_status = PaymentStatus.CANCELLED.value

            slot = await self._slots.get_by_id_for_update(appointment.slot_id) if appointment.slot_id else None
            if slot is not None:
                slot.booked_capacity = max(0, slot.booked_capacity - 1)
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
                    previous_status=previous_status,
                    new_status=appointment.status,
                    actor_type="SYSTEM",
                    reason_code="PAYMENT_DEADLINE_EXPIRED",
                    source_type="SCHEDULED_TASK",
                )
            )
            await self._reminders.cancel_for_appointment(appointment.id)
            await self._outbox.enqueue(
                AppointmentEvent.EXPIRED,
                {"appointmentId": str(appointment.id), "appointmentNumber": appointment.appointment_number},
                aggregate_id=appointment.id,
            )
            count += 1
        return count

    async def _require_appointment(self, appointment_id: uuid.UUID) -> Appointment:
        appointment = await self._appointments.get_by_id(appointment_id)
        if appointment is None:
            raise AppointmentError.for_code("APPOINTMENT_NOT_FOUND")
        return appointment
