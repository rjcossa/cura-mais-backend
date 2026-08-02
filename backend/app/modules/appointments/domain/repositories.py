"""Repository ports (protocols) the Appointments application layer
depends on. Same rationale as every other module's `domain/repositories.py`:
services depend on these Protocols, never on `infrastructure.repositories`
directly, so unit tests can substitute fakes/mocks for the database.
"""

from __future__ import annotations

import datetime
import uuid
from typing import Protocol

from app.modules.appointments.domain.models import (
    Appointment,
    AppointmentCancellation,
    AppointmentExternalCalendarLink,
    AppointmentParticipant,
    AppointmentReminder,
    AppointmentRescheduleHistory,
    AppointmentSlot,
    AppointmentSlotHold,
    AppointmentStatusHistory,
    AppointmentWaitlistEntry,
    ProviderAvailabilityException,
    ProviderAvailabilityRule,
)


class AvailabilityRuleRepository(Protocol):
    async def add(self, rule: ProviderAvailabilityRule) -> None: ...
    async def get_by_id(self, rule_id: uuid.UUID) -> ProviderAvailabilityRule | None: ...
    async def get_by_id_for_update(self, rule_id: uuid.UUID) -> ProviderAvailabilityRule | None: ...
    async def list_for_provider(
        self,
        provider_id: uuid.UUID,
        *,
        status: str | None = None,
        service_id: uuid.UUID | None = None,
        delivery_mode: str | None = None,
        location_id: uuid.UUID | None = None,
        effective_on: datetime.date | None = None,
    ) -> list[ProviderAvailabilityRule]: ...
    async def list_active_needing_generation(self, before: datetime.date) -> list[ProviderAvailabilityRule]: ...
    async def flush(self) -> None: ...


class AvailabilityExceptionRepository(Protocol):
    async def add(self, exception: ProviderAvailabilityException) -> None: ...
    async def get_by_id(self, exception_id: uuid.UUID) -> ProviderAvailabilityException | None: ...
    async def list_for_provider(
        self, provider_id: uuid.UUID, *, active_only: bool = True
    ) -> list[ProviderAvailabilityException]: ...
    async def list_active_overlapping(
        self, provider_id: uuid.UUID, start_at: datetime.datetime, end_at: datetime.datetime
    ) -> list[ProviderAvailabilityException]: ...


class SlotRepository(Protocol):
    async def add(self, slot: AppointmentSlot) -> None: ...
    async def get_by_id(self, slot_id: uuid.UUID) -> AppointmentSlot | None: ...
    async def get_by_id_for_update(self, slot_id: uuid.UUID) -> AppointmentSlot | None: ...
    async def find_by_identity(
        self,
        *,
        provider_id: uuid.UUID,
        service_id: uuid.UUID,
        delivery_mode: str,
        location_id: uuid.UUID | None,
        start_at: datetime.datetime,
        end_at: datetime.datetime,
    ) -> AppointmentSlot | None: ...
    async def search(
        self,
        *,
        provider_id: uuid.UUID,
        service_id: uuid.UUID | None,
        date_from: datetime.datetime,
        date_to: datetime.datetime,
        delivery_mode: str | None = None,
        location_id: uuid.UUID | None = None,
    ) -> list[AppointmentSlot]: ...
    async def list_unbooked_future_for_rule(
        self, rule_id: uuid.UUID, *, after: datetime.datetime
    ) -> list[AppointmentSlot]: ...
    async def list_unbooked_future_for_exception(
        self, exception_id: uuid.UUID, *, after: datetime.datetime
    ) -> list[AppointmentSlot]: ...
    async def list_expired_candidates(self, *, now: datetime.datetime) -> list[AppointmentSlot]: ...
    async def flush(self) -> None: ...


class HoldRepository(Protocol):
    async def add(self, hold: AppointmentSlotHold) -> None: ...
    async def get_by_id(self, hold_id: uuid.UUID) -> AppointmentSlotHold | None: ...
    async def get_by_id_for_update(self, hold_id: uuid.UUID) -> AppointmentSlotHold | None: ...
    async def get_by_token_hash(self, token_hash: str) -> AppointmentSlotHold | None: ...
    async def find_by_idempotency_key(
        self, booking_user_id: uuid.UUID, idempotency_key: str
    ) -> AppointmentSlotHold | None: ...
    async def count_active_for_user(self, booking_user_id: uuid.UUID, *, now: datetime.datetime) -> int: ...
    async def list_expired(self, *, now: datetime.datetime) -> list[AppointmentSlotHold]: ...


class AppointmentRepository(Protocol):
    async def add(self, appointment: Appointment) -> None: ...
    async def get_by_id(self, appointment_id: uuid.UUID) -> Appointment | None: ...
    async def get_by_id_for_update(self, appointment_id: uuid.UUID) -> Appointment | None: ...
    async def get_by_number(self, appointment_number: str) -> Appointment | None: ...
    async def count_for_year(self, year: int) -> int: ...
    async def find_patient_conflict(
        self,
        patient_id: uuid.UUID,
        start_at: datetime.datetime,
        end_at: datetime.datetime,
        *,
        exclude_id: uuid.UUID | None = None,
    ) -> Appointment | None: ...
    async def list_for_patient(
        self,
        patient_id: uuid.UUID,
        *,
        status: list[str] | None = None,
        date_from: datetime.datetime | None = None,
        date_to: datetime.datetime | None = None,
        page: int = 0,
        size: int = 20,
        sort_ascending: bool = True,
    ) -> tuple[list[Appointment], int]: ...
    async def list_for_provider(
        self,
        provider_id: uuid.UUID,
        *,
        date_from: datetime.datetime,
        date_to: datetime.datetime,
        status: list[str] | None = None,
        service_id: uuid.UUID | None = None,
        location_id: uuid.UUID | None = None,
    ) -> list[Appointment]: ...
    async def search(
        self,
        *,
        appointment_number: str | None = None,
        provider_id: uuid.UUID | None = None,
        patient_id: uuid.UUID | None = None,
        service_id: uuid.UUID | None = None,
        status: str | None = None,
        payment_status: str | None = None,
        date_from: datetime.datetime | None = None,
        date_to: datetime.datetime | None = None,
        delivery_mode: str | None = None,
        institution_id: uuid.UUID | None = None,
        page: int = 0,
        size: int = 20,
    ) -> tuple[list[Appointment], int]: ...
    async def list_payment_deadline_expired(self, *, now: datetime.datetime) -> list[Appointment]: ...
    async def list_check_in_due(self, *, now: datetime.datetime) -> list[Appointment]: ...
    async def list_no_show_candidates(self, *, now: datetime.datetime) -> list[Appointment]: ...
    async def flush(self) -> None: ...


class ParticipantRepository(Protocol):
    async def add(self, participant: AppointmentParticipant) -> None: ...
    async def get_by_id(self, participant_id: uuid.UUID) -> AppointmentParticipant | None: ...
    async def list_for_appointment(self, appointment_id: uuid.UUID) -> list[AppointmentParticipant]: ...
    async def flush(self) -> None: ...


class StatusHistoryRepository(Protocol):
    async def add(self, entry: AppointmentStatusHistory) -> None: ...
    async def list_for_appointment(self, appointment_id: uuid.UUID) -> list[AppointmentStatusHistory]: ...


class RescheduleHistoryRepository(Protocol):
    async def add(self, entry: AppointmentRescheduleHistory) -> None: ...
    async def list_for_appointment(self, appointment_id: uuid.UUID) -> list[AppointmentRescheduleHistory]: ...


class CancellationRepository(Protocol):
    async def add(self, entry: AppointmentCancellation) -> None: ...
    async def get_for_appointment(self, appointment_id: uuid.UUID) -> AppointmentCancellation | None: ...


class ReminderRepository(Protocol):
    async def add(self, reminder: AppointmentReminder) -> None: ...
    async def list_for_appointment(self, appointment_id: uuid.UUID) -> list[AppointmentReminder]: ...
    async def list_due(self, *, now: datetime.datetime) -> list[AppointmentReminder]: ...
    async def cancel_pending_for_appointment(self, appointment_id: uuid.UUID) -> None: ...


class WaitlistRepository(Protocol):
    async def add(self, entry: AppointmentWaitlistEntry) -> None: ...
    async def get_by_id(self, entry_id: uuid.UUID) -> AppointmentWaitlistEntry | None: ...
    async def list_for_patient(self, patient_id: uuid.UUID) -> list[AppointmentWaitlistEntry]: ...
    async def list_matching(
        self, *, provider_id: uuid.UUID, service_id: uuid.UUID, slot_start_at: datetime.datetime
    ) -> list[AppointmentWaitlistEntry]: ...


class ExternalCalendarRepository(Protocol):
    async def add(self, link: AppointmentExternalCalendarLink) -> None: ...
    async def get_for_appointment(
        self, appointment_id: uuid.UUID, calendar_provider: str
    ) -> AppointmentExternalCalendarLink | None: ...
    async def list_for_appointment(self, appointment_id: uuid.UUID) -> list[AppointmentExternalCalendarLink]: ...
    async def list_pending_retry(self, *, now: datetime.datetime) -> list[AppointmentExternalCalendarLink]: ...


class ProcessedEventRepository(Protocol):
    async def has_processed(self, event_id: uuid.UUID) -> bool: ...
    async def mark_processed(self, event_id: uuid.UUID, event_type: str) -> None: ...


class OutboxRepository(Protocol):
    async def enqueue(
        self,
        event_type: str,
        payload: dict,
        *,
        aggregate_id: uuid.UUID | None = None,
        aggregate_type: str = "Appointment",
    ) -> None: ...
