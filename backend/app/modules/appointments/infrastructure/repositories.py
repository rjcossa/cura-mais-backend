"""SQLAlchemy implementations of the repository ports declared in
`domain/repositories.py`. Same conventions as
`app.modules.providers.infrastructure.repositories`.
"""

from __future__ import annotations

import datetime
import uuid

from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.appointments.domain.enums import ACTIVE_APPOINTMENT_STATUSES
from app.modules.appointments.domain.models import (
    Appointment,
    AppointmentCancellation,
    AppointmentExternalCalendarLink,
    AppointmentParticipant,
    AppointmentProcessedEvent,
    AppointmentReminder,
    AppointmentRescheduleHistory,
    AppointmentSlot,
    AppointmentSlotHold,
    AppointmentStatusHistory,
    AppointmentWaitlistEntry,
    EventOutbox,
    ProviderAvailabilityException,
    ProviderAvailabilityRule,
)


def _overlaps(start_col, end_col, start_at: datetime.datetime, end_at: datetime.datetime):
    return and_(start_col < end_at, end_col > start_at)


class SqlAlchemyAvailabilityRuleRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, rule: ProviderAvailabilityRule) -> None:
        self._session.add(rule)
        await self._session.flush()

    async def get_by_id(self, rule_id: uuid.UUID) -> ProviderAvailabilityRule | None:
        stmt = select(ProviderAvailabilityRule).where(
            ProviderAvailabilityRule.id == rule_id, ProviderAvailabilityRule.deleted_at.is_(None)
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_by_id_for_update(self, rule_id: uuid.UUID) -> ProviderAvailabilityRule | None:
        stmt = (
            select(ProviderAvailabilityRule)
            .where(ProviderAvailabilityRule.id == rule_id, ProviderAvailabilityRule.deleted_at.is_(None))
            .with_for_update()
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def list_for_provider(
        self,
        provider_id: uuid.UUID,
        *,
        status: str | None = None,
        service_id: uuid.UUID | None = None,
        delivery_mode: str | None = None,
        location_id: uuid.UUID | None = None,
        effective_on: datetime.date | None = None,
    ) -> list[ProviderAvailabilityRule]:
        conditions = [
            ProviderAvailabilityRule.provider_id == provider_id,
            ProviderAvailabilityRule.deleted_at.is_(None),
        ]
        if status:
            conditions.append(ProviderAvailabilityRule.status == status)
        if service_id:
            conditions.append(ProviderAvailabilityRule.service_id == service_id)
        if delivery_mode:
            conditions.append(ProviderAvailabilityRule.delivery_mode == delivery_mode)
        if location_id:
            conditions.append(ProviderAvailabilityRule.location_id == location_id)
        if effective_on:
            conditions.append(ProviderAvailabilityRule.effective_from <= effective_on)
            conditions.append(
                or_(
                    ProviderAvailabilityRule.effective_until.is_(None),
                    ProviderAvailabilityRule.effective_until >= effective_on,
                )
            )
        stmt = select(ProviderAvailabilityRule).where(*conditions).order_by(ProviderAvailabilityRule.created_at)
        return list((await self._session.execute(stmt)).scalars().all())

    async def list_active_needing_generation(self, before: datetime.date) -> list[ProviderAvailabilityRule]:
        conditions = [
            ProviderAvailabilityRule.status == "ACTIVE",
            ProviderAvailabilityRule.deleted_at.is_(None),
            or_(ProviderAvailabilityRule.effective_until.is_(None), ProviderAvailabilityRule.effective_until >= before),
            or_(
                ProviderAvailabilityRule.slots_generated_until.is_(None),
                ProviderAvailabilityRule.slots_generated_until < before,
            ),
        ]
        stmt = select(ProviderAvailabilityRule).where(*conditions)
        return list((await self._session.execute(stmt)).scalars().all())

    async def flush(self) -> None:
        await self._session.flush()


class SqlAlchemyAvailabilityExceptionRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, exception: ProviderAvailabilityException) -> None:
        self._session.add(exception)
        await self._session.flush()

    async def get_by_id(self, exception_id: uuid.UUID) -> ProviderAvailabilityException | None:
        stmt = select(ProviderAvailabilityException).where(ProviderAvailabilityException.id == exception_id)
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def list_for_provider(
        self, provider_id: uuid.UUID, *, active_only: bool = True
    ) -> list[ProviderAvailabilityException]:
        conditions = [ProviderAvailabilityException.provider_id == provider_id]
        if active_only:
            conditions.append(ProviderAvailabilityException.active.is_(True))
        stmt = select(ProviderAvailabilityException).where(*conditions).order_by(ProviderAvailabilityException.start_at)
        return list((await self._session.execute(stmt)).scalars().all())

    async def list_active_overlapping(
        self, provider_id: uuid.UUID, start_at: datetime.datetime, end_at: datetime.datetime
    ) -> list[ProviderAvailabilityException]:
        stmt = select(ProviderAvailabilityException).where(
            ProviderAvailabilityException.provider_id == provider_id,
            ProviderAvailabilityException.active.is_(True),
            _overlaps(ProviderAvailabilityException.start_at, ProviderAvailabilityException.end_at, start_at, end_at),
        )
        return list((await self._session.execute(stmt)).scalars().all())


class SqlAlchemySlotRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, slot: AppointmentSlot) -> None:
        self._session.add(slot)
        await self._session.flush()

    async def get_by_id(self, slot_id: uuid.UUID) -> AppointmentSlot | None:
        stmt = select(AppointmentSlot).where(AppointmentSlot.id == slot_id)
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_by_id_for_update(self, slot_id: uuid.UUID) -> AppointmentSlot | None:
        stmt = select(AppointmentSlot).where(AppointmentSlot.id == slot_id).with_for_update()
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def find_by_identity(
        self,
        *,
        provider_id: uuid.UUID,
        service_id: uuid.UUID,
        delivery_mode: str,
        location_id: uuid.UUID | None,
        start_at: datetime.datetime,
        end_at: datetime.datetime,
    ) -> AppointmentSlot | None:
        conditions = [
            AppointmentSlot.provider_id == provider_id,
            AppointmentSlot.service_id == service_id,
            AppointmentSlot.delivery_mode == delivery_mode,
            AppointmentSlot.start_at == start_at,
            AppointmentSlot.end_at == end_at,
        ]
        if location_id is None:
            conditions.append(AppointmentSlot.location_id.is_(None))
        else:
            conditions.append(AppointmentSlot.location_id == location_id)
        stmt = select(AppointmentSlot).where(*conditions)
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def search(
        self,
        *,
        provider_id: uuid.UUID,
        service_id: uuid.UUID | None,
        date_from: datetime.datetime,
        date_to: datetime.datetime,
        delivery_mode: str | None = None,
        location_id: uuid.UUID | None = None,
    ) -> list[AppointmentSlot]:
        conditions = [
            AppointmentSlot.provider_id == provider_id,
            AppointmentSlot.start_at >= date_from,
            AppointmentSlot.start_at < date_to,
        ]
        if service_id:
            conditions.append(AppointmentSlot.service_id == service_id)
        if delivery_mode:
            conditions.append(AppointmentSlot.delivery_mode == delivery_mode)
        if location_id:
            conditions.append(AppointmentSlot.location_id == location_id)
        stmt = select(AppointmentSlot).where(*conditions).order_by(AppointmentSlot.start_at)
        return list((await self._session.execute(stmt)).scalars().all())

    async def list_unbooked_future_for_rule(
        self, rule_id: uuid.UUID, *, after: datetime.datetime
    ) -> list[AppointmentSlot]:
        stmt = select(AppointmentSlot).where(
            AppointmentSlot.availability_rule_id == rule_id,
            AppointmentSlot.start_at > after,
            AppointmentSlot.booked_capacity == 0,
            AppointmentSlot.held_capacity == 0,
            AppointmentSlot.status.notin_(["CANCELLED", "EXPIRED"]),
        )
        return list((await self._session.execute(stmt)).scalars().all())

    async def list_unbooked_future_for_exception(
        self, exception_id: uuid.UUID, *, after: datetime.datetime
    ) -> list[AppointmentSlot]:
        stmt = select(AppointmentSlot).where(
            AppointmentSlot.availability_exception_id == exception_id,
            AppointmentSlot.start_at > after,
            AppointmentSlot.booked_capacity == 0,
            AppointmentSlot.held_capacity == 0,
            AppointmentSlot.status.notin_(["CANCELLED", "EXPIRED"]),
        )
        return list((await self._session.execute(stmt)).scalars().all())

    async def list_expired_candidates(self, *, now: datetime.datetime) -> list[AppointmentSlot]:
        stmt = select(AppointmentSlot).where(
            AppointmentSlot.status.in_(["GENERATED", "AVAILABLE", "HELD"]),
            AppointmentSlot.booked_capacity == 0,
            or_(
                AppointmentSlot.booking_closes_at.isnot(None) & (AppointmentSlot.booking_closes_at < now),
                AppointmentSlot.booking_closes_at.is_(None) & (AppointmentSlot.start_at < now),
            ),
        )
        return list((await self._session.execute(stmt)).scalars().all())

    async def flush(self) -> None:
        await self._session.flush()


class SqlAlchemyHoldRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, hold: AppointmentSlotHold) -> None:
        self._session.add(hold)
        await self._session.flush()

    async def get_by_id(self, hold_id: uuid.UUID) -> AppointmentSlotHold | None:
        stmt = select(AppointmentSlotHold).where(AppointmentSlotHold.id == hold_id)
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_by_id_for_update(self, hold_id: uuid.UUID) -> AppointmentSlotHold | None:
        stmt = select(AppointmentSlotHold).where(AppointmentSlotHold.id == hold_id).with_for_update()
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_by_token_hash(self, token_hash: str) -> AppointmentSlotHold | None:
        stmt = select(AppointmentSlotHold).where(AppointmentSlotHold.hold_token_hash == token_hash)
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def find_by_idempotency_key(
        self, booking_user_id: uuid.UUID, idempotency_key: str
    ) -> AppointmentSlotHold | None:
        stmt = select(AppointmentSlotHold).where(
            AppointmentSlotHold.booking_user_id == booking_user_id,
            AppointmentSlotHold.idempotency_key == idempotency_key,
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def count_active_for_user(self, booking_user_id: uuid.UUID, *, now: datetime.datetime) -> int:
        stmt = (
            select(func.count())
            .select_from(AppointmentSlotHold)
            .where(
                AppointmentSlotHold.booking_user_id == booking_user_id,
                AppointmentSlotHold.status == "ACTIVE",
                AppointmentSlotHold.expires_at > now,
            )
        )
        return (await self._session.execute(stmt)).scalar_one()

    async def list_expired(self, *, now: datetime.datetime) -> list[AppointmentSlotHold]:
        stmt = select(AppointmentSlotHold).where(
            AppointmentSlotHold.status == "ACTIVE", AppointmentSlotHold.expires_at <= now
        )
        return list((await self._session.execute(stmt)).scalars().all())


class SqlAlchemyAppointmentRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, appointment: Appointment) -> None:
        self._session.add(appointment)
        await self._session.flush()

    async def get_by_id(self, appointment_id: uuid.UUID) -> Appointment | None:
        stmt = select(Appointment).where(Appointment.id == appointment_id)
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_by_id_for_update(self, appointment_id: uuid.UUID) -> Appointment | None:
        stmt = select(Appointment).where(Appointment.id == appointment_id).with_for_update()
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_by_number(self, appointment_number: str) -> Appointment | None:
        stmt = select(Appointment).where(Appointment.appointment_number == appointment_number)
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def count_for_year(self, year: int) -> int:
        stmt = select(func.count()).select_from(Appointment).where(Appointment.appointment_number.like(f"APT-{year}-%"))
        return (await self._session.execute(stmt)).scalar_one()

    async def find_patient_conflict(
        self,
        patient_id: uuid.UUID,
        start_at: datetime.datetime,
        end_at: datetime.datetime,
        *,
        exclude_id: uuid.UUID | None = None,
    ) -> Appointment | None:
        conditions = [
            AppointmentParticipant.patient_id == patient_id,
            AppointmentParticipant.appointment_id == Appointment.id,
            Appointment.status.in_(list(ACTIVE_APPOINTMENT_STATUSES)),
            _overlaps(Appointment.start_at, Appointment.end_at, start_at, end_at),
        ]
        if exclude_id is not None:
            conditions.append(Appointment.id != exclude_id)
        stmt = select(Appointment).where(*conditions).limit(1)
        return (await self._session.execute(stmt)).scalar_one_or_none()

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
    ) -> tuple[list[Appointment], int]:
        conditions = [
            AppointmentParticipant.patient_id == patient_id,
            AppointmentParticipant.appointment_id == Appointment.id,
        ]
        if status:
            conditions.append(Appointment.status.in_(status))
        if date_from:
            conditions.append(Appointment.start_at >= date_from)
        if date_to:
            conditions.append(Appointment.start_at < date_to)

        count_stmt = select(func.count(func.distinct(Appointment.id))).where(*conditions)
        total = (await self._session.execute(count_stmt)).scalar_one()

        order = Appointment.start_at.asc() if sort_ascending else Appointment.start_at.desc()
        stmt = select(Appointment).where(*conditions).order_by(order).offset(page * size).limit(size)
        rows = list((await self._session.execute(stmt)).scalars().all())
        return rows, total

    async def list_for_provider(
        self,
        provider_id: uuid.UUID,
        *,
        date_from: datetime.datetime,
        date_to: datetime.datetime,
        status: list[str] | None = None,
        service_id: uuid.UUID | None = None,
        location_id: uuid.UUID | None = None,
    ) -> list[Appointment]:
        conditions = [
            Appointment.provider_id == provider_id,
            Appointment.start_at >= date_from,
            Appointment.start_at < date_to,
        ]
        if status:
            conditions.append(Appointment.status.in_(status))
        if service_id:
            conditions.append(Appointment.service_id == service_id)
        if location_id:
            conditions.append(Appointment.location_id == location_id)
        stmt = select(Appointment).where(*conditions).order_by(Appointment.start_at)
        return list((await self._session.execute(stmt)).scalars().all())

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
    ) -> tuple[list[Appointment], int]:
        conditions = []
        if appointment_number:
            conditions.append(Appointment.appointment_number == appointment_number)
        if provider_id:
            conditions.append(Appointment.provider_id == provider_id)
        if service_id:
            conditions.append(Appointment.service_id == service_id)
        if status:
            conditions.append(Appointment.status == status)
        if payment_status:
            conditions.append(Appointment.payment_status == payment_status)
        if date_from:
            conditions.append(Appointment.start_at >= date_from)
        if date_to:
            conditions.append(Appointment.start_at < date_to)
        if delivery_mode:
            conditions.append(Appointment.delivery_mode == delivery_mode)
        if institution_id:
            conditions.append(Appointment.institution_id == institution_id)
        if patient_id:
            conditions.append(
                select(AppointmentParticipant.id)
                .where(
                    AppointmentParticipant.appointment_id == Appointment.id,
                    AppointmentParticipant.patient_id == patient_id,
                )
                .exists()
            )

        count_stmt = select(func.count()).select_from(Appointment).where(*conditions)
        total = (await self._session.execute(count_stmt)).scalar_one()

        stmt = (
            select(Appointment).where(*conditions).order_by(Appointment.start_at.asc()).offset(page * size).limit(size)
        )
        rows = list((await self._session.execute(stmt)).scalars().all())
        return rows, total

    async def list_payment_deadline_expired(self, *, now: datetime.datetime) -> list[Appointment]:
        stmt = select(Appointment).where(
            Appointment.status == "PENDING_PAYMENT",
            Appointment.payment_deadline.isnot(None),
            Appointment.payment_deadline < now,
        )
        return list((await self._session.execute(stmt)).scalars().all())

    async def list_check_in_due(self, *, now: datetime.datetime) -> list[Appointment]:
        stmt = select(Appointment).where(
            Appointment.status == "CONFIRMED",
            Appointment.check_in_opens_at.isnot(None),
            Appointment.check_in_opens_at <= now,
        )
        return list((await self._session.execute(stmt)).scalars().all())

    async def list_no_show_candidates(self, *, now: datetime.datetime) -> list[Appointment]:
        stmt = select(Appointment).where(
            Appointment.status.in_(["CONFIRMED", "CHECK_IN_OPEN", "CHECKED_IN"]),
            Appointment.start_at < now,
        )
        return list((await self._session.execute(stmt)).scalars().all())

    async def flush(self) -> None:
        await self._session.flush()


class SqlAlchemyParticipantRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, participant: AppointmentParticipant) -> None:
        self._session.add(participant)
        await self._session.flush()

    async def get_by_id(self, participant_id: uuid.UUID) -> AppointmentParticipant | None:
        stmt = select(AppointmentParticipant).where(AppointmentParticipant.id == participant_id)
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def list_for_appointment(self, appointment_id: uuid.UUID) -> list[AppointmentParticipant]:
        stmt = select(AppointmentParticipant).where(AppointmentParticipant.appointment_id == appointment_id)
        return list((await self._session.execute(stmt)).scalars().all())

    async def flush(self) -> None:
        await self._session.flush()


class SqlAlchemyStatusHistoryRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, entry: AppointmentStatusHistory) -> None:
        self._session.add(entry)
        await self._session.flush()

    async def list_for_appointment(self, appointment_id: uuid.UUID) -> list[AppointmentStatusHistory]:
        stmt = (
            select(AppointmentStatusHistory)
            .where(AppointmentStatusHistory.appointment_id == appointment_id)
            .order_by(AppointmentStatusHistory.created_at)
        )
        return list((await self._session.execute(stmt)).scalars().all())


class SqlAlchemyRescheduleHistoryRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, entry: AppointmentRescheduleHistory) -> None:
        self._session.add(entry)
        await self._session.flush()

    async def list_for_appointment(self, appointment_id: uuid.UUID) -> list[AppointmentRescheduleHistory]:
        stmt = (
            select(AppointmentRescheduleHistory)
            .where(AppointmentRescheduleHistory.appointment_id == appointment_id)
            .order_by(AppointmentRescheduleHistory.created_at)
        )
        return list((await self._session.execute(stmt)).scalars().all())


class SqlAlchemyCancellationRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, entry: AppointmentCancellation) -> None:
        self._session.add(entry)
        await self._session.flush()

    async def get_for_appointment(self, appointment_id: uuid.UUID) -> AppointmentCancellation | None:
        stmt = (
            select(AppointmentCancellation)
            .where(AppointmentCancellation.appointment_id == appointment_id)
            .order_by(AppointmentCancellation.cancelled_at.desc())
            .limit(1)
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()


class SqlAlchemyReminderRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, reminder: AppointmentReminder) -> None:
        self._session.add(reminder)
        await self._session.flush()

    async def list_for_appointment(self, appointment_id: uuid.UUID) -> list[AppointmentReminder]:
        stmt = select(AppointmentReminder).where(AppointmentReminder.appointment_id == appointment_id)
        return list((await self._session.execute(stmt)).scalars().all())

    async def list_due(self, *, now: datetime.datetime) -> list[AppointmentReminder]:
        stmt = select(AppointmentReminder).where(
            AppointmentReminder.status.in_(["SCHEDULED", "FAILED"]),
            AppointmentReminder.scheduled_for <= now,
            or_(AppointmentReminder.next_attempt_at.is_(None), AppointmentReminder.next_attempt_at <= now),
        )
        return list((await self._session.execute(stmt)).scalars().all())

    async def cancel_pending_for_appointment(self, appointment_id: uuid.UUID) -> None:
        stmt = select(AppointmentReminder).where(
            AppointmentReminder.appointment_id == appointment_id,
            AppointmentReminder.status.in_(["SCHEDULED", "FAILED"]),
        )
        pending = list((await self._session.execute(stmt)).scalars().all())
        now = datetime.datetime.now(datetime.UTC)
        for reminder in pending:
            reminder.status = "CANCELLED"
            reminder.cancelled_at = now
        await self._session.flush()


class SqlAlchemyWaitlistRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, entry: AppointmentWaitlistEntry) -> None:
        self._session.add(entry)
        await self._session.flush()

    async def get_by_id(self, entry_id: uuid.UUID) -> AppointmentWaitlistEntry | None:
        stmt = select(AppointmentWaitlistEntry).where(AppointmentWaitlistEntry.id == entry_id)
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def list_for_patient(self, patient_id: uuid.UUID) -> list[AppointmentWaitlistEntry]:
        stmt = select(AppointmentWaitlistEntry).where(AppointmentWaitlistEntry.patient_id == patient_id)
        return list((await self._session.execute(stmt)).scalars().all())

    async def list_matching(
        self, *, provider_id: uuid.UUID, service_id: uuid.UUID, slot_start_at: datetime.datetime
    ) -> list[AppointmentWaitlistEntry]:
        slot_date = slot_start_at.date()
        stmt = select(AppointmentWaitlistEntry).where(
            AppointmentWaitlistEntry.provider_id == provider_id,
            AppointmentWaitlistEntry.service_id == service_id,
            AppointmentWaitlistEntry.status == "ACTIVE",
            AppointmentWaitlistEntry.date_from <= slot_date,
            AppointmentWaitlistEntry.date_to >= slot_date,
        )
        return list((await self._session.execute(stmt)).scalars().all())


class SqlAlchemyExternalCalendarRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, link: AppointmentExternalCalendarLink) -> None:
        self._session.add(link)
        await self._session.flush()

    async def get_for_appointment(
        self, appointment_id: uuid.UUID, calendar_provider: str
    ) -> AppointmentExternalCalendarLink | None:
        stmt = select(AppointmentExternalCalendarLink).where(
            AppointmentExternalCalendarLink.appointment_id == appointment_id,
            AppointmentExternalCalendarLink.calendar_provider == calendar_provider,
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def list_for_appointment(self, appointment_id: uuid.UUID) -> list[AppointmentExternalCalendarLink]:
        stmt = select(AppointmentExternalCalendarLink).where(
            AppointmentExternalCalendarLink.appointment_id == appointment_id
        )
        return list((await self._session.execute(stmt)).scalars().all())

    async def list_pending_retry(self, *, now: datetime.datetime) -> list[AppointmentExternalCalendarLink]:
        stmt = select(AppointmentExternalCalendarLink).where(
            AppointmentExternalCalendarLink.sync_status == "FAILED",
            AppointmentExternalCalendarLink.next_retry_at.isnot(None),
            AppointmentExternalCalendarLink.next_retry_at <= now,
        )
        return list((await self._session.execute(stmt)).scalars().all())


class SqlAlchemyProcessedEventRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def has_processed(self, event_id: uuid.UUID) -> bool:
        stmt = select(AppointmentProcessedEvent).where(AppointmentProcessedEvent.event_id == event_id)
        return (await self._session.execute(stmt)).scalar_one_or_none() is not None

    async def mark_processed(self, event_id: uuid.UUID, event_type: str) -> None:
        self._session.add(AppointmentProcessedEvent(event_id=event_id, event_type=event_type))
        await self._session.flush()


class SqlAlchemyOutboxRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def enqueue(
        self,
        event_type: str,
        payload: dict,
        *,
        aggregate_id: uuid.UUID | None = None,
        aggregate_type: str = "Appointment",
    ) -> None:
        self._session.add(
            EventOutbox(
                event_type=event_type, aggregate_type=aggregate_type, aggregate_id=aggregate_id, payload=payload
            )
        )
        await self._session.flush()
