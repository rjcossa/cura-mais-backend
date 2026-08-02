"""Repository ports (protocols) the Nutrition application layer depends on.
Same rationale as every other module's `domain/repositories.py`: services
depend on these Protocols, never on `infrastructure.repositories` directly,
so unit tests can substitute fakes/mocks for the database.

Scoped so far to Iterations 1-2 (engagement/member/status-history,
assessment/facts, goals, measurements). Plan/recipe/assignment/log/
adherence/progress/safety/referral repository protocols are added once
those services are built.
"""

from __future__ import annotations

import datetime
import uuid
from typing import Protocol

from app.modules.nutrition.domain.models import (
    NutritionAssessment,
    NutritionAssessmentFact,
    NutritionAuditEvent,
    NutritionEngagement,
    NutritionEngagementMember,
    NutritionGoal,
    NutritionMeasurement,
    NutritionStatusHistory,
)


class NutritionEngagementRepository(Protocol):
    async def add(self, engagement: NutritionEngagement) -> None: ...
    async def get_by_id(self, engagement_id: uuid.UUID) -> NutritionEngagement | None: ...
    async def get_by_id_for_update(self, engagement_id: uuid.UUID) -> NutritionEngagement | None: ...
    async def next_number(self, *, now: datetime.datetime) -> str: ...
    async def has_open_engagement(
        self,
        *,
        patient_id: uuid.UUID,
        dependant_id: uuid.UUID | None,
        primary_nutritionist_provider_id: uuid.UUID,
        programme_code: str | None,
        purpose_code: str,
    ) -> bool: ...
    async def search(
        self,
        *,
        patient_id: uuid.UUID | None = None,
        primary_nutritionist_provider_id: uuid.UUID | None = None,
        status: str | None = None,
        engagement_type: str | None = None,
        page: int = 0,
        size: int = 20,
    ) -> tuple[list[NutritionEngagement], int]: ...


class NutritionEngagementMemberRepository(Protocol):
    async def add(self, member: NutritionEngagementMember) -> None: ...
    async def get_by_id(self, member_id: uuid.UUID) -> NutritionEngagementMember | None: ...
    async def list_for_engagement(self, engagement_id: uuid.UUID) -> list[NutritionEngagementMember]: ...
    async def get_active_member_for_user(
        self, engagement_id: uuid.UUID, user_id: uuid.UUID
    ) -> NutritionEngagementMember | None: ...
    async def list_active_engagement_ids_for_provider_user(self, user_id: uuid.UUID) -> list[uuid.UUID]: ...


class NutritionStatusHistoryRepository(Protocol):
    async def add(self, entry: NutritionStatusHistory) -> None: ...


class NutritionAssessmentRepository(Protocol):
    async def add(self, assessment: NutritionAssessment) -> None: ...
    async def get_by_id(self, assessment_id: uuid.UUID) -> NutritionAssessment | None: ...
    async def get_by_id_for_update(self, assessment_id: uuid.UUID) -> NutritionAssessment | None: ...
    async def next_number(self, *, now: datetime.datetime) -> str: ...
    async def list_for_engagement(self, engagement_id: uuid.UUID) -> list[NutritionAssessment]: ...


class NutritionAssessmentFactRepository(Protocol):
    async def upsert(self, fact: NutritionAssessmentFact) -> NutritionAssessmentFact: ...
    async def get(
        self, assessment_id: uuid.UUID, fact_category: str, fact_code: str
    ) -> NutritionAssessmentFact | None: ...
    async def list_for_assessment(self, assessment_id: uuid.UUID) -> list[NutritionAssessmentFact]: ...


class NutritionGoalRepository(Protocol):
    async def add(self, goal: NutritionGoal) -> None: ...
    async def get_by_id(self, goal_id: uuid.UUID) -> NutritionGoal | None: ...
    async def get_by_id_for_update(self, goal_id: uuid.UUID) -> NutritionGoal | None: ...
    async def list_for_engagement(
        self, engagement_id: uuid.UUID, *, status: str | None = None
    ) -> list[NutritionGoal]: ...


class NutritionMeasurementRepository(Protocol):
    async def add(self, measurement: NutritionMeasurement) -> None: ...
    async def get_by_id(self, measurement_id: uuid.UUID) -> NutritionMeasurement | None: ...
    async def list_for_engagement(
        self,
        engagement_id: uuid.UUID,
        *,
        measurement_type: str | None = None,
        date_from: datetime.datetime | None = None,
        date_to: datetime.datetime | None = None,
        source_type: str | None = None,
    ) -> list[NutritionMeasurement]: ...


class NutritionAuditRepository(Protocol):
    async def add(self, entry: NutritionAuditEvent) -> None: ...


class OutboxRepository(Protocol):
    async def enqueue(
        self,
        event_type: str,
        payload: dict,
        *,
        aggregate_id: uuid.UUID | None = None,
        aggregate_type: str = "NutritionEngagement",
    ) -> None: ...
