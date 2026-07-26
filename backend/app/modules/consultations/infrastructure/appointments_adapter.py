"""Appointments module integration (spec section 23.2). Real adapter,
constructed fresh per call site bound to the caller's session — same idiom
as `app.modules.appointments.infrastructure.providers_adapter`.

Two directions, both against Appointments' real application-layer
services (no `app/shared` port needed — Appointments is a real module, the
same "call the real sibling module's service directly" pattern Appointments
itself already uses for Providers):

- **Reads**: `AppointmentQueryService`, to validate/snapshot the
  appointment at consultation-creation time.
- **Writes**: `ConsultationEventService.handle_consultation_started/
  handle_consultation_completed` — the exact stand-in Appointments already
  built and documented as "invoked directly... by tests, or by the back-
  office simulate-consultation-event endpoint... since no real Consultation
  module exists to ever publish them" (see that class's own docstring).
  This module IS that real Consultation module now, so it calls those
  methods for real instead.

Both `AppointmentError` (Appointments' own exception type) occurrences are
caught and translated: a failure to push a state change into Appointments
must never fail the Consultation-side transaction that triggered it (spec
6.4's "reject to an operational exception queue" posture) — logged, not
raised, so operational review can catch it via the usual outbox retry/
audit trail rather than corrupting the encounter the caller already
committed.
"""

from __future__ import annotations

import datetime
import logging
import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.appointments.application.appointment_query_service import AppointmentQueryService
from app.modules.appointments.application.consultation_event_service import ConsultationEventService
from app.modules.appointments.application.reminder_service import ReminderService
from app.modules.appointments.domain.exceptions import AppointmentError
from app.modules.appointments.domain.models import Appointment, AppointmentParticipant
from app.modules.appointments.infrastructure.repositories import (
    SqlAlchemyAppointmentRepository,
    SqlAlchemyOutboxRepository,
    SqlAlchemyParticipantRepository,
    SqlAlchemyProcessedEventRepository,
    SqlAlchemyReminderRepository,
    SqlAlchemyStatusHistoryRepository,
)

logger = logging.getLogger(__name__)


class AppointmentsAdapter:
    def __init__(self, session: AsyncSession) -> None:
        appointment_repo = SqlAlchemyAppointmentRepository(session)
        participant_repo = SqlAlchemyParticipantRepository(session)
        status_history_repo = SqlAlchemyStatusHistoryRepository(session)
        processed_event_repo = SqlAlchemyProcessedEventRepository(session)
        outbox_repo = SqlAlchemyOutboxRepository(session)
        reminder_repo = SqlAlchemyReminderRepository(session)

        self._query = AppointmentQueryService(appointment_repo, participant_repo)
        reminders = ReminderService(reminder_repo, outbox_repo)
        self._events = ConsultationEventService(
            appointment_repo, status_history_repo, processed_event_repo, reminders, outbox_repo
        )

    async def get_appointment(self, appointment_id: uuid.UUID) -> Appointment | None:
        try:
            return await self._query.get_appointment(appointment_id)
        except AppointmentError:
            return None

    async def is_appointment_confirmed(self, appointment_id: uuid.UUID) -> bool:
        try:
            return await self._query.is_appointment_confirmed(appointment_id)
        except AppointmentError:
            return False

    async def is_appointment_in_progress(self, appointment_id: uuid.UUID) -> bool:
        try:
            return await self._query.is_appointment_in_progress(appointment_id)
        except AppointmentError:
            return False

    async def get_patient_participant(self, appointment_id: uuid.UUID) -> AppointmentParticipant | None:
        """The care-subject participant (`PATIENT` or `DEPENDANT`) — patient
        identity lives on `appointment_participants`, not on `Appointment`
        itself (spec: an appointment has no direct `patient_id` column).
        """
        try:
            participants = await self._query.get_participants(appointment_id)
        except AppointmentError:
            return None
        for participant in participants:
            if participant.participant_type in {"PATIENT", "DEPENDANT"}:
                return participant
        return None

    async def notify_consultation_started(
        self, appointment_id: uuid.UUID, *, event_id: uuid.UUID, now: datetime.datetime
    ) -> None:
        try:
            await self._events.handle_consultation_started(appointment_id=appointment_id, event_id=event_id, now=now)
        except AppointmentError as exc:
            logger.warning("Could not push ConsultationStarted to appointment %s: %s", appointment_id, exc.code)

    async def notify_consultation_completed(
        self, appointment_id: uuid.UUID, *, event_id: uuid.UUID, now: datetime.datetime
    ) -> None:
        try:
            await self._events.handle_consultation_completed(appointment_id=appointment_id, event_id=event_id, now=now)
        except AppointmentError as exc:
            logger.warning("Could not push ConsultationCompleted to appointment %s: %s", appointment_id, exc.code)
