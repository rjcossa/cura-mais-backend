"""SQLAlchemy implementations of the repository ports declared in
`domain/repositories.py`. Same conventions as
`app.modules.appointments.infrastructure.repositories`.
"""

from __future__ import annotations

import datetime
import uuid

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.screening.domain.models import (
    EventOutbox,
    ScreeningEmergencyAcknowledgement,
    ScreeningEvaluation,
    ScreeningEvaluationProcessedEvent,
    ScreeningEvaluationStatusHistory,
    ScreeningFlag,
    ScreeningOutcome,
    ScreeningProviderReview,
    ScreeningProviderReviewHistory,
    ScreeningRecommendation,
    ScreeningRuleMatch,
    ScreeningScoreResult,
)


class SqlAlchemyEvaluationRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, evaluation: ScreeningEvaluation) -> None:
        self._session.add(evaluation)
        await self._session.flush()

    async def get_by_id(self, evaluation_id: uuid.UUID) -> ScreeningEvaluation | None:
        stmt = select(ScreeningEvaluation).where(ScreeningEvaluation.id == evaluation_id)
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_by_id_for_update(self, evaluation_id: uuid.UUID) -> ScreeningEvaluation | None:
        stmt = select(ScreeningEvaluation).where(ScreeningEvaluation.id == evaluation_id).with_for_update()
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_current_by_snapshot(self, response_snapshot_id: uuid.UUID) -> ScreeningEvaluation | None:
        stmt = select(ScreeningEvaluation).where(
            ScreeningEvaluation.response_snapshot_id == response_snapshot_id, ScreeningEvaluation.current.is_(True)
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_current_by_snapshot_for_update(self, response_snapshot_id: uuid.UUID) -> ScreeningEvaluation | None:
        stmt = (
            select(ScreeningEvaluation)
            .where(
                ScreeningEvaluation.response_snapshot_id == response_snapshot_id, ScreeningEvaluation.current.is_(True)
            )
            .with_for_update()
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_current_by_appointment(self, appointment_id: uuid.UUID) -> ScreeningEvaluation | None:
        stmt = (
            select(ScreeningEvaluation)
            .where(ScreeningEvaluation.appointment_id == appointment_id, ScreeningEvaluation.current.is_(True))
            .order_by(ScreeningEvaluation.created_at.desc())
            .limit(1)
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def search(
        self,
        *,
        status: str | None = None,
        priority: str | None = None,
        provider_review_required: bool | None = None,
        provider_id: uuid.UUID | None = None,
        patient_id: uuid.UUID | None = None,
        date_from: datetime.datetime | None = None,
        date_to: datetime.datetime | None = None,
        page: int = 0,
        size: int = 20,
    ) -> tuple[list[ScreeningEvaluation], int]:
        conditions = []
        if status:
            conditions.append(ScreeningEvaluation.status == status)
        if priority:
            conditions.append(ScreeningEvaluation.overall_priority == priority)
        if provider_review_required is not None:
            conditions.append(ScreeningEvaluation.provider_review_required.is_(provider_review_required))
        if provider_id:
            conditions.append(ScreeningEvaluation.provider_id == provider_id)
        if patient_id:
            conditions.append(ScreeningEvaluation.patient_id == patient_id)
        if date_from:
            conditions.append(ScreeningEvaluation.created_at >= date_from)
        if date_to:
            conditions.append(ScreeningEvaluation.created_at < date_to)

        count_stmt = select(func.count()).select_from(ScreeningEvaluation).where(*conditions)
        total = (await self._session.execute(count_stmt)).scalar_one()

        stmt = (
            select(ScreeningEvaluation)
            .where(*conditions)
            .order_by(ScreeningEvaluation.created_at.desc())
            .offset(page * size)
            .limit(size)
        )
        rows = list((await self._session.execute(stmt)).scalars().all())
        return rows, total

    async def flush(self) -> None:
        await self._session.flush()


class SqlAlchemyScoreResultRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, score: ScreeningScoreResult) -> None:
        self._session.add(score)
        await self._session.flush()

    async def list_for_evaluation(self, evaluation_id: uuid.UUID) -> list[ScreeningScoreResult]:
        stmt = select(ScreeningScoreResult).where(ScreeningScoreResult.evaluation_id == evaluation_id)
        return list((await self._session.execute(stmt)).scalars().all())


class SqlAlchemyRuleMatchRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, match: ScreeningRuleMatch) -> None:
        self._session.add(match)
        await self._session.flush()

    async def list_for_evaluation(self, evaluation_id: uuid.UUID) -> list[ScreeningRuleMatch]:
        stmt = (
            select(ScreeningRuleMatch)
            .where(ScreeningRuleMatch.evaluation_id == evaluation_id)
            .order_by(ScreeningRuleMatch.evaluation_order)
        )
        return list((await self._session.execute(stmt)).scalars().all())


class SqlAlchemyOutcomeRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, outcome: ScreeningOutcome) -> None:
        self._session.add(outcome)
        await self._session.flush()

    async def list_for_evaluation(
        self, evaluation_id: uuid.UUID, *, active_only: bool = False
    ) -> list[ScreeningOutcome]:
        conditions = [ScreeningOutcome.evaluation_id == evaluation_id]
        if active_only:
            conditions.append(ScreeningOutcome.active.is_(True))
        stmt = select(ScreeningOutcome).where(*conditions)
        return list((await self._session.execute(stmt)).scalars().all())


class SqlAlchemyFlagRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, flag: ScreeningFlag) -> None:
        self._session.add(flag)
        await self._session.flush()

    async def list_for_evaluation(self, evaluation_id: uuid.UUID) -> list[ScreeningFlag]:
        stmt = select(ScreeningFlag).where(ScreeningFlag.evaluation_id == evaluation_id)
        return list((await self._session.execute(stmt)).scalars().all())


class SqlAlchemyRecommendationRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, recommendation: ScreeningRecommendation) -> None:
        self._session.add(recommendation)
        await self._session.flush()

    async def list_for_evaluation(
        self, evaluation_id: uuid.UUID, *, audience: str | None = None
    ) -> list[ScreeningRecommendation]:
        conditions = [ScreeningRecommendation.evaluation_id == evaluation_id, ScreeningRecommendation.active.is_(True)]
        if audience:
            conditions.append(ScreeningRecommendation.audience == audience)
        stmt = select(ScreeningRecommendation).where(*conditions).order_by(ScreeningRecommendation.priority.desc())
        return list((await self._session.execute(stmt)).scalars().all())


class SqlAlchemyProviderReviewRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, review: ScreeningProviderReview) -> None:
        self._session.add(review)
        await self._session.flush()

    async def get_by_id(self, review_id: uuid.UUID) -> ScreeningProviderReview | None:
        stmt = select(ScreeningProviderReview).where(ScreeningProviderReview.id == review_id)
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_by_id_for_update(self, review_id: uuid.UUID) -> ScreeningProviderReview | None:
        stmt = select(ScreeningProviderReview).where(ScreeningProviderReview.id == review_id).with_for_update()
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_for_evaluation(self, evaluation_id: uuid.UUID) -> ScreeningProviderReview | None:
        stmt = (
            select(ScreeningProviderReview)
            .where(ScreeningProviderReview.evaluation_id == evaluation_id)
            .order_by(ScreeningProviderReview.created_at.desc())
            .limit(1)
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def list_queue(
        self,
        provider_id: uuid.UUID,
        *,
        status: str | None = None,
        priority: str | None = None,
        appointment_id: uuid.UUID | None = None,
        due_before: datetime.datetime | None = None,
        page: int = 0,
        size: int = 20,
    ) -> tuple[list[ScreeningProviderReview], int]:
        conditions = [ScreeningProviderReview.provider_id == provider_id]
        if status:
            conditions.append(ScreeningProviderReview.status == status)
        if due_before:
            conditions.append(ScreeningProviderReview.due_at <= due_before)

        joined_conditions = list(conditions)
        if priority or appointment_id:
            joined_conditions.append(ScreeningProviderReview.evaluation_id == ScreeningEvaluation.id)
            if priority:
                joined_conditions.append(ScreeningEvaluation.overall_priority == priority)
            if appointment_id:
                joined_conditions.append(ScreeningEvaluation.appointment_id == appointment_id)
            count_stmt = (
                select(func.count())
                .select_from(ScreeningProviderReview)
                .join(ScreeningEvaluation, ScreeningProviderReview.evaluation_id == ScreeningEvaluation.id)
                .where(*joined_conditions)
            )
            stmt = (
                select(ScreeningProviderReview)
                .join(ScreeningEvaluation, ScreeningProviderReview.evaluation_id == ScreeningEvaluation.id)
                .where(*joined_conditions)
                .order_by(ScreeningProviderReview.due_at.asc().nulls_last())
                .offset(page * size)
                .limit(size)
            )
        else:
            count_stmt = select(func.count()).select_from(ScreeningProviderReview).where(*conditions)
            stmt = (
                select(ScreeningProviderReview)
                .where(*conditions)
                .order_by(ScreeningProviderReview.due_at.asc().nulls_last())
                .offset(page * size)
                .limit(size)
            )

        total = (await self._session.execute(count_stmt)).scalar_one()
        rows = list((await self._session.execute(stmt)).scalars().all())
        return rows, total

    async def list_overdue(self, *, now: datetime.datetime) -> list[ScreeningProviderReview]:
        stmt = select(ScreeningProviderReview).where(
            ScreeningProviderReview.status.in_(["PENDING", "IN_PROGRESS"]),
            ScreeningProviderReview.due_at.isnot(None),
            ScreeningProviderReview.due_at < now,
        )
        return list((await self._session.execute(stmt)).scalars().all())

    async def flush(self) -> None:
        await self._session.flush()


class SqlAlchemyProviderReviewHistoryRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, entry: ScreeningProviderReviewHistory) -> None:
        self._session.add(entry)
        await self._session.flush()

    async def list_for_review(self, review_id: uuid.UUID) -> list[ScreeningProviderReviewHistory]:
        stmt = (
            select(ScreeningProviderReviewHistory)
            .where(ScreeningProviderReviewHistory.review_id == review_id)
            .order_by(ScreeningProviderReviewHistory.created_at)
        )
        return list((await self._session.execute(stmt)).scalars().all())


class SqlAlchemyEmergencyAcknowledgementRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, ack: ScreeningEmergencyAcknowledgement) -> None:
        self._session.add(ack)
        await self._session.flush()

    async def list_for_evaluation(self, evaluation_id: uuid.UUID) -> list[ScreeningEmergencyAcknowledgement]:
        stmt = select(ScreeningEmergencyAcknowledgement).where(
            ScreeningEmergencyAcknowledgement.evaluation_id == evaluation_id
        )
        return list((await self._session.execute(stmt)).scalars().all())


class SqlAlchemyStatusHistoryRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, entry: ScreeningEvaluationStatusHistory) -> None:
        self._session.add(entry)
        await self._session.flush()

    async def list_for_evaluation(self, evaluation_id: uuid.UUID) -> list[ScreeningEvaluationStatusHistory]:
        stmt = (
            select(ScreeningEvaluationStatusHistory)
            .where(ScreeningEvaluationStatusHistory.evaluation_id == evaluation_id)
            .order_by(ScreeningEvaluationStatusHistory.created_at)
        )
        return list((await self._session.execute(stmt)).scalars().all())


class SqlAlchemyProcessedEventRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def has_processed(self, event_id: uuid.UUID) -> bool:
        stmt = select(ScreeningEvaluationProcessedEvent).where(ScreeningEvaluationProcessedEvent.event_id == event_id)
        return (await self._session.execute(stmt)).scalar_one_or_none() is not None

    async def mark_processed(self, event_id: uuid.UUID, event_type: str) -> None:
        self._session.add(ScreeningEvaluationProcessedEvent(event_id=event_id, event_type=event_type))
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
        aggregate_type: str = "ScreeningEvaluation",
    ) -> None:
        self._session.add(
            EventOutbox(
                event_type=event_type, aggregate_type=aggregate_type, aggregate_id=aggregate_id, payload=payload
            )
        )
        await self._session.flush()
