"""Consultation event handling (spec sections 20.4-20.5, 23).

Session provisioning/cancellation (the *outbound* calls to the mocked
`ConsultationPort`) happen in `outbox_dispatcher.py`, triggered by
`AppointmentConfirmed`/cancellation events — the same "this module's own
outbox dispatcher calls the mocked callee" pattern
`payment_event_service.py`'s sibling half (payment *requests*) follows.
This file only handles the *inbound* half: reacting to
`ConsultationStarted`/`ConsultationCompleted`, which — since no real
Consultation module exists to ever publish them — are invoked directly
(by tests, or by the back-office "simulate consultation event" endpoint),
the same stand-in pattern `payment_event_service.py` uses for
`PaymentCompleted`.
"""

from __future__ import annotations

import datetime
import uuid

from app.modules.appointments.application.reminder_service import ReminderService
from app.modules.appointments.domain.enums import AppointmentStatus, is_transition_allowed
from app.modules.appointments.domain.events import AppointmentEvent
from app.modules.appointments.domain.exceptions import AppointmentError
from app.modules.appointments.domain.models import Appointment, AppointmentStatusHistory
from app.modules.appointments.domain.repositories import (
    AppointmentRepository,
    OutboxRepository,
    ProcessedEventRepository,
    StatusHistoryRepository,
)


class ConsultationEventService:
    def __init__(
        self,
        appointment_repo: AppointmentRepository,
        status_history_repo: StatusHistoryRepository,
        processed_event_repo: ProcessedEventRepository,
        reminders: ReminderService,
        outbox_repo: OutboxRepository,
    ) -> None:
        self._appointments = appointment_repo
        self._status_history = status_history_repo
        self._processed_events = processed_event_repo
        self._reminders = reminders
        self._outbox = outbox_repo

    async def handle_consultation_started(
        self, *, appointment_id: uuid.UUID, event_id: uuid.UUID, now: datetime.datetime
    ) -> Appointment:
        if await self._processed_events.has_processed(event_id):
            return await self._require(appointment_id)

        appointment = await self._appointments.get_by_id_for_update(appointment_id)
        if appointment is None:
            raise AppointmentError.for_code("APPOINTMENT_NOT_FOUND")

        if not is_transition_allowed(appointment.status, AppointmentStatus.IN_PROGRESS.value):
            await self._processed_events.mark_processed(event_id, "ConsultationStarted")
            raise AppointmentError.for_code(
                "APPOINTMENT_STATE_INVALID", "This appointment cannot start from its current state."
            )

        previous = appointment.status
        appointment.status = AppointmentStatus.IN_PROGRESS.value
        appointment.started_at = now
        await self._status_history.add(
            AppointmentStatusHistory(
                appointment_id=appointment.id,
                previous_status=previous,
                new_status=appointment.status,
                actor_type="SYSTEM",
                source_type="CONSULTATION_STARTED",
            )
        )
        await self._outbox.enqueue(
            AppointmentEvent.STARTED, {"appointmentId": str(appointment.id)}, aggregate_id=appointment.id
        )
        await self._processed_events.mark_processed(event_id, "ConsultationStarted")
        return appointment

    async def handle_consultation_completed(
        self, *, appointment_id: uuid.UUID, event_id: uuid.UUID, now: datetime.datetime
    ) -> Appointment:
        if await self._processed_events.has_processed(event_id):
            return await self._require(appointment_id)

        appointment = await self._appointments.get_by_id_for_update(appointment_id)
        if appointment is None:
            raise AppointmentError.for_code("APPOINTMENT_NOT_FOUND")

        if not is_transition_allowed(appointment.status, AppointmentStatus.COMPLETED.value):
            await self._processed_events.mark_processed(event_id, "ConsultationCompleted")
            raise AppointmentError.for_code(
                "APPOINTMENT_STATE_INVALID", "This appointment cannot be completed from its current state."
            )

        previous = appointment.status
        appointment.status = AppointmentStatus.COMPLETED.value
        appointment.completed_at = now
        await self._status_history.add(
            AppointmentStatusHistory(
                appointment_id=appointment.id,
                previous_status=previous,
                new_status=appointment.status,
                actor_type="SYSTEM",
                source_type="CONSULTATION_COMPLETED",
            )
        )
        await self._reminders.schedule_follow_up(appointment, now=now)
        await self._outbox.enqueue(
            AppointmentEvent.COMPLETED, {"appointmentId": str(appointment.id)}, aggregate_id=appointment.id
        )
        await self._processed_events.mark_processed(event_id, "ConsultationCompleted")
        return appointment

    async def _require(self, appointment_id: uuid.UUID) -> Appointment:
        appointment = await self._appointments.get_by_id(appointment_id)
        if appointment is None:
            raise AppointmentError.for_code("APPOINTMENT_NOT_FOUND")
        return appointment
