"""Appointment cancellation (spec section 19).

Reuses `domain.enums.APPOINTMENT_STATUS_TRANSITIONS` to decide whether a
given canceller may act from the appointment's current state — that
table already encodes spec 6.3's restriction that `IN_PROGRESS` only
transitions to `COMPLETED`/`CANCELLED_BY_PLATFORM`, so a patient/provider
cancellation attempt against an in-progress appointment is rejected by
the same mechanism as everywhere else, not a special case here (spec
37.9's "Cancel In-Progress Appointment ... Elevated incident workflow is
required" — only `BACK_OFFICE`'s target status is reachable from
`IN_PROGRESS`).
"""

from __future__ import annotations

import datetime
import uuid

from app.modules.appointments.application.reminder_service import ReminderService
from app.modules.appointments.domain.enums import AppointmentStatus, PaymentStatus, is_transition_allowed
from app.modules.appointments.domain.events import AppointmentEvent, AppointmentNotification
from app.modules.appointments.domain.exceptions import AppointmentError
from app.modules.appointments.domain.models import (
    Appointment,
    AppointmentCancellation,
    AppointmentStatusHistory,
)
from app.modules.appointments.domain.repositories import (
    AppointmentRepository,
    CancellationRepository,
    OutboxRepository,
    SlotRepository,
    StatusHistoryRepository,
)
from app.modules.appointments.domain.rules import compute_slot_status, evaluate_cancellation

_CANCELLER_TARGET_STATUS = {
    "PATIENT": AppointmentStatus.CANCELLED_BY_PATIENT.value,
    "PROVIDER": AppointmentStatus.CANCELLED_BY_PROVIDER.value,
    "BACK_OFFICE": AppointmentStatus.CANCELLED_BY_PLATFORM.value,
    "SYSTEM": AppointmentStatus.CANCELLED_BY_PLATFORM.value,
}


class CancellationService:
    def __init__(
        self,
        appointment_repo: AppointmentRepository,
        cancellation_repo: CancellationRepository,
        status_history_repo: StatusHistoryRepository,
        slot_repo: SlotRepository,
        reminders: ReminderService,
        outbox_repo: OutboxRepository,
    ) -> None:
        self._appointments = appointment_repo
        self._cancellations = cancellation_repo
        self._status_history = status_history_repo
        self._slots = slot_repo
        self._reminders = reminders
        self._outbox = outbox_repo

    async def cancel(
        self,
        appointment: Appointment,
        *,
        canceller_type: str,
        cancelled_by: uuid.UUID | None,
        reason_code: str,
        comments: str | None,
        now: datetime.datetime,
    ) -> tuple[Appointment, AppointmentCancellation]:
        if appointment.status in {
            AppointmentStatus.CANCELLED_BY_PATIENT.value,
            AppointmentStatus.CANCELLED_BY_PROVIDER.value,
            AppointmentStatus.CANCELLED_BY_PLATFORM.value,
        }:
            raise AppointmentError.for_code("APPOINTMENT_ALREADY_CANCELLED")
        if appointment.status == AppointmentStatus.COMPLETED.value:
            raise AppointmentError.for_code("APPOINTMENT_ALREADY_COMPLETED")

        target_status = _CANCELLER_TARGET_STATUS[canceller_type]
        if not is_transition_allowed(appointment.status, target_status):
            raise AppointmentError.for_code(
                "APPOINTMENT_CANCELLATION_NOT_ALLOWED", "This appointment cannot be cancelled in its current state."
            )

        outcome = evaluate_cancellation(
            now=now,
            appointment_start_at=appointment.start_at,
            price_amount=appointment.price_amount,
            policy_snapshot=appointment.cancellation_policy_snapshot,
            canceller_type=canceller_type,
        )

        previous_status = appointment.status
        appointment.status = target_status
        appointment.cancelled_at = now
        if appointment.payment_status == PaymentStatus.PAID.value:
            appointment.payment_status = (
                PaymentStatus.PARTIALLY_REFUNDED.value if outcome.fee > 0 else PaymentStatus.REFUNDED.value
            )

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

        cancellation = AppointmentCancellation(
            appointment_id=appointment.id,
            cancelled_by=cancelled_by,
            canceller_type=canceller_type,
            reason_code=reason_code,
            comments=comments,
            cancellation_fee=outcome.fee,
            refund_amount=outcome.refund_amount,
            currency=appointment.price_currency,
            # JSONB, not a Numeric column — Decimal isn't JSON-serializable,
            # so this crosses back to float here same as the outbox
            # payloads below.
            policy_result={"fee": float(outcome.fee), "refundAmount": float(outcome.refund_amount)},
        )
        await self._cancellations.add(cancellation)

        await self._status_history.add(
            AppointmentStatusHistory(
                appointment_id=appointment.id,
                previous_status=previous_status,
                new_status=appointment.status,
                changed_by=cancelled_by,
                actor_type=canceller_type,
                reason_code=reason_code,
                comments=comments,
                source_type="CANCELLATION",
            )
        )
        await self._reminders.cancel_for_appointment(appointment.id)

        event_type = {
            "PATIENT": AppointmentEvent.CANCELLED_BY_PATIENT,
            "PROVIDER": AppointmentEvent.CANCELLED_BY_PROVIDER,
        }.get(canceller_type, AppointmentEvent.CANCELLED_BY_PLATFORM)
        await self._outbox.enqueue(
            event_type,
            {
                "appointmentId": str(appointment.id),
                "reasonCode": reason_code,
                "cancellationFee": float(outcome.fee),
                "refundAmount": float(outcome.refund_amount),
                "notificationCommand": AppointmentNotification.CANCELLED,
                "channel": "EMAIL",
            },
            aggregate_id=appointment.id,
        )
        if outcome.refund_amount > 0:
            await self._outbox.enqueue(
                AppointmentEvent.REFUND_REQUESTED,
                {
                    "appointmentId": str(appointment.id),
                    "paymentReference": appointment.payment_reference,
                    "amount": float(outcome.refund_amount),
                    "notificationCommand": AppointmentNotification.REFUND_INITIATED,
                    "channel": "EMAIL",
                },
                aggregate_id=appointment.id,
            )
        return appointment, cancellation
