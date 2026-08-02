"""Provider booking decisions (spec section 17).

`Appointment.provider_confirmation_required` has no real setter yet —
Providers doesn't model "this service requires manual confirmation"
(no such column on `provider_services`), so nothing in the normal booking
flow ever produces a `PENDING_CONFIRMATION` appointment today. Fully
implemented and unit-tested anyway (constructing a `PENDING_CONFIRMATION`
appointment directly, the same way Providers' own tests construct state
directly via `make_provider` rather than only driving it end-to-end) so
wiring in a real "requires confirmation" flag later is a service-level
no-op, not a missing feature.
"""

from __future__ import annotations

import datetime
import uuid

from app.modules.appointments.application.reminder_service import ReminderService
from app.modules.appointments.domain.enums import AppointmentStatus, PaymentStatus
from app.modules.appointments.domain.events import AppointmentEvent
from app.modules.appointments.domain.exceptions import AppointmentError
from app.modules.appointments.domain.models import Appointment, AppointmentStatusHistory
from app.modules.appointments.domain.repositories import (
    AppointmentRepository,
    OutboxRepository,
    SlotRepository,
    StatusHistoryRepository,
)
from app.modules.appointments.domain.rules import compute_slot_status


class ProviderDecisionService:
    def __init__(
        self,
        appointment_repo: AppointmentRepository,
        status_history_repo: StatusHistoryRepository,
        slot_repo: SlotRepository,
        reminders: ReminderService,
        outbox_repo: OutboxRepository,
    ) -> None:
        self._appointments = appointment_repo
        self._status_history = status_history_repo
        self._slots = slot_repo
        self._reminders = reminders
        self._outbox = outbox_repo

    async def accept(
        self, appointment: Appointment, *, provider_user_id: uuid.UUID, now: datetime.datetime
    ) -> Appointment:
        if appointment.status != AppointmentStatus.PENDING_CONFIRMATION.value:
            raise AppointmentError.for_code(
                "APPOINTMENT_STATE_INVALID", "Only a pending-confirmation appointment can be accepted."
            )
        previous = appointment.status
        appointment.status = AppointmentStatus.CONFIRMED.value
        appointment.confirmed_at = now

        await self._status_history.add(
            AppointmentStatusHistory(
                appointment_id=appointment.id,
                previous_status=previous,
                new_status=appointment.status,
                changed_by=provider_user_id,
                actor_type="PROVIDER",
                source_type="PROVIDER_DECISION",
            )
        )
        await self._reminders.schedule_for_appointment(appointment, now=now)
        await self._outbox.enqueue(
            AppointmentEvent.ACCEPTED_BY_PROVIDER, {"appointmentId": str(appointment.id)}, aggregate_id=appointment.id
        )
        await self._outbox.enqueue(
            AppointmentEvent.CONFIRMED,
            {"appointmentId": str(appointment.id), "appointmentNumber": appointment.appointment_number},
            aggregate_id=appointment.id,
        )
        return appointment

    async def decline(
        self,
        appointment: Appointment,
        *,
        provider_user_id: uuid.UUID,
        reason_code: str,
        comments: str | None,
        now: datetime.datetime,
    ) -> Appointment:
        if appointment.status != AppointmentStatus.PENDING_CONFIRMATION.value:
            raise AppointmentError.for_code(
                "APPOINTMENT_STATE_INVALID", "Only a pending-confirmation appointment can be declined."
            )
        previous = appointment.status
        appointment.status = AppointmentStatus.CANCELLED_BY_PROVIDER.value
        appointment.cancelled_at = now
        refund_needed = appointment.payment_status == PaymentStatus.PAID.value
        if refund_needed:
            appointment.payment_status = PaymentStatus.REFUNDED.value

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
                previous_status=previous,
                new_status=appointment.status,
                changed_by=provider_user_id,
                actor_type="PROVIDER",
                reason_code=reason_code,
                comments=comments,
                source_type="PROVIDER_DECISION",
            )
        )
        await self._reminders.cancel_for_appointment(appointment.id)
        await self._outbox.enqueue(
            AppointmentEvent.DECLINED_BY_PROVIDER,
            {"appointmentId": str(appointment.id), "reasonCode": reason_code},
            aggregate_id=appointment.id,
        )
        if refund_needed:
            await self._outbox.enqueue(
                AppointmentEvent.REFUND_REQUESTED,
                {
                    "appointmentId": str(appointment.id),
                    "paymentReference": appointment.payment_reference,
                    "amount": float(appointment.price_amount) if appointment.price_amount else 0.0,
                },
                aggregate_id=appointment.id,
            )
        return appointment
