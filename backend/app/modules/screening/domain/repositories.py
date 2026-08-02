"""Repository ports (protocols) the Screening evaluation application layer
depends on. Same rationale as every other module's
`domain/repositories.py`: services depend on these Protocols, never on
`infrastructure.repositories` directly, so unit tests can substitute
fakes/mocks for the database.
"""

from __future__ import annotations

import datetime
import uuid
from typing import Protocol

from app.modules.screening.domain.models import (
    ScreeningEmergencyAcknowledgement,
    ScreeningEvaluation,
    ScreeningEvaluationStatusHistory,
    ScreeningFlag,
    ScreeningOutcome,
    ScreeningProviderReview,
    ScreeningProviderReviewHistory,
    ScreeningRecommendation,
    ScreeningRuleMatch,
    ScreeningScoreResult,
)


class EvaluationRepository(Protocol):
    async def add(self, evaluation: ScreeningEvaluation) -> None: ...
    async def get_by_id(self, evaluation_id: uuid.UUID) -> ScreeningEvaluation | None: ...
    async def get_by_id_for_update(self, evaluation_id: uuid.UUID) -> ScreeningEvaluation | None: ...
    async def get_current_by_snapshot(self, response_snapshot_id: uuid.UUID) -> ScreeningEvaluation | None: ...
    async def get_current_by_snapshot_for_update(
        self, response_snapshot_id: uuid.UUID
    ) -> ScreeningEvaluation | None: ...
    async def get_current_by_appointment(self, appointment_id: uuid.UUID) -> ScreeningEvaluation | None: ...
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
    ) -> tuple[list[ScreeningEvaluation], int]: ...
    async def flush(self) -> None: ...


class ScoreResultRepository(Protocol):
    async def add(self, score: ScreeningScoreResult) -> None: ...
    async def list_for_evaluation(self, evaluation_id: uuid.UUID) -> list[ScreeningScoreResult]: ...


class RuleMatchRepository(Protocol):
    async def add(self, match: ScreeningRuleMatch) -> None: ...
    async def list_for_evaluation(self, evaluation_id: uuid.UUID) -> list[ScreeningRuleMatch]: ...


class OutcomeRepository(Protocol):
    async def add(self, outcome: ScreeningOutcome) -> None: ...
    async def list_for_evaluation(
        self, evaluation_id: uuid.UUID, *, active_only: bool = False
    ) -> list[ScreeningOutcome]: ...


class FlagRepository(Protocol):
    async def add(self, flag: ScreeningFlag) -> None: ...
    async def list_for_evaluation(self, evaluation_id: uuid.UUID) -> list[ScreeningFlag]: ...


class RecommendationRepository(Protocol):
    async def add(self, recommendation: ScreeningRecommendation) -> None: ...
    async def list_for_evaluation(
        self, evaluation_id: uuid.UUID, *, audience: str | None = None
    ) -> list[ScreeningRecommendation]: ...


class ProviderReviewRepository(Protocol):
    async def add(self, review: ScreeningProviderReview) -> None: ...
    async def get_by_id(self, review_id: uuid.UUID) -> ScreeningProviderReview | None: ...
    async def get_by_id_for_update(self, review_id: uuid.UUID) -> ScreeningProviderReview | None: ...
    async def get_for_evaluation(self, evaluation_id: uuid.UUID) -> ScreeningProviderReview | None: ...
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
    ) -> tuple[list[ScreeningProviderReview], int]: ...
    async def list_overdue(self, *, now: datetime.datetime) -> list[ScreeningProviderReview]: ...
    async def flush(self) -> None: ...


class ProviderReviewHistoryRepository(Protocol):
    async def add(self, entry: ScreeningProviderReviewHistory) -> None: ...
    async def list_for_review(self, review_id: uuid.UUID) -> list[ScreeningProviderReviewHistory]: ...


class EmergencyAcknowledgementRepository(Protocol):
    async def add(self, ack: ScreeningEmergencyAcknowledgement) -> None: ...
    async def list_for_evaluation(self, evaluation_id: uuid.UUID) -> list[ScreeningEmergencyAcknowledgement]: ...


class StatusHistoryRepository(Protocol):
    async def add(self, entry: ScreeningEvaluationStatusHistory) -> None: ...
    async def list_for_evaluation(self, evaluation_id: uuid.UUID) -> list[ScreeningEvaluationStatusHistory]: ...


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
        aggregate_type: str = "ScreeningEvaluation",
    ) -> None: ...
