"""Goal management (Nutrition spec 13.1-13.3).

`change_status` enforces a small explicit transition table rather than
accepting any target status — terminal statuses (`ACHIEVED`,
`NOT_ACHIEVED`, `CANCELLED`, `SUPERSEDED`) have no outgoing transitions.
Changing status never fabricates `patient_agreed`/`patient_agreed_at` —
moving a goal to `ACTIVE` doesn't imply the patient agreed to it if they
hadn't already; that flag is tracked independently and only ever set by
the patient-agreement input at creation (spec 13.1's own request body
already carries `patientAgreed` at creation time; there's no separate
patient-acknowledgement endpoint for goals in spec section 13).
"""

from __future__ import annotations

import datetime
import uuid
from decimal import Decimal

from app.modules.nutrition.application import access
from app.modules.nutrition.domain.events import NutritionEvent
from app.modules.nutrition.domain.exceptions import NutritionError
from app.modules.nutrition.domain.models import NutritionAuditEvent, NutritionGoal, NutritionStatusHistory
from app.modules.nutrition.domain.repositories import (
    NutritionAuditRepository,
    NutritionEngagementMemberRepository,
    NutritionEngagementRepository,
    NutritionGoalRepository,
    NutritionStatusHistoryRepository,
    OutboxRepository,
)
from app.modules.nutrition.infrastructure.crypto import get_content_cipher

_ALLOWED_TRANSITIONS: dict[str, set[str]] = {
    "DRAFT": {"ACTIVE", "CANCELLED"},
    "PROPOSED": {"ACTIVE", "CANCELLED"},
    "ACTIVE": {"PAUSED", "ACHIEVED", "NOT_ACHIEVED", "CANCELLED"},
    "PAUSED": {"ACTIVE", "ACHIEVED", "NOT_ACHIEVED", "CANCELLED"},
}
_STATUS_EVENTS: dict[str, str] = {
    "ACTIVE": NutritionEvent.GOAL_ACTIVATED,
    "PAUSED": NutritionEvent.GOAL_PAUSED,
    "ACHIEVED": NutritionEvent.GOAL_ACHIEVED,
}


class NutritionGoalService:
    def __init__(
        self,
        goals: NutritionGoalRepository,
        engagements: NutritionEngagementRepository,
        members: NutritionEngagementMemberRepository,
        history: NutritionStatusHistoryRepository,
        audit: NutritionAuditRepository,
        outbox: OutboxRepository,
    ) -> None:
        self._goals = goals
        self._engagements = engagements
        self._members = members
        self._history = history
        self._audit = audit
        self._outbox = outbox

    async def create_goal(
        self,
        engagement_id: uuid.UUID,
        *,
        actor_user_id: uuid.UUID,
        goal_type: str,
        title: str,
        description: str | None,
        baseline_value: Decimal | None,
        baseline_unit_code: str | None,
        baseline_measurement_id: uuid.UUID | None,
        target_min_value: Decimal | None,
        target_preferred_value: Decimal | None,
        target_max_value: Decimal | None,
        target_unit_code: str | None,
        target_direction: str | None,
        target_date: datetime.date | None,
        priority: int,
        patient_agreed: bool,
        now: datetime.datetime,
    ) -> NutritionGoal:
        engagement = await self._require_engagement(engagement_id)
        access.require_primary_nutritionist(engagement, actor_user_id)
        if engagement.status != "ACTIVE":
            raise NutritionError.for_code("NUTRITION_ENGAGEMENT_NOT_ACTIVE")

        status = "ACTIVE" if patient_agreed else "DRAFT"
        goal = NutritionGoal(
            engagement_id=engagement_id,
            goal_type=goal_type,
            title=title,
            description_encrypted=get_content_cipher().encrypt(description),
            baseline_value=baseline_value,
            baseline_unit_code=baseline_unit_code,
            baseline_measurement_id=baseline_measurement_id,
            target_min_value=target_min_value,
            target_preferred_value=target_preferred_value,
            target_max_value=target_max_value,
            target_unit_code=target_unit_code,
            target_direction=target_direction,
            priority=priority,
            status=status,
            start_date=now.date(),
            target_date=target_date,
            patient_agreed=patient_agreed,
            patient_agreed_at=now if patient_agreed else None,
            created_by=actor_user_id,
        )
        await self._goals.add(goal)
        await self._history.add(
            NutritionStatusHistory(
                entity_type="GOAL",
                entity_id=goal.id,
                previous_status=None,
                new_status=status,
                actor_user_id=actor_user_id,
                actor_type="PROVIDER",
            )
        )
        await self._audit.add(
            NutritionAuditEvent(
                event_type="NUTRITION_GOAL_CREATE",
                action="NUTRITION_GOAL_CREATE",
                actor_user_id=actor_user_id,
                engagement_id=engagement_id,
                patient_id=engagement.patient_id,
                subject_type="NUTRITION_GOAL",
                subject_id=goal.id,
                outcome="SUCCESS",
            )
        )
        await self._outbox.enqueue(
            NutritionEvent.GOAL_CREATED,
            {"goalId": str(goal.id), "engagementId": str(engagement_id), "goalType": goal_type, "status": status},
            aggregate_id=goal.id,
            aggregate_type="NutritionGoal",
        )
        return goal

    async def update_goal(
        self,
        goal_id: uuid.UUID,
        *,
        actor_user_id: uuid.UUID,
        expected_version: int,
        title: str | None = None,
        description: str | None = None,
        target_min_value: Decimal | None = None,
        target_preferred_value: Decimal | None = None,
        target_max_value: Decimal | None = None,
        target_unit_code: str | None = None,
        target_date: datetime.date | None = None,
        priority: int | None = None,
    ) -> NutritionGoal:
        goal, engagement = await self._require_goal_and_engagement(goal_id, for_update=True)
        access.require_primary_nutritionist(engagement, actor_user_id)
        if goal.version != expected_version:
            raise NutritionError.for_code("NUTRITION_GOAL_VERSION_CONFLICT")
        if goal.status not in _ALLOWED_TRANSITIONS:
            raise NutritionError.for_code("NUTRITION_GOAL_STATE_INVALID")

        if title is not None:
            goal.title = title
        if description is not None:
            goal.description_encrypted = get_content_cipher().encrypt(description)
        if target_min_value is not None:
            goal.target_min_value = target_min_value
        if target_preferred_value is not None:
            goal.target_preferred_value = target_preferred_value
        if target_max_value is not None:
            goal.target_max_value = target_max_value
        if target_unit_code is not None:
            goal.target_unit_code = target_unit_code
        if target_date is not None:
            goal.target_date = target_date
        if priority is not None:
            goal.priority = priority

        await self._audit.add(
            NutritionAuditEvent(
                event_type="NUTRITION_GOAL_UPDATE",
                action="NUTRITION_GOAL_UPDATE",
                actor_user_id=actor_user_id,
                engagement_id=engagement.id,
                patient_id=engagement.patient_id,
                subject_type="NUTRITION_GOAL",
                subject_id=goal.id,
                outcome="SUCCESS",
            )
        )
        await self._outbox.enqueue(
            NutritionEvent.GOAL_CHANGED,
            {"goalId": str(goal.id), "engagementId": str(engagement.id)},
            aggregate_id=goal.id,
            aggregate_type="NutritionGoal",
        )
        return goal

    async def change_status(
        self,
        goal_id: uuid.UUID,
        *,
        actor_user_id: uuid.UUID,
        target_status: str,
        reason: str | None,
        expected_version: int,
    ) -> NutritionGoal:
        goal, engagement = await self._require_goal_and_engagement(goal_id, for_update=True)
        access.require_primary_nutritionist(engagement, actor_user_id)
        if goal.version != expected_version:
            raise NutritionError.for_code("NUTRITION_GOAL_VERSION_CONFLICT")
        allowed = _ALLOWED_TRANSITIONS.get(goal.status, set())
        if target_status not in allowed:
            raise NutritionError.for_code("NUTRITION_GOAL_STATE_INVALID")

        previous = goal.status
        goal.status = target_status
        await self._history.add(
            NutritionStatusHistory(
                entity_type="GOAL",
                entity_id=goal.id,
                previous_status=previous,
                new_status=target_status,
                actor_user_id=actor_user_id,
                actor_type="PROVIDER",
                reason_code=(reason or "")[:120] or None,
            )
        )
        await self._audit.add(
            NutritionAuditEvent(
                event_type="NUTRITION_GOAL_STATUS_CHANGE",
                action="NUTRITION_GOAL_STATUS_CHANGE",
                actor_user_id=actor_user_id,
                engagement_id=engagement.id,
                patient_id=engagement.patient_id,
                subject_type="NUTRITION_GOAL",
                subject_id=goal.id,
                outcome="SUCCESS",
                reason_code=reason,
            )
        )
        await self._outbox.enqueue(
            _STATUS_EVENTS.get(target_status, NutritionEvent.GOAL_CHANGED),
            {"goalId": str(goal.id), "engagementId": str(engagement.id), "status": target_status},
            aggregate_id=goal.id,
            aggregate_type="NutritionGoal",
        )
        return goal

    async def list_for_engagement(
        self, engagement_id: uuid.UUID, *, actor_user_id: uuid.UUID, status: str | None = None
    ) -> list[NutritionGoal]:
        engagement = await self._require_engagement(engagement_id)
        await access.require_read_access(engagement, self._members, actor_user_id)
        return await self._goals.list_for_engagement(engagement_id, status=status)

    async def get_for_actor(self, goal_id: uuid.UUID, *, actor_user_id: uuid.UUID) -> NutritionGoal:
        goal, engagement = await self._require_goal_and_engagement(goal_id)
        await access.require_read_access(engagement, self._members, actor_user_id)
        return goal

    # --- internal helpers ----------------------------------------------

    async def _require_engagement(self, engagement_id: uuid.UUID):
        engagement = await self._engagements.get_by_id(engagement_id)
        if engagement is None:
            raise NutritionError.for_code("NUTRITION_ENGAGEMENT_NOT_FOUND")
        return engagement

    async def _require_goal_and_engagement(self, goal_id: uuid.UUID, *, for_update: bool = False):
        goal = await self._goals.get_by_id_for_update(goal_id) if for_update else await self._goals.get_by_id(goal_id)
        if goal is None:
            raise NutritionError.for_code("NUTRITION_GOAL_NOT_FOUND")
        engagement = await self._require_engagement(goal.engagement_id)
        return goal, engagement
