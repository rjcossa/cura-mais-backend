"""Appointment retrieval (spec sections 16, 29.1)."""

from __future__ import annotations

import datetime
import uuid

from app.modules.appointments.domain.enums import ACTIVE_APPOINTMENT_STATUSES
from app.modules.appointments.domain.exceptions import AppointmentError
from app.modules.appointments.domain.models import Appointment, AppointmentParticipant
from app.modules.appointments.domain.repositories import AppointmentRepository, ParticipantRepository


class AppointmentQueryService:
    def __init__(self, appointment_repo: AppointmentRepository, participant_repo: ParticipantRepository) -> None:
        self._appointments = appointment_repo
        self._participants = participant_repo

    async def get_appointment(self, appointment_id: uuid.UUID) -> Appointment:
        appointment = await self._appointments.get_by_id(appointment_id)
        if appointment is None:
            raise AppointmentError.for_code("APPOINTMENT_NOT_FOUND")
        return appointment

    async def get_participants(self, appointment_id: uuid.UUID) -> list[AppointmentParticipant]:
        return await self._participants.list_for_appointment(appointment_id)

    async def is_patient_of(self, appointment_id: uuid.UUID, patient_id: uuid.UUID) -> bool:
        participants = await self.get_participants(appointment_id)
        return any(p.patient_id == patient_id for p in participants)

    async def get_appointments_for_patient(
        self,
        patient_id: uuid.UUID,
        *,
        status: list[str] | None = None,
        date_from: datetime.datetime | None = None,
        date_to: datetime.datetime | None = None,
        page: int = 0,
        size: int = 20,
        sort_ascending: bool = True,
    ) -> tuple[list[Appointment], int]:
        return await self._appointments.list_for_patient(
            patient_id,
            status=status,
            date_from=date_from,
            date_to=date_to,
            page=page,
            size=size,
            sort_ascending=sort_ascending,
        )

    async def get_provider_calendar(
        self,
        provider_id: uuid.UUID,
        *,
        date_from: datetime.datetime,
        date_to: datetime.datetime,
        status: list[str] | None = None,
        service_id: uuid.UUID | None = None,
        location_id: uuid.UUID | None = None,
    ) -> list[Appointment]:
        return await self._appointments.list_for_provider(
            provider_id,
            date_from=date_from,
            date_to=date_to,
            status=status,
            service_id=service_id,
            location_id=location_id,
        )

    async def has_patient_conflict(
        self, patient_id: uuid.UUID, start_at: datetime.datetime, end_at: datetime.datetime
    ) -> bool:
        return await self._appointments.find_patient_conflict(patient_id, start_at, end_at) is not None

    async def has_provider_conflict(
        self, provider_id: uuid.UUID, start_at: datetime.datetime, end_at: datetime.datetime
    ) -> bool:
        # The DB-level exclusion constraint (`ex_provider_appointment_overlap`)
        # is the real guarantee; this is a cheap pre-check for callers that
        # want a clean error instead of an IntegrityError from the DB.
        existing = await self._appointments.list_for_provider(
            provider_id,
            date_from=start_at - datetime.timedelta(days=1),
            date_to=end_at + datetime.timedelta(days=1),
            status=list(ACTIVE_APPOINTMENT_STATUSES),
        )
        return any(a.start_at < end_at and a.end_at > start_at for a in existing)

    async def is_appointment_confirmed(self, appointment_id: uuid.UUID) -> bool:
        appointment = await self.get_appointment(appointment_id)
        return appointment.status == "CONFIRMED"

    async def is_appointment_in_progress(self, appointment_id: uuid.UUID) -> bool:
        appointment = await self.get_appointment(appointment_id)
        return appointment.status == "IN_PROGRESS"
