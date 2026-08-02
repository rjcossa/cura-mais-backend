"""Read-side queries (spec sections 9, 13, 18.1) and the patient-facing
result mapper (spec section 9.1: patient results must not expose internal
score thresholds, rule expressions, reviewer notes, or diagnostic labels
— `build_patient_result` only ever surfaces priority label, approved
guidance messages, and eligibility/requirement flags).
"""

from __future__ import annotations

import uuid
from typing import Any

from app.modules.screening.domain.enums import BookingEligibility, EvaluationStatus, Priority
from app.modules.screening.domain.exceptions import ScreeningError
from app.modules.screening.domain.models import ScreeningEvaluation
from app.modules.screening.domain.repositories import (
    EvaluationRepository,
    FlagRepository,
    OutcomeRepository,
    ProviderReviewRepository,
    RecommendationRepository,
    RuleMatchRepository,
    ScoreResultRepository,
)
from app.modules.screening.infrastructure.guidance import EMERGENCY_SERVICE_DISCLAIMER, get_guidance_message

_PRIORITY_LABELS: dict[str, str] = {
    Priority.EMERGENCY.value: "Possible medical emergency",
    Priority.URGENT.value: "Urgent review recommended",
    Priority.PRIORITY.value: "Priority review recommended",
    Priority.STANDARD.value: "Standard consultation",
    Priority.LOW.value: "Low-priority consultation",
    Priority.UNDETERMINED.value: "Result pending review",
}

_UNAVAILABLE_STATUSES = frozenset({EvaluationStatus.FAILED.value, EvaluationStatus.REQUIRES_MANUAL_REVIEW.value})


class ScreeningQueryService:
    def __init__(
        self,
        evaluation_repo: EvaluationRepository,
        score_repo: ScoreResultRepository,
        rule_match_repo: RuleMatchRepository,
        outcome_repo: OutcomeRepository,
        flag_repo: FlagRepository,
        recommendation_repo: RecommendationRepository,
        provider_review_repo: ProviderReviewRepository,
    ) -> None:
        self._evaluations = evaluation_repo
        self._scores = score_repo
        self._rule_matches = rule_match_repo
        self._outcomes = outcome_repo
        self._flags = flag_repo
        self._recommendations = recommendation_repo
        self._provider_reviews = provider_review_repo

    async def get_evaluation(self, evaluation_id: uuid.UUID) -> ScreeningEvaluation:
        evaluation = await self._evaluations.get_by_id(evaluation_id)
        if evaluation is None:
            raise ScreeningError.for_code("SCREENING_EVALUATION_NOT_FOUND")
        return evaluation

    async def get_current_evaluation_by_snapshot(self, snapshot_id: uuid.UUID) -> ScreeningEvaluation:
        evaluation = await self._evaluations.get_current_by_snapshot(snapshot_id)
        if evaluation is None:
            raise ScreeningError.for_code("SCREENING_EVALUATION_NOT_FOUND")
        return evaluation

    async def get_evaluation_detail(self, evaluation_id: uuid.UUID):
        evaluation = await self.get_evaluation(evaluation_id)
        scores = await self._scores.list_for_evaluation(evaluation_id)
        rule_matches = await self._rule_matches.list_for_evaluation(evaluation_id)
        flags = await self._flags.list_for_evaluation(evaluation_id)
        recommendations = await self._recommendations.list_for_evaluation(evaluation_id)
        return evaluation, scores, rule_matches, flags, recommendations

    async def get_patient_facing_result(self, evaluation_id: uuid.UUID, requesting_user_id: uuid.UUID):
        evaluation = await self.get_evaluation(evaluation_id)
        # Patients may read only their own result (spec section 20) — a
        # NOT_FOUND rather than a 403 avoids confirming another patient's
        # evaluation even exists.
        if evaluation.patient_id != requesting_user_id:
            raise ScreeningError.for_code("SCREENING_RESULT_NOT_AVAILABLE")
        recommendations = await self._recommendations.list_for_evaluation(evaluation_id, audience="PATIENT")
        return evaluation, recommendations

    async def get_patient_facing_result_by_snapshot(self, snapshot_id: uuid.UUID, requesting_user_id: uuid.UUID):
        evaluation = await self.get_current_evaluation_by_snapshot(snapshot_id)
        if evaluation.patient_id != requesting_user_id:
            raise ScreeningError.for_code("SCREENING_RESULT_NOT_AVAILABLE")
        recommendations = await self._recommendations.list_for_evaluation(evaluation.id, audience="PATIENT")
        return evaluation, recommendations

    # --- Appointment integration (spec section 13) -------------------------

    async def get_screening_decision_for_appointment(self, appointment_id: uuid.UUID) -> dict[str, Any] | None:
        evaluation = await self._evaluations.get_current_by_appointment(appointment_id)
        if evaluation is None:
            return None
        review = await self._provider_reviews.get_for_evaluation(evaluation.id)
        review_completed = review is not None and review.status == "COMPLETED"
        priority = review.final_priority if review_completed and review.final_priority else evaluation.overall_priority
        booking = (
            review.booking_eligibility
            if review_completed and review.booking_eligibility
            else evaluation.booking_eligibility
        )
        return {"evaluation": evaluation, "review": review, "priority": priority, "bookingEligibility": booking}

    async def is_booking_allowed(self, appointment_id: uuid.UUID) -> bool:
        decision = await self.get_screening_decision_for_appointment(appointment_id)
        if decision is None:
            return True
        return decision["bookingEligibility"] == BookingEligibility.ALLOWED.value

    async def is_provider_review_complete(self, appointment_id: uuid.UUID) -> bool:
        evaluation = await self._evaluations.get_current_by_appointment(appointment_id)
        if evaluation is None or not evaluation.provider_review_required:
            return True
        review = await self._provider_reviews.get_for_evaluation(evaluation.id)
        return review is not None and review.status == "COMPLETED"

    async def get_screening_priority(self, appointment_id: uuid.UUID) -> str | None:
        decision = await self.get_screening_decision_for_appointment(appointment_id)
        return decision["priority"] if decision else None


def build_patient_result(evaluation: ScreeningEvaluation, recommendations) -> dict[str, Any]:
    if evaluation.status in _UNAVAILABLE_STATUSES:
        guidance = [
            {
                "code": "SCREENING_RESULT_UNAVAILABLE",
                "message": get_guidance_message("SCREENING_RESULT_UNAVAILABLE")["message"],
            }
        ]
        return {
            "evaluationId": evaluation.id,
            "status": evaluation.status,
            "priority": None,
            "label": None,
            "isDiagnosis": False,
            "guidance": guidance,
            "bookingEligibility": evaluation.booking_eligibility,
            "providerReviewRequired": evaluation.provider_review_required,
            "emergencyAcknowledgementRequired": evaluation.emergency_acknowledgement_required,
            "evaluatedAt": None,
            "disclaimer": None,
        }

    guidance_items = []
    for rec in recommendations:
        approved = get_guidance_message(rec.message_template_code)
        guidance_items.append({"code": rec.recommendation_code, "message": approved["message"]})

    is_completed = evaluation.status == EvaluationStatus.COMPLETED.value
    return {
        "evaluationId": evaluation.id,
        "status": evaluation.status,
        "priority": evaluation.overall_priority if is_completed else None,
        "label": _PRIORITY_LABELS.get(evaluation.overall_priority, evaluation.overall_priority)
        if is_completed
        else None,
        "isDiagnosis": False,
        "guidance": guidance_items,
        "bookingEligibility": evaluation.booking_eligibility,
        "providerReviewRequired": evaluation.provider_review_required,
        "emergencyAcknowledgementRequired": evaluation.emergency_acknowledgement_required,
        "evaluatedAt": evaluation.completed_at,
        "disclaimer": EMERGENCY_SERVICE_DISCLAIMER if evaluation.overall_priority == Priority.EMERGENCY.value else None,
    }
