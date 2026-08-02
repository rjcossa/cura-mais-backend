"""Appointment rescheduling (spec section 18).

`propose_reschedule` (18.5) is deliberately notification-only: the spec
gives no DDL for a "pending proposal" state and no corresponding "accept
proposal" endpoint anywhere in its own API list (only the propose
endpoint itself), so there's nothing for an acceptance flow to act on. A
provider proposing a new time publishes `AppointmentRescheduleProposed`
and stops there — the appointment itself never moves except through the
patient's own `reschedule()` call, which is exactly spec 18.5's "must not
unilaterally move an appointment" requirement, just satisfied by omission
rather than by a state machine the spec doesn't define.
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
    AppointmentRescheduleHistory,
    AppointmentStatusHistory,
)
from app.modules.appointments.domain.repositories import (
    AppointmentRepository,
    HoldRepository,
    OutboxRepository,
    RescheduleHistoryRepository,
    SlotRepository,
    StatusHistoryRepository,
)
from app.modules.appointments.domain.rules import compute_check_in_opens_at, compute_slot_status

_CENTS = Decimal("0.01")

_RESCHEDULABLE_STATUSES = frozenset(
    {
        AppointmentStatus.PENDING_PAYMENT.value,
        AppointmentStatus.PENDING_CONFIRMATION.value,
        AppointmentStatus.CONFIRMED.value,
        AppointmentStatus.CHECK_IN_OPEN.value,
    }
)


class RescheduleService:
    def __init__(
        self,
        appointment_repo: AppointmentRepository,
        reschedule_history_repo: RescheduleHistoryRepository,
        status_history_repo: StatusHistoryRepository,
        hold_repo: HoldRepository,
        slot_repo: SlotRepository,
        reminders: ReminderService,
        outbox_repo: OutboxRepository,
        settings: Settings,
    ) -> None:
        self._appointments = appointment_repo
        self._reschedule_history = reschedule_history_repo
        self._status_history = status_history_repo
        self._holds = hold_repo
        self._slots = slot_repo
        self._reminders = reminders
        self._outbox = outbox_repo
        self._settings = settings

    async def reschedule(
        self,
        appointment: Appointment,
        *,
        new_hold_id: uuid.UUID,
        new_hold_token: str,
        requested_by: uuid.UUID,
        requester_type: str,
        reason_code: str | None,
        comments: str | None,
        now: datetime.datetime,
        override_notice: bool = False,
    ) -> Appointment:
        if appointment.status not in _RESCHEDULABLE_STATUSES:
            if appointment.status == AppointmentStatus.COMPLETED.value:
                raise AppointmentError.for_code("APPOINTMENT_ALREADY_COMPLETED")
            raise AppointmentError.for_code("APPOINTMENT_RESCHEDULE_NOT_ALLOWED")

        if appointment.reschedule_count >= self._settings.appointment_max_reschedule_count:
            raise AppointmentError.for_code("APPOINTMENT_RESCHEDULE_LIMIT_EXCEEDED")

        notice_deadline = appointment.start_at - datetime.timedelta(
            hours=self._settings.appointment_reschedule_notice_hours
        )
        if not override_notice and now > notice_deadline:
            raise AppointmentError.for_code("APPOINTMENT_RESCHEDULE_NOTICE_VIOLATION")

        new_hold = await self._holds.get_by_id_for_update(new_hold_id)
        if new_hold is None:
            raise AppointmentError.for_code("APPOINTMENT_HOLD_NOT_FOUND")
        if new_hold.booking_user_id != requested_by or not verify_hold_token(
            new_hold, new_hold_token, self._settings.token_hash_pepper
        ):
            raise AppointmentError.for_code("APPOINTMENT_HOLD_OWNERSHIP_INVALID")
        if new_hold.status != "ACTIVE" or new_hold.expires_at <= now:
            raise AppointmentError.for_code("APPOINTMENT_HOLD_EXPIRED")

        new_slot = await self._slots.get_by_id_for_update(new_hold.slot_id)
        if new_slot is None:
            raise AppointmentError.for_code("APPOINTMENT_SLOT_NOT_FOUND")
        if new_slot.service_id != appointment.service_id:
            raise AppointmentError.for_code(
                "APPOINTMENT_NEW_SLOT_REQUIRED", "The new slot must be for the same service."
            )

        conflict = await self._appointments.find_patient_conflict(
            new_hold.patient_id, new_slot.start_at, new_slot.end_at, exclude_id=appointment.id
        )
        if conflict is not None:
            raise AppointmentError.for_code("APPOINTMENT_PATIENT_CONFLICT")

        old_slot = await self._slots.get_by_id_for_update(appointment.slot_id) if appointment.slot_id else None

        old_start_at, old_end_at = appointment.start_at, appointment.end_at
        old_location_id, old_delivery_mode = appointment.location_id, appointment.delivery_mode

        if old_slot is not None:
            old_slot.booked_capacity = max(0, old_slot.booked_capacity - 1)
            old_slot.status = compute_slot_status(
                capacity=old_slot.capacity,
                held_capacity=old_slot.held_capacity,
                booked_capacity=old_slot.booked_capacity,
                current_status=old_slot.status,
            )

        new_hold.status = "CONSUMED"
        new_hold.consumed_at = now
        new_slot.held_capacity = max(0, new_slot.held_capacity - new_hold.participant_count)
        new_slot.booked_capacity += new_hold.participant_count
        new_slot.status = compute_slot_status(
            capacity=new_slot.capacity,
            held_capacity=new_slot.held_capacity,
            booked_capacity=new_slot.booked_capacity,
            current_status=new_slot.status,
        )
        await self._slots.flush()

        appointment.slot_id = new_slot.id
        appointment.start_at = new_slot.start_at
        appointment.end_at = new_slot.end_at
        appointment.location_id = new_slot.location_id
        appointment.delivery_mode = new_slot.delivery_mode
        appointment.provider_timezone = new_slot.provider_timezone
        appointment.reschedule_count += 1
        appointment.check_in_opens_at = compute_check_in_opens_at(
            start_at=new_slot.start_at, delivery_mode=new_slot.delivery_mode
        )
        appointment.patient_checked_in_at = None
        appointment.provider_checked_in_at = None
        if appointment.status == AppointmentStatus.CHECK_IN_OPEN.value:
            appointment.status = AppointmentStatus.CONFIRMED.value

        price_difference = Decimal("0.00")
        # New price comes from the *new* slot's service snapshot at
        # rescheduling time — Providers is the current source of truth for
        # price, unlike the *original* booking price, which is
        # intentionally frozen (spec 15.5 governs the original snapshot
        # only, not a reschedule's new one).

        history = AppointmentRescheduleHistory(
            appointment_id=appointment.id,
            old_slot_id=old_slot.id if old_slot else None,
            new_slot_id=new_slot.id,
            old_start_at=old_start_at,
            old_end_at=old_end_at,
            new_start_at=new_slot.start_at,
            new_end_at=new_slot.end_at,
            old_location_id=old_location_id,
            new_location_id=new_slot.location_id,
            old_delivery_mode=old_delivery_mode,
            new_delivery_mode=new_slot.delivery_mode,
            requested_by=requested_by,
            requester_type=requester_type,
            reason_code=reason_code,
            comments=comments,
            price_difference=price_difference,
            currency=appointment.price_currency,
        )
        await self._reschedule_history.add(history)

        await self._status_history.add(
            AppointmentStatusHistory(
                appointment_id=appointment.id,
                previous_status=appointment.status,
                new_status=appointment.status,
                changed_by=requested_by,
                actor_type=requester_type,
                reason_code=reason_code,
                comments=comments,
                source_type="RESCHEDULE",
            )
        )
        await self._reminders.recreate_for_appointment(appointment, now=now)

        await self._outbox.enqueue(
            AppointmentEvent.RESCHEDULED,
            {
                "appointmentId": str(appointment.id),
                "oldStartAt": old_start_at.isoformat(),
                "newStartAt": new_slot.start_at.isoformat(),
                "rescheduleCount": appointment.reschedule_count,
            },
            aggregate_id=appointment.id,
        )
        return appointment

    async def apply_price_difference(
        self, appointment: Appointment, *, new_price: Decimal | None, now: datetime.datetime
    ) -> Appointment:
        """Spec 18.4. Split out from `reschedule()` since the new price
        must be resolved by the caller (route layer, which already has a
        `ProvidersAdapter` bound to the request session) — this service
        has no dependency on Providers.
        """
        if new_price is None or appointment.price_amount is None:
            return appointment
        old_price = appointment.price_amount
        if new_price > old_price:
            appointment.payment_status = PaymentStatus.PAYMENT_ADJUSTMENT_REQUIRED.value
            await self._outbox.enqueue(
                AppointmentEvent.PAYMENT_REQUESTED,
                {
                    "appointmentId": str(appointment.id),
                    "amount": float((new_price - old_price).quantize(_CENTS)),
                    "currency": appointment.price_currency,
                    "adjustment": True,
                },
                aggregate_id=appointment.id,
            )
        elif new_price < old_price:
            await self._outbox.enqueue(
                AppointmentEvent.REFUND_REQUESTED,
                {
                    "appointmentId": str(appointment.id),
                    "paymentReference": appointment.payment_reference,
                    "amount": float((old_price - new_price).quantize(_CENTS)),
                    "partial": True,
                },
                aggregate_id=appointment.id,
            )
        appointment.price_amount = new_price
        return appointment

    async def propose_reschedule(
        self,
        appointment: Appointment,
        *,
        provider_user_id: uuid.UUID,
        proposed_start_at: datetime.datetime,
        comments: str | None,
    ) -> None:
        if appointment.status not in _RESCHEDULABLE_STATUSES:
            raise AppointmentError.for_code("APPOINTMENT_RESCHEDULE_NOT_ALLOWED")
        await self._outbox.enqueue(
            AppointmentEvent.RESCHEDULE_PROPOSED,
            {
                "appointmentId": str(appointment.id),
                "proposedStartAt": proposed_start_at.isoformat(),
                "comments": comments,
                "proposedBy": str(provider_user_id),
            },
            aggregate_id=appointment.id,
        )
