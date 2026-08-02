"""Evaluation orchestration (spec sections 6, 7, 22.1, 22.3) — the command
service that consumes `ScreeningResponseSubmitted`, runs the pure
scoring/rule engine (`domain/engine.py`), and persists a fully
explainable, policy-controlled outcome.

Fail-safe on every structural problem (spec section 4 principles 5-6:
"must fail safely... a failed evaluation must not be treated as low
risk") — `_fail` always sets `overall_priority=UNDETERMINED` and a
configurably restrictive `booking_eligibility`, never a default/low-risk
outcome. No notification/appointment/consultation API call happens here
(spec section 22.1) — only outbox rows are written; delivery happens
outside this transaction in `outbox_dispatcher.py`.
"""

from __future__ import annotations

import datetime
import uuid

from app.core.config import Settings
from app.modules.screening.domain.engine import (
    RuleEngineError,
    RuleEvalContext,
    calculate_scores,
    evaluate_rules,
    resolve_outcome,
)
from app.modules.screening.domain.enums import (
    RETRYABLE_EVALUATION_STATUSES,
    BookingEligibility,
    EvaluationStatus,
    OutcomeSourceType,
    OutcomeType,
    Priority,
)
from app.modules.screening.domain.events import ScreeningEvent, ScreeningNotification
from app.modules.screening.domain.exceptions import ScreeningError
from app.modules.screening.domain.models import (
    ScreeningEvaluation,
    ScreeningEvaluationStatusHistory,
    ScreeningFlag,
    ScreeningOutcome,
    ScreeningProviderReview,
    ScreeningRecommendation,
    ScreeningRuleMatch,
    ScreeningScoreResult,
)
from app.modules.screening.domain.repositories import (
    EvaluationRepository,
    FlagRepository,
    OutboxRepository,
    OutcomeRepository,
    ProcessedEventRepository,
    ProviderReviewRepository,
    RecommendationRepository,
    RuleMatchRepository,
    ScoreResultRepository,
    StatusHistoryRepository,
)
from app.modules.screening.infrastructure.definitions_adapter import DefinitionPort
from app.modules.screening.infrastructure.identity_adapter import IdentityPort
from app.modules.screening.infrastructure.responses_adapter import ResponseSnapshotPort

_UNKNOWN_ENGINE_VERSION = "UNKNOWN"


class EvaluationService:
    def __init__(
        self,
        evaluation_repo: EvaluationRepository,
        score_repo: ScoreResultRepository,
        rule_match_repo: RuleMatchRepository,
        outcome_repo: OutcomeRepository,
        flag_repo: FlagRepository,
        recommendation_repo: RecommendationRepository,
        provider_review_repo: ProviderReviewRepository,
        status_history_repo: StatusHistoryRepository,
        processed_event_repo: ProcessedEventRepository,
        outbox_repo: OutboxRepository,
        definitions: DefinitionPort,
        responses: ResponseSnapshotPort,
        identity: IdentityPort,
        settings: Settings,
    ) -> None:
        self._evaluations = evaluation_repo
        self._scores = score_repo
        self._rule_matches = rule_match_repo
        self._outcomes = outcome_repo
        self._flags = flag_repo
        self._recommendations = recommendation_repo
        self._provider_reviews = provider_review_repo
        self._status_history = status_history_repo
        self._processed_events = processed_event_repo
        self._outbox = outbox_repo
        self._definitions = definitions
        self._responses = responses
        self._identity = identity
        self._settings = settings

    async def evaluate_response(
        self,
        *,
        event_id: uuid.UUID,
        response_snapshot_id: uuid.UUID,
        template_version_id: uuid.UUID,
        patient_id: uuid.UUID,
        dependant_id: uuid.UUID | None = None,
        provider_id: uuid.UUID | None = None,
        service_id: uuid.UUID | None = None,
        appointment_id: uuid.UUID | None = None,
    ) -> ScreeningEvaluation:
        """Spec section 6: idempotent by both event ID and response
        snapshot ID. A duplicate delivery of the same event, or a second
        event for a snapshot that already has a current evaluation,
        returns the existing evaluation rather than evaluating twice.
        """
        if await self._processed_events.has_processed(event_id):
            existing = await self._evaluations.get_current_by_snapshot(response_snapshot_id)
            if existing is not None:
                return existing

        existing_current = await self._evaluations.get_current_by_snapshot_for_update(response_snapshot_id)
        if existing_current is not None:
            await self._processed_events.mark_processed(event_id, "ScreeningResponseSubmitted")
            return existing_current

        evaluation = ScreeningEvaluation(
            response_snapshot_id=response_snapshot_id,
            template_version_id=template_version_id,
            patient_id=patient_id,
            dependant_id=dependant_id,
            provider_id=provider_id,
            service_id=service_id,
            appointment_id=appointment_id,
            status=EvaluationStatus.PENDING.value,
            evaluation_engine_version=_UNKNOWN_ENGINE_VERSION,
            definition_checksum="",
            current=True,
        )
        await self._evaluations.add(evaluation)
        await self._record_status(evaluation, previous=None, new=EvaluationStatus.PENDING.value)

        await self._run_pipeline(evaluation)

        await self._processed_events.mark_processed(event_id, "ScreeningResponseSubmitted")
        return evaluation

    async def retry_failed_evaluation(self, evaluation_id: uuid.UUID) -> ScreeningEvaluation:
        """Spec sections 12.2, 22.3 — only `FAILED`/`REQUIRES_MANUAL_REVIEW`
        evaluations may be retried; a `COMPLETED` one requires explicit
        re-evaluation authority this endpoint doesn't grant (spec 23.10
        "Re-evaluate completed result without authority -> rejection").
        Marks the old evaluation `SUPERSEDED` and creates a brand new
        evaluation row rather than overwriting anything in place.
        """
        old = await self._evaluations.get_by_id_for_update(evaluation_id)
        if old is None:
            raise ScreeningError.for_code("SCREENING_EVALUATION_NOT_FOUND")
        if old.status not in RETRYABLE_EVALUATION_STATUSES:
            raise ScreeningError.for_code("SCREENING_REEVALUATION_NOT_ALLOWED")

        previous_status = old.status
        old.current = False
        old.status = EvaluationStatus.SUPERSEDED.value
        await self._record_status(
            old, previous=previous_status, new=EvaluationStatus.SUPERSEDED.value, reason_code="RETRY"
        )

        new_evaluation = ScreeningEvaluation(
            response_snapshot_id=old.response_snapshot_id,
            template_version_id=old.template_version_id,
            patient_id=old.patient_id,
            dependant_id=old.dependant_id,
            provider_id=old.provider_id,
            service_id=old.service_id,
            appointment_id=old.appointment_id,
            status=EvaluationStatus.PENDING.value,
            evaluation_engine_version=_UNKNOWN_ENGINE_VERSION,
            definition_checksum="",
            supersedes_evaluation_id=old.id,
            current=True,
        )
        await self._evaluations.add(new_evaluation)
        await self._record_status(
            new_evaluation, previous=None, new=EvaluationStatus.PENDING.value, reason_code="RETRY"
        )

        await self._run_pipeline(new_evaluation)
        return new_evaluation

    async def _run_pipeline(self, evaluation: ScreeningEvaluation) -> None:
        now = datetime.datetime.now(datetime.UTC)
        evaluation.status = EvaluationStatus.PROCESSING.value
        evaluation.started_at = now
        await self._record_status(
            evaluation, previous=EvaluationStatus.PENDING.value, new=EvaluationStatus.PROCESSING.value
        )
        await self._outbox.enqueue(
            ScreeningEvent.EVALUATION_STARTED,
            {"evaluationId": str(evaluation.id), "patientId": str(evaluation.patient_id)},
            aggregate_id=evaluation.id,
        )

        snapshot = await self._responses.get_response_snapshot(evaluation.response_snapshot_id)
        if snapshot is None:
            await self._fail(
                evaluation,
                status=EvaluationStatus.FAILED.value,
                code="SCREENING_SNAPSHOT_NOT_FOUND",
                message="The response snapshot could not be loaded.",
            )
            return

        definition = await self._definitions.get_evaluation_definition(evaluation.template_version_id)
        if definition is None:
            await self._fail(
                evaluation,
                status=EvaluationStatus.FAILED.value,
                code="SCREENING_DEFINITION_NOT_FOUND",
                message="No published evaluation definition was found for this template version.",
            )
            return

        if (
            snapshot.expected_definition_checksum is not None
            and snapshot.expected_definition_checksum != definition.checksum
        ):
            await self._fail(
                evaluation,
                status=EvaluationStatus.FAILED.value,
                code="SCREENING_EVALUATION_DEFINITION_MISMATCH",
                message="The evaluation definition has changed since this response was submitted.",
            )
            return

        evaluation.evaluation_engine_version = definition.engine_version
        evaluation.definition_checksum = definition.checksum

        if not isinstance(snapshot.answers, dict) or not snapshot.answers:
            await self._fail(
                evaluation,
                status=EvaluationStatus.REQUIRES_MANUAL_REVIEW.value,
                code="SCREENING_EVALUATION_RULE_INVALID",
                message="The response snapshot has no usable answers.",
            )
            return

        patient_context = await self._identity.get_patient_context(evaluation.patient_id)
        assignment_context = {
            "providerId": str(evaluation.provider_id) if evaluation.provider_id else None,
            "serviceId": str(evaluation.service_id) if evaluation.service_id else None,
            "appointmentId": str(evaluation.appointment_id) if evaluation.appointment_id else None,
        }

        try:
            score_results = calculate_scores(
                list(definition.scoring_dimensions), snapshot.answers, calculation_version=definition.engine_version
            )
            scores_by_code = {
                s.dimension_code: (s.normalised_score if s.normalised_score is not None else s.raw_score)
                for s in score_results
            }
            ctx = RuleEvalContext(
                answers=snapshot.answers,
                scores=scores_by_code,
                patient_context=patient_context,
                assignment_context=assignment_context,
            )
            rule_matches = evaluate_rules(list(definition.rules), ctx)
            resolved = resolve_outcome(rule_matches, definition)
        except RuleEngineError as exc:
            await self._fail(
                evaluation,
                status=EvaluationStatus.REQUIRES_MANUAL_REVIEW.value,
                code=exc.reason_code,
                message=str(exc),
            )
            return

        for score in score_results:
            await self._scores.add(
                ScreeningScoreResult(
                    evaluation_id=evaluation.id,
                    dimension_code=score.dimension_code,
                    raw_score=score.raw_score,
                    normalised_score=score.normalised_score,
                    minimum_score=score.minimum_score,
                    maximum_score=score.maximum_score,
                    contribution_details=score.contribution_details,
                    calculation_version=score.calculation_version,
                )
            )
        for match in rule_matches:
            await self._rule_matches.add(
                ScreeningRuleMatch(
                    evaluation_id=evaluation.id,
                    rule_code=match.rule_code,
                    rule_category=match.rule_category,
                    evaluation_order=match.evaluation_order,
                    matched=match.matched,
                    matched_conditions=match.matched_conditions,
                    applied_actions=match.applied_actions,
                )
            )

        await self._outcomes.add(
            ScreeningOutcome(
                evaluation_id=evaluation.id,
                outcome_type=OutcomeType.TRIAGE_PRIORITY.value,
                outcome_code=resolved.priority,
                outcome_value={"priority": resolved.priority},
                source_type=OutcomeSourceType.AUTOMATED_RULE.value,
                source_reference=resolved.priority_source_rule_code,
            )
        )
        await self._outcomes.add(
            ScreeningOutcome(
                evaluation_id=evaluation.id,
                outcome_type=OutcomeType.BOOKING_ELIGIBILITY.value,
                outcome_code=resolved.booking_eligibility,
                outcome_value={"bookingEligibility": resolved.booking_eligibility},
                source_type=OutcomeSourceType.AUTOMATED_RULE.value,
                source_reference=resolved.booking_source_rule_code,
            )
        )
        if resolved.provider_review_required:
            await self._outcomes.add(
                ScreeningOutcome(
                    evaluation_id=evaluation.id,
                    outcome_type=OutcomeType.PROVIDER_REVIEW.value,
                    outcome_code="REQUIRED",
                    outcome_value={"required": True},
                    source_type=OutcomeSourceType.AUTOMATED_RULE.value,
                    source_reference=resolved.provider_review_source_rule_code,
                )
            )

        for flag in resolved.flags:
            await self._flags.add(
                ScreeningFlag(
                    evaluation_id=evaluation.id,
                    flag_code=flag.code,
                    severity=flag.severity,
                    source_rule_code=flag.source_rule_code,
                )
            )
        for rec in resolved.recommendations:
            await self._recommendations.add(
                ScreeningRecommendation(
                    evaluation_id=evaluation.id,
                    recommendation_code=rec.code,
                    audience=rec.audience,
                    message_template_code=rec.message_template_code,
                    priority=rec.priority,
                    source_rule_code=rec.source_rule_code,
                )
            )

        evaluation.overall_priority = resolved.priority
        evaluation.booking_eligibility = resolved.booking_eligibility
        evaluation.provider_review_required = resolved.provider_review_required
        evaluation.emergency_acknowledgement_required = resolved.emergency_acknowledgement_required
        evaluation.status = EvaluationStatus.COMPLETED.value
        evaluation.completed_at = datetime.datetime.now(datetime.UTC)
        await self._record_status(
            evaluation, previous=EvaluationStatus.PROCESSING.value, new=EvaluationStatus.COMPLETED.value
        )

        if resolved.provider_review_required and evaluation.provider_id is not None:
            due_at = evaluation.completed_at + datetime.timedelta(
                minutes=self._settings.screening_provider_review_due_minutes
            )
            review = ScreeningProviderReview(
                evaluation_id=evaluation.id, provider_id=evaluation.provider_id, status="PENDING", due_at=due_at
            )
            await self._provider_reviews.add(review)
            await self._outbox.enqueue(
                ScreeningEvent.PROVIDER_REVIEW_REQUIRED,
                {
                    "evaluationId": str(evaluation.id),
                    "reviewId": str(review.id),
                    "providerId": str(evaluation.provider_id),
                    "priority": resolved.priority,
                    "notificationCommand": ScreeningNotification.URGENT_PROVIDER_REVIEW
                    if resolved.priority in (Priority.EMERGENCY.value, Priority.URGENT.value)
                    else None,
                    "channel": "EMAIL",
                    "recipientUserId": None,
                },
                aggregate_id=evaluation.id,
            )

        await self._outbox.enqueue(
            ScreeningEvent.EVALUATION_COMPLETED,
            {
                "evaluationId": str(evaluation.id),
                "patientId": str(evaluation.patient_id),
                "priority": resolved.priority,
                "bookingEligibility": resolved.booking_eligibility,
            },
            aggregate_id=evaluation.id,
        )

        if resolved.priority == Priority.EMERGENCY.value:
            await self._outbox.enqueue(
                ScreeningEvent.EMERGENCY_DETECTED,
                {
                    "evaluationId": str(evaluation.id),
                    "patientId": str(evaluation.patient_id),
                    "appointmentId": str(evaluation.appointment_id) if evaluation.appointment_id else None,
                    "providerId": str(evaluation.provider_id) if evaluation.provider_id else None,
                    "priority": resolved.priority,
                    "guidanceCode": "SEEK_EMERGENCY_HELP",
                    "notificationCommand": ScreeningNotification.EMERGENCY_RESULT_AVAILABLE,
                    "channel": "EMAIL",
                    "recipientUserId": str(evaluation.patient_id),
                },
                aggregate_id=evaluation.id,
            )
        elif resolved.priority == Priority.URGENT.value:
            await self._outbox.enqueue(
                ScreeningEvent.URGENT_OUTCOME_DETECTED,
                {
                    "evaluationId": str(evaluation.id),
                    "patientId": str(evaluation.patient_id),
                    "priority": resolved.priority,
                },
                aggregate_id=evaluation.id,
            )

        if resolved.booking_eligibility == BookingEligibility.ALLOWED.value:
            await self._outbox.enqueue(
                ScreeningEvent.BOOKING_ALLOWED,
                {
                    "evaluationId": str(evaluation.id),
                    "appointmentId": str(evaluation.appointment_id) if evaluation.appointment_id else None,
                },
                aggregate_id=evaluation.id,
            )
        elif resolved.booking_eligibility == BookingEligibility.BLOCKED.value:
            await self._outbox.enqueue(
                ScreeningEvent.BOOKING_BLOCKED,
                {
                    "evaluationId": str(evaluation.id),
                    "appointmentId": str(evaluation.appointment_id) if evaluation.appointment_id else None,
                },
                aggregate_id=evaluation.id,
            )

    async def _fail(self, evaluation: ScreeningEvaluation, *, status: str, code: str, message: str) -> None:
        previous = evaluation.status
        evaluation.status = status
        evaluation.overall_priority = Priority.UNDETERMINED.value
        evaluation.booking_eligibility = self._settings.screening_failsafe_booking_eligibility
        evaluation.failure_code = code
        evaluation.failure_message = message
        evaluation.failed_at = datetime.datetime.now(datetime.UTC)
        await self._record_status(evaluation, previous=previous, new=status, reason_code=code, comments=message)
        await self._outbox.enqueue(
            ScreeningEvent.EVALUATION_FAILED,
            {
                "evaluationId": str(evaluation.id),
                "patientId": str(evaluation.patient_id),
                "failureCode": code,
                "notificationCommand": ScreeningNotification.EVALUATION_FAILURE_OPS_ALERT,
            },
            aggregate_id=evaluation.id,
        )

    async def _record_status(
        self,
        evaluation: ScreeningEvaluation,
        *,
        previous: str | None,
        new: str,
        reason_code: str | None = None,
        comments: str | None = None,
    ) -> None:
        await self._status_history.add(
            ScreeningEvaluationStatusHistory(
                evaluation_id=evaluation.id,
                previous_status=previous,
                new_status=new,
                reason_code=reason_code,
                comments=comments,
            )
        )
