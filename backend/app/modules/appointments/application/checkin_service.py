"""Check-in (spec sections 20.1-20.3). Starting/completing the
consultation itself (20.4-20.5) lives in `consultation_event_service.py`
since those transitions are event-driven, not user-driven.
"""

from __future__ import annotations

import datetime
import uuid

from app.modules.appointments.domain.enums import AppointmentStatus
from app.modules.appointments.domain.events import AppointmentEvent, AppointmentNotification
from app.modules.appointments.domain.exceptions import AppointmentError
from app.modules.appointments.domain.models import Appointment, AppointmentStatusHistory
from app.modules.appointments.domain.repositories import (
    AppointmentRepository,
    OutboxRepository,
    ParticipantRepository,
    StatusHistoryRepository,
)


class CheckInService:
    def __init__(
        self,
        appointment_repo: AppointmentRepository,
        participant_repo: ParticipantRepository,
        status_history_repo: StatusHistoryRepository,
        outbox_repo: OutboxRepository,
    ) -> None:
        self._appointments = appointment_repo
        self._participants = participant_repo
        self._status_history = status_history_repo
        self._outbox = outbox_repo

    async def open_due_check_ins(self, *, now: datetime.datetime) -> int:
        """Spec 20.1 scheduled process."""
        due = await self._appointments.list_check_in_due(now=now)
        count = 0
        for appointment in due:
            previous = appointment.status
            appointment.status = AppointmentStatus.CHECK_IN_OPEN.value
            await self._status_history.add(
                AppointmentStatusHistory(
                    appointment_id=appointment.id,
                    previous_status=previous,
                    new_status=appointment.status,
                    actor_type="SYSTEM",
                    source_type="SCHEDULED_TASK",
                )
            )
            await self._outbox.enqueue(
                AppointmentEvent.CHECK_IN_OPENED,
                {
                    "appointmentId": str(appointment.id),
                    "notificationCommand": AppointmentNotification.CHECK_IN_OPENED,
                    "channel": "EMAIL",
                },
                aggregate_id=appointment.id,
            )
            count += 1
        return count

    async def check_in_patient(
        self, appointment: Appointment, *, patient_id: uuid.UUID, now: datetime.datetime
    ) -> Appointment:
        # Checked first, before the status gate below: once checked in, the
        # appointment's status has already moved to CHECKED_IN (see
        # `_maybe_mark_checked_in`), which the status gate would otherwise
        # reject as "not open" — a confusing error for a repeat check-in
        # attempt when "you already checked in" is the true, more specific
        # reason.
        if appointment.patient_checked_in_at is not None:
            raise AppointmentError.for_code("APPOINTMENT_ALREADY_CHECKED_IN")

        if appointment.status not in {AppointmentStatus.CHECK_IN_OPEN.value, AppointmentStatus.CONFIRMED.value}:
            raise AppointmentError.for_code("APPOINTMENT_CHECK_IN_NOT_OPEN")
        if appointment.status == AppointmentStatus.CONFIRMED.value:
            # Check-in opened in principle (per `check_in_opens_at`) but the
            # scheduled task hasn't ticked yet — treat "now is past the
            # window" the same as CHECK_IN_OPEN rather than making the
            # patient wait for the next poll.
            if appointment.check_in_opens_at is None or now < appointment.check_in_opens_at:
                raise AppointmentError.for_code("APPOINTMENT_CHECK_IN_NOT_OPEN")

        appointment.patient_checked_in_at = now
        participants = await self._participants.list_for_appointment(appointment.id)
        for participant in participants:
            if participant.patient_id == patient_id and participant.attendance_status == "EXPECTED":
                participant.attendance_status = "CHECKED_IN"
                participant.checked_in_at = now
        await self._participants.flush()

        await self._maybe_mark_checked_in(appointment, now=now)
        return appointment

    async def check_in_provider(
        self, appointment: Appointment, *, provider_user_id: uuid.UUID, now: datetime.datetime
    ) -> Appointment:
        if appointment.provider_checked_in_at is not None:
            raise AppointmentError.for_code("APPOINTMENT_ALREADY_CHECKED_IN")
        appointment.provider_checked_in_at = now
        await self._maybe_mark_checked_in(appointment, now=now)
        return appointment

    async def _maybe_mark_checked_in(self, appointment: Appointment, *, now: datetime.datetime) -> None:
        # Spec 20.2/20.3 only require *a* check-in timestamp to be
        # recorded; the appointment as a whole becomes CHECKED_IN once the
        # patient has (the provider checking in alone doesn't block the
        # patient's own visit from proceeding to the waiting stage).
        if appointment.patient_checked_in_at is None:
            return
        if appointment.status == AppointmentStatus.CHECKED_IN.value:
            return
        previous = appointment.status
        appointment.status = AppointmentStatus.CHECKED_IN.value
        await self._status_history.add(
            AppointmentStatusHistory(
                appointment_id=appointment.id,
                previous_status=previous,
                new_status=appointment.status,
                source_type="CHECK_IN",
            )
        )
        await self._outbox.enqueue(
            AppointmentEvent.PATIENT_CHECKED_IN, {"appointmentId": str(appointment.id)}, aggregate_id=appointment.id
        )
