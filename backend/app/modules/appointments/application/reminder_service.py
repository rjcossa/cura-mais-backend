"""Appointment reminders (spec sections 4.7, 24, 37.13).

Every enqueued event here carries `aggregate_id=<appointment_id>` and a
`notificationCommand`/`channel` pair but never a resolved destination
address — `outbox_dispatcher.py`'s `_deliver` resolves *who* to notify
(via the appointment's `booked_by_user_id`) and *their* email at delivery
time, the one place that logic lives for every notification this module
sends, not duplicated per service.
"""

from __future__ import annotations

import datetime
import uuid

from app.modules.appointments.domain.enums import DEFAULT_REMINDER_OFFSETS_MINUTES
from app.modules.appointments.domain.events import AppointmentEvent, AppointmentNotification
from app.modules.appointments.domain.models import Appointment, AppointmentReminder
from app.modules.appointments.domain.repositories import OutboxRepository, ReminderRepository

_OFFSET_LABELS = {1440: "24_HOURS_BEFORE", 120: "2_HOURS_BEFORE", 15: "15_MINUTES_BEFORE"}


class ReminderService:
    def __init__(self, reminder_repo: ReminderRepository, outbox_repo: OutboxRepository) -> None:
        self._reminders = reminder_repo
        self._outbox = outbox_repo

    async def schedule_for_appointment(
        self, appointment: Appointment, *, now: datetime.datetime
    ) -> list[AppointmentReminder]:
        created: list[AppointmentReminder] = []
        for offset_minutes in DEFAULT_REMINDER_OFFSETS_MINUTES:
            scheduled_for = appointment.start_at - datetime.timedelta(minutes=offset_minutes)
            if scheduled_for <= now:
                continue  # spec 37.13 — reminders in the past are skipped, not backfilled.
            reminder = AppointmentReminder(
                appointment_id=appointment.id,
                reminder_type=_OFFSET_LABELS.get(offset_minutes, f"{offset_minutes}_MINUTES_BEFORE"),
                channel="EMAIL",
                scheduled_for=scheduled_for,
                status="SCHEDULED",
            )
            await self._reminders.add(reminder)
            created.append(reminder)
        return created

    async def schedule_follow_up(
        self, appointment: Appointment, *, now: datetime.datetime, delay_hours: int = 24
    ) -> AppointmentReminder:
        reminder = AppointmentReminder(
            appointment_id=appointment.id,
            reminder_type="FOLLOW_UP_AFTER_COMPLETION",
            channel="EMAIL",
            scheduled_for=now + datetime.timedelta(hours=delay_hours),
            status="SCHEDULED",
        )
        await self._reminders.add(reminder)
        return reminder

    async def cancel_for_appointment(self, appointment_id: uuid.UUID) -> None:
        await self._reminders.cancel_pending_for_appointment(appointment_id)

    async def recreate_for_appointment(
        self, appointment: Appointment, *, now: datetime.datetime
    ) -> list[AppointmentReminder]:
        await self.cancel_for_appointment(appointment.id)
        return await self.schedule_for_appointment(appointment, now=now)

    async def process_due_reminders(self, *, now: datetime.datetime) -> int:
        due = await self._reminders.list_due(now=now)
        count = 0
        for reminder in due:
            reminder.status = "PROCESSING"
            try:
                await self._outbox.enqueue(
                    AppointmentEvent.REMINDER_DUE,
                    {
                        "reminderId": str(reminder.id),
                        "appointmentId": str(reminder.appointment_id),
                        "notificationCommand": AppointmentNotification.REMINDER,
                        "channel": reminder.channel,
                    },
                    aggregate_id=reminder.appointment_id,
                )
                reminder.status = "SENT"
                reminder.sent_at = now
                count += 1
            except Exception:  # noqa: BLE001 - isolate failures per-reminder, same as the outbox dispatcher itself
                reminder.attempt_count += 1
                reminder.status = "FAILED"
                reminder.next_attempt_at = now + datetime.timedelta(minutes=15 * reminder.attempt_count)
        return count
