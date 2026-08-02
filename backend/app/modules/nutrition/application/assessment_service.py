"""Assessment and fact capture (Nutrition spec 12.1-12.5, 22.2).

Fact upserts (spec 12.3, `PUT .../facts/{factCode}`) mutate the draft fact
in place and automatically move a `DRAFT` assessment to `IN_PROGRESS` on
first write — the spec's immutability guarantee ("Completed assessments
and their facts must be immutable", spec 23.5) only binds once the
*assessment* reaches `COMPLETED` (enforced by this service checking
status, and by a DB trigger as defence in depth — see the migration).

No per-fact status-history/outbox entries are written (spec's own event
list, section 20.1, has no per-fact event — only
`NutritionAssessmentSafetyConcernDetected`, which needs a safety-rule
engine this build doesn't have, so isn't raised yet). Each fact write does
get its own audit-trail entry, since recording a structured health fact
(an allergy, a restriction, ...) is exactly the kind of "sensitive write"
design principle 13 requires auditing, independent of whether the
overall assessment has a public status change.
"""

from __future__ import annotations

import datetime
import uuid
from typing import Any

from app.modules.nutrition.application import access
from app.modules.nutrition.domain.events import NutritionEvent
from app.modules.nutrition.domain.exceptions import NutritionError
from app.modules.nutrition.domain.models import (
    NutritionAssessment,
    NutritionAssessmentFact,
    NutritionAuditEvent,
    NutritionStatusHistory,
)
from app.modules.nutrition.domain.repositories import (
    NutritionAssessmentFactRepository,
    NutritionAssessmentRepository,
    NutritionAuditRepository,
    NutritionEngagementMemberRepository,
    NutritionEngagementRepository,
    NutritionStatusHistoryRepository,
    OutboxRepository,
)
from app.modules.nutrition.infrastructure.crypto import get_content_cipher
from app.modules.nutrition.infrastructure.screening_adapter import ScreeningAdapter

_MUTABLE_ASSESSMENT_STATUSES = {"DRAFT", "IN_PROGRESS"}


def _infer_value_type(value: Any) -> str:
    if isinstance(value, bool):
        return "BOOLEAN"
    if isinstance(value, (int, float)):
        return "NUMBER"
    if isinstance(value, dict):
        return "OBJECT"
    if isinstance(value, list):
        return "CODE_LIST"
    return "TEXT"


class NutritionAssessmentService:
    def __init__(
        self,
        assessments: NutritionAssessmentRepository,
        facts: NutritionAssessmentFactRepository,
        engagements: NutritionEngagementRepository,
        members: NutritionEngagementMemberRepository,
        history: NutritionStatusHistoryRepository,
        audit: NutritionAuditRepository,
        outbox: OutboxRepository,
        screening: ScreeningAdapter,
    ) -> None:
        self._assessments = assessments
        self._facts = facts
        self._engagements = engagements
        self._members = members
        self._history = history
        self._audit = audit
        self._outbox = outbox
        self._screening = screening

    async def create_assessment(
        self,
        engagement_id: uuid.UUID,
        *,
        actor_user_id: uuid.UUID,
        assessment_type: str,
        screening_response_id: uuid.UUID | None,
        consultation_id: uuid.UUID | None,
        now: datetime.datetime,
    ) -> NutritionAssessment:
        engagement = await self._require_engagement(engagement_id)
        access.require_primary_nutritionist(engagement, actor_user_id)
        if engagement.status != "ACTIVE":
            raise NutritionError.for_code("NUTRITION_ENGAGEMENT_NOT_ACTIVE")

        if screening_response_id is not None:
            submission = await self._screening.get_submission(screening_response_id)
            if submission is None:
                raise NutritionError.for_code("NUTRITION_SCREENING_RESPONSE_NOT_FOUND")
            if submission.patient_id != engagement.patient_id:
                raise NutritionError.for_code("NUTRITION_SCREENING_RESPONSE_PATIENT_MISMATCH")

        assessment_number = await self._assessments.next_number(now=now)
        assessment = NutritionAssessment(
            engagement_id=engagement_id,
            assessment_number=assessment_number,
            assessment_type=assessment_type,
            screening_response_id=screening_response_id,
            consultation_id=consultation_id,
            status="DRAFT",
            authored_by_provider_id=engagement.primary_nutritionist_provider_id,
            authored_by_user_id=actor_user_id,
            assessment_date=now.date(),
        )
        await self._assessments.add(assessment)
        await self._history.add(
            NutritionStatusHistory(
                entity_type="ASSESSMENT",
                entity_id=assessment.id,
                previous_status=None,
                new_status="DRAFT",
                actor_user_id=actor_user_id,
                actor_type="PROVIDER",
            )
        )
        await self._audit.add(
            NutritionAuditEvent(
                event_type="NUTRITION_ASSESSMENT_CREATE",
                action="NUTRITION_ASSESSMENT_CREATE",
                actor_user_id=actor_user_id,
                engagement_id=engagement_id,
                patient_id=engagement.patient_id,
                subject_type="NUTRITION_ASSESSMENT",
                subject_id=assessment.id,
                outcome="SUCCESS",
            )
        )
        await self._outbox.enqueue(
            NutritionEvent.ASSESSMENT_CREATED,
            {"assessmentId": str(assessment.id), "engagementId": str(engagement_id), "assessmentType": assessment_type},
            aggregate_id=assessment.id,
            aggregate_type="NutritionAssessment",
        )
        return assessment

    async def upsert_fact(
        self,
        assessment_id: uuid.UUID,
        *,
        actor_user_id: uuid.UUID,
        category: str,
        code: str,
        value: Any,
        value_type: str | None,
        unit_code: str | None,
        source_type: str,
        source_reference: str | None,
        verification_status: str,
        safety_critical: bool,
    ) -> NutritionAssessmentFact:
        assessment, engagement = await self._require_assessment_and_engagement(assessment_id)
        access.require_primary_nutritionist(engagement, actor_user_id)
        if assessment.status not in _MUTABLE_ASSESSMENT_STATUSES:
            raise NutritionError.for_code("NUTRITION_ASSESSMENT_IMMUTABLE")

        if assessment.status == "DRAFT":
            assessment.status = "IN_PROGRESS"

        fact = NutritionAssessmentFact(
            assessment_id=assessment_id,
            fact_category=category,
            fact_code=code,
            value_type=value_type or _infer_value_type(value),
            value_json=value,
            unit_code=unit_code,
            source_type=source_type,
            source_reference=source_reference,
            verification_status=verification_status,
            safety_critical=safety_critical,
            recorded_by=actor_user_id,
        )
        saved = await self._facts.upsert(fact)
        await self._audit.add(
            NutritionAuditEvent(
                event_type="NUTRITION_ASSESSMENT_FACT_UPSERT",
                action="NUTRITION_ASSESSMENT_FACT_UPSERT",
                actor_user_id=actor_user_id,
                engagement_id=engagement.id,
                patient_id=engagement.patient_id,
                subject_type="NUTRITION_ASSESSMENT_FACT",
                subject_id=assessment_id,
                outcome="SUCCESS",
                reason_code=category,
            )
        )
        return saved

    async def complete_assessment(
        self,
        assessment_id: uuid.UUID,
        *,
        actor_user_id: uuid.UUID,
        professional_summary: str | None,
        attestation_accepted: bool,
        expected_version: int,
        now: datetime.datetime,
    ) -> NutritionAssessment:
        assessment, engagement = await self._require_assessment_and_engagement(assessment_id, for_update=True)
        access.require_primary_nutritionist(engagement, actor_user_id)
        if assessment.version != expected_version:
            raise NutritionError.for_code("NUTRITION_ASSESSMENT_VERSION_CONFLICT")
        if assessment.status not in _MUTABLE_ASSESSMENT_STATUSES:
            raise NutritionError.for_code("NUTRITION_ASSESSMENT_STATE_INVALID")
        if not attestation_accepted:
            raise NutritionError.for_code("NUTRITION_ASSESSMENT_ATTESTATION_REQUIRED")

        previous = assessment.status
        assessment.status = "COMPLETED"
        assessment.completed_at = now
        assessment.interpreted_summary_encrypted = get_content_cipher().encrypt(professional_summary)

        await self._history.add(
            NutritionStatusHistory(
                entity_type="ASSESSMENT",
                entity_id=assessment.id,
                previous_status=previous,
                new_status="COMPLETED",
                actor_user_id=actor_user_id,
                actor_type="PROVIDER",
            )
        )
        await self._audit.add(
            NutritionAuditEvent(
                event_type="NUTRITION_ASSESSMENT_COMPLETE",
                action="NUTRITION_ASSESSMENT_COMPLETE",
                actor_user_id=actor_user_id,
                engagement_id=engagement.id,
                patient_id=engagement.patient_id,
                subject_type="NUTRITION_ASSESSMENT",
                subject_id=assessment.id,
                outcome="SUCCESS",
            )
        )
        await self._outbox.enqueue(
            NutritionEvent.ASSESSMENT_COMPLETED,
            {"assessmentId": str(assessment.id), "engagementId": str(engagement.id)},
            aggregate_id=assessment.id,
            aggregate_type="NutritionAssessment",
        )
        return assessment

    async def get_for_actor(
        self, assessment_id: uuid.UUID, *, actor_user_id: uuid.UUID
    ) -> tuple[NutritionAssessment, list[NutritionAssessmentFact]]:
        assessment, engagement = await self._require_assessment_and_engagement(assessment_id)
        await access.require_read_access(engagement, self._members, actor_user_id)
        facts = await self._facts.list_for_assessment(assessment_id)
        return assessment, facts

    async def list_for_engagement(
        self, engagement_id: uuid.UUID, *, actor_user_id: uuid.UUID
    ) -> list[NutritionAssessment]:
        engagement = await self._require_engagement(engagement_id)
        await access.require_read_access(engagement, self._members, actor_user_id)
        return await self._assessments.list_for_engagement(engagement_id)

    # --- internal helpers ----------------------------------------------

    async def _require_engagement(self, engagement_id: uuid.UUID):
        engagement = await self._engagements.get_by_id(engagement_id)
        if engagement is None:
            raise NutritionError.for_code("NUTRITION_ENGAGEMENT_NOT_FOUND")
        return engagement

    async def _require_assessment_and_engagement(self, assessment_id: uuid.UUID, *, for_update: bool = False):
        assessment = (
            await self._assessments.get_by_id_for_update(assessment_id)
            if for_update
            else await self._assessments.get_by_id(assessment_id)
        )
        if assessment is None:
            raise NutritionError.for_code("NUTRITION_ASSESSMENT_NOT_FOUND")
        engagement = await self._require_engagement(assessment.engagement_id)
        return assessment, engagement
