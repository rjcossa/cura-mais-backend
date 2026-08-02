"""Provider review workflow (spec section 11): queue, start, complete,
request-more-information. The automated outcome is never mutated in
place — a completed review adds new `ScreeningOutcome` rows with
`source_type=PROVIDER_REVIEW` alongside the original
`AUTOMATED_RULE`-sourced ones (spec 11.4: "Automated outcome remains
immutable... final clinical-review outcome is stored separately").
"""

from __future__ import annotations

import datetime
import uuid

from app.modules.screening.domain.enums import (
    PRIORITY_ORDER,
    PROVIDER_REVIEW_OVERRIDE_DECISIONS,
    BookingEligibility,
    OutcomeSourceType,
    OutcomeType,
    Priority,
    ProviderReviewDecision,
    ProviderReviewStatus,
)
from app.modules.screening.domain.events import ScreeningEvent, ScreeningNotification
from app.modules.screening.domain.exceptions import ScreeningError
from app.modules.screening.domain.models import (
    ScreeningEvaluation,
    ScreeningOutcome,
    ScreeningProviderReview,
    ScreeningProviderReviewHistory,
)
from app.modules.screening.domain.repositories import (
    EvaluationRepository,
    OutboxRepository,
    OutcomeRepository,
    ProviderReviewHistoryRepository,
    ProviderReviewRepository,
)
from app.modules.screening.infrastructure.responses_adapter import ResponseSnapshotPort

_VALID_DECISIONS = frozenset(d.value for d in ProviderReviewDecision)


class ProviderReviewService:
    def __init__(
        self,
        review_repo: ProviderReviewRepository,
        review_history_repo: ProviderReviewHistoryRepository,
        evaluation_repo: EvaluationRepository,
        outcome_repo: OutcomeRepository,
        outbox_repo: OutboxRepository,
        responses: ResponseSnapshotPort,
    ) -> None:
        self._reviews = review_repo
        self._history = review_history_repo
        self._evaluations = evaluation_repo
        self._outcomes = outcome_repo
        self._outbox = outbox_repo
        self._responses = responses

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
        return await self._reviews.list_queue(
            provider_id,
            status=status,
            priority=priority,
            appointment_id=appointment_id,
            due_before=due_before,
            page=page,
            size=size,
        )

    async def get_review(
        self, review_id: uuid.UUID, provider_id: uuid.UUID
    ) -> tuple[ScreeningProviderReview, ScreeningEvaluation]:
        review = await self._reviews.get_by_id(review_id)
        if review is None:
            raise ScreeningError.for_code("SCREENING_PROVIDER_REVIEW_NOT_FOUND")
        if review.provider_id != provider_id:
            raise ScreeningError.for_code("SCREENING_PROVIDER_REVIEW_NOT_AUTHORISED")
        evaluation = await self._evaluations.get_by_id(review.evaluation_id)
        if evaluation is None:
            raise ScreeningError.for_code("SCREENING_EVALUATION_NOT_FOUND")
        return review, evaluation

    async def start_review(
        self, review_id: uuid.UUID, provider_id: uuid.UUID, reviewer_user_id: uuid.UUID
    ) -> ScreeningProviderReview:
        review = await self._reviews.get_by_id_for_update(review_id)
        if review is None:
            raise ScreeningError.for_code("SCREENING_PROVIDER_REVIEW_NOT_FOUND")
        if review.provider_id != provider_id:
            raise ScreeningError.for_code("SCREENING_PROVIDER_REVIEW_NOT_AUTHORISED")
        if review.status == ProviderReviewStatus.COMPLETED.value:
            raise ScreeningError.for_code("SCREENING_PROVIDER_REVIEW_ALREADY_COMPLETED")
        if review.status == ProviderReviewStatus.PENDING.value:
            review.status = ProviderReviewStatus.IN_PROGRESS.value
            review.started_at = datetime.datetime.now(datetime.UTC)
            review.assigned_reviewer_user_id = reviewer_user_id
            await self._history.add(
                ScreeningProviderReviewHistory(review_id=review.id, action="STARTED", actor_user_id=reviewer_user_id)
            )
            await self._outbox.enqueue(
                ScreeningEvent.PROVIDER_REVIEW_STARTED,
                {"reviewId": str(review.id), "evaluationId": str(review.evaluation_id)},
                aggregate_id=review.evaluation_id,
            )
        return review

    async def complete_review(
        self,
        review_id: uuid.UUID,
        provider_id: uuid.UUID,
        reviewer_user_id: uuid.UUID,
        *,
        decision: str,
        final_priority: str | None,
        booking_eligibility: str | None,
        comments: str | None,
        patient_message_code: str | None,
        expected_version: int,
        has_elevated_permission: bool,
    ) -> ScreeningProviderReview:
        review = await self._reviews.get_by_id_for_update(review_id)
        if review is None:
            raise ScreeningError.for_code("SCREENING_PROVIDER_REVIEW_NOT_FOUND")
        if review.provider_id != provider_id:
            raise ScreeningError.for_code("SCREENING_PROVIDER_REVIEW_NOT_AUTHORISED")
        if review.status == ProviderReviewStatus.COMPLETED.value:
            raise ScreeningError.for_code("SCREENING_PROVIDER_REVIEW_ALREADY_COMPLETED")
        if review.version != expected_version:
            raise ScreeningError.for_code("SCREENING_VERSION_CONFLICT")
        if decision not in _VALID_DECISIONS:
            raise ScreeningError.for_code("SCREENING_PROVIDER_REVIEW_DECISION_INVALID")
        if decision in PROVIDER_REVIEW_OVERRIDE_DECISIONS and not comments:
            raise ScreeningError.for_code(
                "SCREENING_PROVIDER_REVIEW_DECISION_INVALID", "Comments are mandatory for this decision."
            )

        evaluation = await self._evaluations.get_by_id_for_update(review.evaluation_id)
        if evaluation is None:
            raise ScreeningError.for_code("SCREENING_EVALUATION_NOT_FOUND")

        is_downgrade = decision == ProviderReviewDecision.DOWNGRADE_PRIORITY.value or (
            final_priority is not None
            and final_priority in PRIORITY_ORDER
            and PRIORITY_ORDER.index(final_priority) > PRIORITY_ORDER.index(evaluation.overall_priority)
        )
        if evaluation.overall_priority == Priority.EMERGENCY.value and is_downgrade and not has_elevated_permission:
            raise ScreeningError.for_code("SCREENING_PRIORITY_DOWNGRADE_NOT_AUTHORISED")

        resolved_priority = final_priority or evaluation.overall_priority
        resolved_booking = booking_eligibility
        if resolved_booking is None:
            if decision == ProviderReviewDecision.ALLOW_BOOKING.value:
                resolved_booking = BookingEligibility.ALLOWED.value
            elif decision == ProviderReviewDecision.BLOCK_BOOKING.value:
                resolved_booking = BookingEligibility.BLOCKED.value
            else:
                resolved_booking = evaluation.booking_eligibility

        previous_values = {"status": review.status, "decision": review.decision}
        review.status = ProviderReviewStatus.COMPLETED.value
        review.completed_at = datetime.datetime.now(datetime.UTC)
        review.decision = decision
        review.final_priority = resolved_priority
        review.booking_eligibility = resolved_booking
        review.comments = comments
        review.patient_message_code = patient_message_code
        if review.assigned_reviewer_user_id is None:
            review.assigned_reviewer_user_id = reviewer_user_id

        await self._history.add(
            ScreeningProviderReviewHistory(
                review_id=review.id,
                action="COMPLETED",
                actor_user_id=reviewer_user_id,
                previous_values=previous_values,
                new_values={
                    "decision": decision,
                    "finalPriority": resolved_priority,
                    "bookingEligibility": resolved_booking,
                },
                reason=comments,
            )
        )

        await self._outcomes.add(
            ScreeningOutcome(
                evaluation_id=evaluation.id,
                outcome_type=OutcomeType.TRIAGE_PRIORITY.value,
                outcome_code=resolved_priority,
                outcome_value={"priority": resolved_priority, "decision": decision},
                source_type=OutcomeSourceType.PROVIDER_REVIEW.value,
                source_reference=str(review.id),
            )
        )
        await self._outcomes.add(
            ScreeningOutcome(
                evaluation_id=evaluation.id,
                outcome_type=OutcomeType.BOOKING_ELIGIBILITY.value,
                outcome_code=resolved_booking,
                outcome_value={"bookingEligibility": resolved_booking, "decision": decision},
                source_type=OutcomeSourceType.PROVIDER_REVIEW.value,
                source_reference=str(review.id),
            )
        )

        await self._outbox.enqueue(
            ScreeningEvent.PROVIDER_REVIEW_COMPLETED,
            {
                "reviewId": str(review.id),
                "evaluationId": str(evaluation.id),
                "decision": decision,
                "finalPriority": resolved_priority,
                "notificationCommand": ScreeningNotification.PROVIDER_REVIEW_COMPLETED,
                "channel": "EMAIL",
                "recipientUserId": str(evaluation.patient_id),
            },
            aggregate_id=evaluation.id,
        )
        if resolved_priority != evaluation.overall_priority:
            await self._outbox.enqueue(
                ScreeningEvent.PRIORITY_OVERRIDDEN,
                {
                    "evaluationId": str(evaluation.id),
                    "automatedPriority": evaluation.overall_priority,
                    "finalPriority": resolved_priority,
                },
                aggregate_id=evaluation.id,
            )
        if resolved_booking == BookingEligibility.ALLOWED.value:
            await self._outbox.enqueue(
                ScreeningEvent.BOOKING_ALLOWED,
                {
                    "evaluationId": str(evaluation.id),
                    "appointmentId": str(evaluation.appointment_id) if evaluation.appointment_id else None,
                },
                aggregate_id=evaluation.id,
            )
        elif resolved_booking == BookingEligibility.BLOCKED.value:
            await self._outbox.enqueue(
                ScreeningEvent.BOOKING_BLOCKED,
                {
                    "evaluationId": str(evaluation.id),
                    "appointmentId": str(evaluation.appointment_id) if evaluation.appointment_id else None,
                },
                aggregate_id=evaluation.id,
            )

        return review

    async def request_more_information(
        self,
        review_id: uuid.UUID,
        provider_id: uuid.UUID,
        reviewer_user_id: uuid.UUID,
        *,
        comments: str,
        follow_up_template_code: str,
        expected_version: int,
    ) -> ScreeningProviderReview:
        review = await self._reviews.get_by_id_for_update(review_id)
        if review is None:
            raise ScreeningError.for_code("SCREENING_PROVIDER_REVIEW_NOT_FOUND")
        if review.provider_id != provider_id:
            raise ScreeningError.for_code("SCREENING_PROVIDER_REVIEW_NOT_AUTHORISED")
        if review.status == ProviderReviewStatus.COMPLETED.value:
            raise ScreeningError.for_code("SCREENING_PROVIDER_REVIEW_ALREADY_COMPLETED")
        if review.version != expected_version:
            raise ScreeningError.for_code("SCREENING_VERSION_CONFLICT")

        evaluation = await self._evaluations.get_by_id(review.evaluation_id)
        if evaluation is None:
            raise ScreeningError.for_code("SCREENING_EVALUATION_NOT_FOUND")

        review.status = ProviderReviewStatus.COMPLETED.value
        review.completed_at = datetime.datetime.now(datetime.UTC)
        review.decision = ProviderReviewDecision.REQUEST_MORE_INFORMATION.value
        review.comments = comments
        if review.assigned_reviewer_user_id is None:
            review.assigned_reviewer_user_id = reviewer_user_id

        await self._history.add(
            ScreeningProviderReviewHistory(
                review_id=review.id,
                action="REQUESTED_MORE_INFORMATION",
                actor_user_id=reviewer_user_id,
                reason=comments,
            )
        )

        assignment = await self._responses.create_follow_up_assignment(
            patient_id=evaluation.patient_id, template_code=follow_up_template_code, reason=comments
        )

        await self._outbox.enqueue(
            ScreeningEvent.FOLLOW_UP_REQUESTED,
            {
                "evaluationId": str(evaluation.id),
                "reviewId": str(review.id),
                "assignmentId": str(assignment.assignment_id),
                "notificationCommand": ScreeningNotification.FOLLOW_UP_REQUIRED,
                "channel": "EMAIL",
                "recipientUserId": str(evaluation.patient_id),
            },
            aggregate_id=evaluation.id,
        )

        return review
