"""No-show processing (spec section 21)."""

from __future__ import annotations

import datetime
import uuid

from app.core.config import Settings
from app.modules.appointments.application.reminder_service import ReminderService
from app.modules.appointments.domain.enums import AppointmentStatus, PaymentStatus, is_transition_allowed
from app.modules.appointments.domain.events import AppointmentEvent, AppointmentNotification
from app.modules.appointments.domain.exceptions import AppointmentError
from app.modules.appointments.domain.models import Appointment, AppointmentStatusHistory
from app.modules.appointments.domain.repositories import (
    AppointmentRepository,
    OutboxRepository,
    ParticipantRepository,
    StatusHistoryRepository,
)
from app.modules.appointments.domain.rules import evaluate_no_show_charge, is_no_show_grace_period_elapsed


class NoShowService:
    def __init__(
        self,
        appointment_repo: AppointmentRepository,
        participant_repo: ParticipantRepository,
        status_history_repo: StatusHistoryRepository,
        reminders: ReminderService,
        outbox_repo: OutboxRepository,
        settings: Settings,
    ) -> None:
        self._appointments = appointment_repo
        self._participants = participant_repo
        self._status_history = status_history_repo
        self._reminders = reminders
        self._outbox = outbox_repo
        self._settings = settings

    async def mark_patient_no_show(
        self, appointment: Appointment, *, marked_by: uuid.UUID | None, now: datetime.datetime, override: bool = False
    ) -> Appointment:
        if not override and not is_no_show_grace_period_elapsed(
            start_at=appointment.start_at,
            now=now,
            grace_minutes=self._settings.appointment_patient_no_show_grace_minutes,
        ):
            raise AppointmentError.for_code(
                "APPOINTMENT_STATE_INVALID", "The no-show grace period has not yet elapsed."
            )
        if not is_transition_allowed(appointment.status, AppointmentStatus.NO_SHOW_PATIENT.value):
            raise AppointmentError.for_code("APPOINTMENT_STATE_INVALID")

        previous = appointment.status
        appointment.status = AppointmentStatus.NO_SHOW_PATIENT.value

        outcome = evaluate_no_show_charge(
            price_amount=appointment.price_amount,
            policy_snapshot=appointment.cancellation_policy_snapshot,
        )
        if appointment.payment_status == PaymentStatus.PAID.value and outcome.refund_amount > 0:
            appointment.payment_status = PaymentStatus.PARTIALLY_REFUNDED.value

        participants = await self._participants.list_for_appointment(appointment.id)
        for participant in participants:
            if participant.participant_type in {"PATIENT", "DEPENDANT"}:
                participant.attendance_status = "NO_SHOW"
        await self._participants.flush()

        await self._status_history.add(
            AppointmentStatusHistory(
                appointment_id=appointment.id,
                previous_status=previous,
                new_status=appointment.status,
                changed_by=marked_by,
                actor_type="SYSTEM" if marked_by is None else "PROVIDER",
                source_type="NO_SHOW",
            )
        )
        await self._reminders.cancel_for_appointment(appointment.id)
        await self._outbox.enqueue(
            AppointmentEvent.PATIENT_NO_SHOW,
            {
                "appointmentId": str(appointment.id),
                "chargeAmount": float(outcome.fee),
                "notificationCommand": AppointmentNotification.PATIENT_NO_SHOW,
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
                },
                aggregate_id=appointment.id,
            )
        return appointment

    async def mark_provider_no_show(
        self, appointment: Appointment, *, marked_by: uuid.UUID | None, now: datetime.datetime, override: bool = False
    ) -> Appointment:
        if not override and not is_no_show_grace_period_elapsed(
            start_at=appointment.start_at,
            now=now,
            grace_minutes=self._settings.appointment_provider_no_show_grace_minutes,
        ):
            raise AppointmentError.for_code(
                "APPOINTMENT_STATE_INVALID", "The no-show grace period has not yet elapsed."
            )
        if not is_transition_allowed(appointment.status, AppointmentStatus.NO_SHOW_PROVIDER.value):
            raise AppointmentError.for_code("APPOINTMENT_STATE_INVALID")

        previous = appointment.status
        appointment.status = AppointmentStatus.NO_SHOW_PROVIDER.value
        full_refund = appointment.payment_status == PaymentStatus.PAID.value
        if full_refund:
            appointment.payment_status = PaymentStatus.REFUNDED.value

        await self._status_history.add(
            AppointmentStatusHistory(
                appointment_id=appointment.id,
                previous_status=previous,
                new_status=appointment.status,
                changed_by=marked_by,
                actor_type="SYSTEM" if marked_by is None else "BACK_OFFICE",
                source_type="NO_SHOW",
            )
        )
        await self._reminders.cancel_for_appointment(appointment.id)
        await self._outbox.enqueue(
            AppointmentEvent.PROVIDER_NO_SHOW,
            {
                "appointmentId": str(appointment.id),
                "notificationCommand": AppointmentNotification.PROVIDER_NO_SHOW,
                "channel": "EMAIL",
            },
            aggregate_id=appointment.id,
        )
        if full_refund:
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

    async def process_no_show_candidates(self, *, now: datetime.datetime) -> int:
        """Spec 21's scheduled evaluation — flags candidates whose grace
        period has elapsed as a patient no-show by default (the common
        case: the patient didn't check in). Provider no-shows require a
        human/escalation judgement call per spec 21.2 ("a platform or
        patient escalation confirms the no-show") and aren't auto-applied.
        """
        candidates = await self._appointments.list_no_show_candidates(now=now)
        count = 0
        for appointment in candidates:
            if appointment.patient_checked_in_at is not None:
                continue
            if not is_no_show_grace_period_elapsed(
                start_at=appointment.start_at,
                now=now,
                grace_minutes=self._settings.appointment_patient_no_show_grace_minutes,
            ):
                continue
            await self.mark_patient_no_show(appointment, marked_by=None, now=now, override=True)
            count += 1
        return count
