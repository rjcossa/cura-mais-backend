"""SQLAlchemy implementations of the repository ports declared in
`domain/repositories.py`. Same conventions as
`app.modules.appointments.infrastructure.repositories`.
"""

from __future__ import annotations

import datetime
import uuid

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.screening_runtime.domain.models import (
    EventOutbox,
    ScreeningAnswer,
    ScreeningAnswerFile,
    ScreeningAssignment,
    ScreeningResponseSnapshot,
    ScreeningRuntimeProcessedEvent,
    ScreeningRuntimeStatusHistory,
    ScreeningSession,
    ScreeningSessionSection,
)


class SqlAlchemyAssignmentRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, assignment: ScreeningAssignment) -> None:
        self._session.add(assignment)
        await self._session.flush()

    async def get_by_id(self, assignment_id: uuid.UUID) -> ScreeningAssignment | None:
        return await self._session.get(ScreeningAssignment, assignment_id)

    async def get_by_id_for_update(self, assignment_id: uuid.UUID) -> ScreeningAssignment | None:
        stmt = select(ScreeningAssignment).where(ScreeningAssignment.id == assignment_id).with_for_update()
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def find_active_by_source(
        self, *, source_type: str, source_reference_id: uuid.UUID, patient_id: uuid.UUID, template_version_id: uuid.UUID
    ) -> ScreeningAssignment | None:
        stmt = select(ScreeningAssignment).where(
            ScreeningAssignment.source_type == source_type,
            ScreeningAssignment.source_reference_id == source_reference_id,
            ScreeningAssignment.patient_id == patient_id,
            ScreeningAssignment.template_version_id == template_version_id,
            ScreeningAssignment.status.in_(["PENDING", "IN_PROGRESS", "COMPLETED"]),
        )
        return (await self._session.execute(stmt)).scalars().first()

    async def list_by_source_reference(
        self, *, source_type: str, source_reference_id: uuid.UUID
    ) -> list[ScreeningAssignment]:
        stmt = (
            select(ScreeningAssignment)
            .where(
                ScreeningAssignment.source_type == source_type,
                ScreeningAssignment.source_reference_id == source_reference_id,
            )
            .order_by(ScreeningAssignment.created_at.desc())
        )
        return list((await self._session.execute(stmt)).scalars().all())

    async def list_for_patient(
        self,
        patient_id: uuid.UUID,
        *,
        status: list[str] | None = None,
        source_type: str | None = None,
        due_before: datetime.datetime | None = None,
        page: int = 0,
        size: int = 20,
    ) -> tuple[list[ScreeningAssignment], int]:
        conditions = [ScreeningAssignment.patient_id == patient_id]
        if status:
            conditions.append(ScreeningAssignment.status.in_(status))
        if source_type:
            conditions.append(ScreeningAssignment.source_type == source_type)
        if due_before:
            conditions.append(ScreeningAssignment.due_at.is_not(None), ScreeningAssignment.due_at <= due_before)

        count_stmt = select(func.count(ScreeningAssignment.id)).where(*conditions)
        total = (await self._session.execute(count_stmt)).scalar_one()

        stmt = (
            select(ScreeningAssignment)
            .where(*conditions)
            .order_by(ScreeningAssignment.created_at.desc())
            .offset(page * size)
            .limit(size)
        )
        rows = list((await self._session.execute(stmt)).scalars().all())
        return rows, total

    async def list_due_for_expiry(self, *, now: datetime.datetime) -> list[ScreeningAssignment]:
        stmt = select(ScreeningAssignment).where(
            ScreeningAssignment.status.in_(["PENDING", "IN_PROGRESS"]),
            ScreeningAssignment.due_at.is_not(None),
            ScreeningAssignment.due_at < now,
        )
        return list((await self._session.execute(stmt)).scalars().all())

    async def list_due_soon(self, *, now: datetime.datetime, window: datetime.timedelta) -> list[ScreeningAssignment]:
        stmt = select(ScreeningAssignment).where(
            ScreeningAssignment.status.in_(["PENDING", "IN_PROGRESS"]),
            ScreeningAssignment.due_at.is_not(None),
            ScreeningAssignment.due_at >= now,
            ScreeningAssignment.due_at <= now + window,
            ScreeningAssignment.due_soon_notified_at.is_(None),
        )
        return list((await self._session.execute(stmt)).scalars().all())

    async def list_overdue(self, *, now: datetime.datetime) -> list[ScreeningAssignment]:
        stmt = select(ScreeningAssignment).where(
            ScreeningAssignment.status.in_(["PENDING", "IN_PROGRESS"]),
            ScreeningAssignment.due_at.is_not(None),
            ScreeningAssignment.due_at < now,
            ScreeningAssignment.overdue_notified_at.is_(None),
        )
        return list((await self._session.execute(stmt)).scalars().all())

    async def flush(self) -> None:
        await self._session.flush()


class SqlAlchemySessionRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, session_row: ScreeningSession) -> None:
        self._session.add(session_row)
        await self._session.flush()

    async def get_by_id(self, session_id: uuid.UUID) -> ScreeningSession | None:
        return await self._session.get(ScreeningSession, session_id)

    async def get_by_id_for_update(self, session_id: uuid.UUID) -> ScreeningSession | None:
        stmt = select(ScreeningSession).where(ScreeningSession.id == session_id).with_for_update()
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_active_for_assignment(self, assignment_id: uuid.UUID) -> ScreeningSession | None:
        stmt = (
            select(ScreeningSession)
            .where(
                ScreeningSession.assignment_id == assignment_id,
                ScreeningSession.status.in_(["CREATED", "IN_PROGRESS", "READY_TO_SUBMIT"]),
            )
            .order_by(ScreeningSession.attempt_number.desc())
        )
        return (await self._session.execute(stmt)).scalars().first()

    async def count_for_assignment(self, assignment_id: uuid.UUID) -> int:
        stmt = select(func.count(ScreeningSession.id)).where(ScreeningSession.assignment_id == assignment_id)
        return (await self._session.execute(stmt)).scalar_one()

    async def list_expiring(self, *, now: datetime.datetime) -> list[ScreeningSession]:
        stmt = select(ScreeningSession).where(
            ScreeningSession.status.in_(["CREATED", "IN_PROGRESS", "READY_TO_SUBMIT"]),
            ScreeningSession.expires_at.is_not(None),
            ScreeningSession.expires_at < now,
        )
        return list((await self._session.execute(stmt)).scalars().all())

    async def flush(self) -> None:
        await self._session.flush()


class SqlAlchemySessionSectionRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, section: ScreeningSessionSection) -> None:
        self._session.add(section)
        await self._session.flush()

    async def list_for_session(self, session_id: uuid.UUID) -> list[ScreeningSessionSection]:
        stmt = select(ScreeningSessionSection).where(ScreeningSessionSection.session_id == session_id)
        return list((await self._session.execute(stmt)).scalars().all())

    async def get(self, session_id: uuid.UUID, section_code: str) -> ScreeningSessionSection | None:
        stmt = select(ScreeningSessionSection).where(
            ScreeningSessionSection.session_id == session_id, ScreeningSessionSection.section_code == section_code
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def flush(self) -> None:
        await self._session.flush()


class SqlAlchemyAnswerRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def upsert(self, answer: ScreeningAnswer) -> ScreeningAnswer:
        existing = await self.get(answer.session_id, answer.question_code)
        if existing is None:
            self._session.add(answer)
            await self._session.flush()
            return answer

        # `visible_at_last_evaluation`/`excluded_from_submission` are
        # deliberately not copied from the (possibly-transient,
        # attribute-defaults-unapplied) incoming `answer` here — every
        # caller immediately re-runs `sync_visibility_and_progress` right
        # after `upsert()`, which recomputes and sets both flags
        # correctly for every answer row in the session.
        existing.answer_value = answer.answer_value
        existing.question_type = answer.question_type
        existing.validation_warnings = answer.validation_warnings
        existing.answered_by_user_id = answer.answered_by_user_id
        existing.answered_at = datetime.datetime.now(datetime.UTC)
        await self._session.flush()
        return existing

    async def get(self, session_id: uuid.UUID, question_code: str) -> ScreeningAnswer | None:
        stmt = select(ScreeningAnswer).where(
            ScreeningAnswer.session_id == session_id, ScreeningAnswer.question_code == question_code
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def list_for_session(self, session_id: uuid.UUID) -> list[ScreeningAnswer]:
        stmt = select(ScreeningAnswer).where(ScreeningAnswer.session_id == session_id)
        return list((await self._session.execute(stmt)).scalars().all())

    async def delete(self, answer: ScreeningAnswer) -> None:
        await self._session.delete(answer)
        await self._session.flush()

    async def flush(self) -> None:
        await self._session.flush()


class SqlAlchemyAnswerFileRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, answer_file: ScreeningAnswerFile) -> None:
        self._session.add(answer_file)
        await self._session.flush()

    async def get_by_id(self, answer_file_id: uuid.UUID) -> ScreeningAnswerFile | None:
        return await self._session.get(ScreeningAnswerFile, answer_file_id)

    async def list_current_for_question(self, session_id: uuid.UUID, question_code: str) -> list[ScreeningAnswerFile]:
        stmt = select(ScreeningAnswerFile).where(
            ScreeningAnswerFile.session_id == session_id,
            ScreeningAnswerFile.question_code == question_code,
            ScreeningAnswerFile.current.is_(True),
        )
        return list((await self._session.execute(stmt)).scalars().all())

    async def list_for_session(self, session_id: uuid.UUID) -> list[ScreeningAnswerFile]:
        stmt = select(ScreeningAnswerFile).where(ScreeningAnswerFile.session_id == session_id)
        return list((await self._session.execute(stmt)).scalars().all())

    async def flush(self) -> None:
        await self._session.flush()


class SqlAlchemyResponseSnapshotRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, snapshot: ScreeningResponseSnapshot) -> None:
        self._session.add(snapshot)
        await self._session.flush()

    async def get_by_id(self, snapshot_id: uuid.UUID) -> ScreeningResponseSnapshot | None:
        return await self._session.get(ScreeningResponseSnapshot, snapshot_id)

    async def get_for_session(self, session_id: uuid.UUID) -> ScreeningResponseSnapshot | None:
        stmt = select(ScreeningResponseSnapshot).where(ScreeningResponseSnapshot.session_id == session_id)
        return (await self._session.execute(stmt)).scalar_one_or_none()


class SqlAlchemyStatusHistoryRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, entry: ScreeningRuntimeStatusHistory) -> None:
        self._session.add(entry)
        await self._session.flush()

    async def list_for_entity(self, entity_type: str, entity_id: uuid.UUID) -> list[ScreeningRuntimeStatusHistory]:
        stmt = (
            select(ScreeningRuntimeStatusHistory)
            .where(
                ScreeningRuntimeStatusHistory.entity_type == entity_type,
                ScreeningRuntimeStatusHistory.entity_id == entity_id,
            )
            .order_by(ScreeningRuntimeStatusHistory.created_at)
        )
        return list((await self._session.execute(stmt)).scalars().all())


class SqlAlchemyProcessedEventRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def has_processed(self, event_id: uuid.UUID) -> bool:
        return await self._session.get(ScreeningRuntimeProcessedEvent, event_id) is not None

    async def mark_processed(self, event_id: uuid.UUID, event_type: str) -> None:
        stmt = pg_insert(ScreeningRuntimeProcessedEvent).values(event_id=event_id, event_type=event_type)
        stmt = stmt.on_conflict_do_nothing(index_elements=["event_id"])
        await self._session.execute(stmt)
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
        aggregate_type: str = "ScreeningAssignment",
    ) -> None:
        self._session.add(
            EventOutbox(
                event_type=event_type, aggregate_type=aggregate_type, aggregate_id=aggregate_id, payload=payload
            )
        )
        await self._session.flush()
