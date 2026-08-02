"""Provider screening-review API (spec section 11 —
`ProviderScreeningReviewController`).
"""

from __future__ import annotations

import datetime
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.core.envelope import ErrorEnvelope, success
from app.core.exceptions import PermissionDeniedError
from app.modules.identity.domain.enums import PermissionCode
from app.modules.screening.api.deps import (
    CurrentAuth,
    CurrentProviderId,
    DbSession,
    flush_and_refresh,
    get_provider_review_service,
    get_query_service,
)
from app.modules.screening.application.provider_review_service import ProviderReviewService
from app.modules.screening.application.query_service import ScreeningQueryService
from app.modules.screening.application.schemas import (
    CompleteReviewRequest,
    FlagOut,
    ProviderReviewDetailOut,
    ProviderReviewQueueItemOut,
    ProviderReviewQueueOut,
    RequestMoreInformationRequest,
    RuleMatchOut,
    ScoreResultOut,
    StartReviewRequest,
)

router = APIRouter(
    prefix="/providers/me/screening-reviews",
    tags=["Screening — Provider Review"],
    responses={401: {"model": ErrorEnvelope}, 403: {"model": ErrorEnvelope}},
)


def _require(auth: CurrentAuth, code: str) -> None:
    if code not in auth.claims.permissions:
        raise PermissionDeniedError()


@router.get("", summary="List my screening review queue")
async def list_queue(
    auth: CurrentAuth,
    provider_id: CurrentProviderId,
    service: Annotated[ProviderReviewService, Depends(get_provider_review_service)],
    query_service: Annotated[ScreeningQueryService, Depends(get_query_service)],
    status: str | None = Query(default=None),
    priority: str | None = Query(default=None),
    appointment_id: uuid.UUID | None = Query(default=None, alias="appointmentId"),
    due_before: datetime.datetime | None = Query(default=None, alias="dueBefore"),
    page: int = Query(default=0, ge=0),
    size: int = Query(default=20, ge=1, le=100),
):
    _require(auth, PermissionCode.SCREENING_REVIEW_QUEUE_READ_SELF.value)
    rows, total = await service.list_queue(
        provider_id,
        status=status,
        priority=priority,
        appointment_id=appointment_id,
        due_before=due_before,
        page=page,
        size=size,
    )
    items = []
    for r in rows:
        evaluation = await query_service.get_evaluation(r.evaluation_id)
        items.append(
            ProviderReviewQueueItemOut(
                id=r.id,
                evaluation_id=r.evaluation_id,
                status=r.status,
                priority=evaluation.overall_priority,
                due_at=r.due_at,
                appointment_id=evaluation.appointment_id,
                created_at=r.created_at,
            )
        )
    out = ProviderReviewQueueOut(items=items, total=total, page=page, size=size)
    return success(out.model_dump(by_alias=True, mode="json"))


async def _build_detail(review, evaluation, query_service: ScreeningQueryService) -> ProviderReviewDetailOut:
    _, scores, rule_matches, flags, _ = await query_service.get_evaluation_detail(evaluation.id)

    return ProviderReviewDetailOut(
        id=review.id,
        evaluation_id=review.evaluation_id,
        status=review.status,
        provider_id=review.provider_id,
        priority=evaluation.overall_priority,
        due_at=review.due_at,
        started_at=review.started_at,
        completed_at=review.completed_at,
        decision=review.decision,
        final_priority=review.final_priority,
        booking_eligibility=review.booking_eligibility,
        comments=review.comments,
        patient_message_code=review.patient_message_code,
        appointment_id=evaluation.appointment_id,
        patient_summary={"patientId": str(evaluation.patient_id)},
        scores=[
            ScoreResultOut(
                **{
                    "dimension_code": s.dimension_code,
                    "raw_score": s.raw_score,
                    "normalised_score": s.normalised_score,
                    "minimum_score": s.minimum_score,
                    "maximum_score": s.maximum_score,
                    "contribution_details": s.contribution_details,
                    "calculation_version": s.calculation_version,
                }
            )
            for s in scores
        ],
        rule_matches=[
            RuleMatchOut(
                **{
                    "rule_code": m.rule_code,
                    "rule_category": m.rule_category,
                    "evaluation_order": m.evaluation_order,
                    "matched": m.matched,
                    "matched_conditions": m.matched_conditions,
                    "applied_actions": m.applied_actions,
                }
            )
            for m in rule_matches
        ],
        flags=[
            FlagOut(
                **{
                    "id": f.id,
                    "flag_code": f.flag_code,
                    "severity": f.severity,
                    "status": f.status,
                    "source_rule_code": f.source_rule_code,
                }
            )
            for f in flags
        ],
        automated_outcome={
            "priority": evaluation.overall_priority,
            "bookingEligibility": evaluation.booking_eligibility,
        },
        version=review.version,
    )


@router.get("/{review_id}", summary="Get screening review detail")
async def get_review(
    review_id: uuid.UUID,
    auth: CurrentAuth,
    provider_id: CurrentProviderId,
    review_service: Annotated[ProviderReviewService, Depends(get_provider_review_service)],
    query_service: Annotated[ScreeningQueryService, Depends(get_query_service)],
):
    _require(auth, PermissionCode.SCREENING_REVIEW_READ_SELF.value)
    review, evaluation = await review_service.get_review(review_id, provider_id)
    out = await _build_detail(review, evaluation, query_service)
    return success(out.model_dump(by_alias=True, mode="json"))


@router.post("/{review_id}/start", summary="Start a screening review")
async def start_review(
    review_id: uuid.UUID,
    body: StartReviewRequest,
    auth: CurrentAuth,
    provider_id: CurrentProviderId,
    db: DbSession,
    service: Annotated[ProviderReviewService, Depends(get_provider_review_service)],
):
    _require(auth, PermissionCode.SCREENING_REVIEW_START_SELF.value)
    review = await service.start_review(review_id, provider_id, auth.user.id)
    await flush_and_refresh(db, review)
    return success({"id": str(review.id), "status": review.status, "version": review.version})


@router.post("/{review_id}/complete", summary="Complete a screening review")
async def complete_review(
    review_id: uuid.UUID,
    body: CompleteReviewRequest,
    auth: CurrentAuth,
    provider_id: CurrentProviderId,
    db: DbSession,
    service: Annotated[ProviderReviewService, Depends(get_provider_review_service)],
):
    _require(auth, PermissionCode.SCREENING_REVIEW_COMPLETE_SELF.value)
    has_elevated_permission = PermissionCode.SCREENING_PRIORITY_OVERRIDE.value in auth.claims.permissions
    review = await service.complete_review(
        review_id,
        provider_id,
        auth.user.id,
        decision=body.decision,
        final_priority=body.final_priority,
        booking_eligibility=body.booking_eligibility,
        comments=body.comments,
        patient_message_code=body.patient_message_code,
        expected_version=body.version,
        has_elevated_permission=has_elevated_permission,
    )
    await flush_and_refresh(db, review)
    return success(
        {
            "id": str(review.id),
            "status": review.status,
            "decision": review.decision,
            "finalPriority": review.final_priority,
            "bookingEligibility": review.booking_eligibility,
            "version": review.version,
        }
    )


@router.post("/{review_id}/request-information", summary="Request more information before completing a review")
async def request_more_information(
    review_id: uuid.UUID,
    body: RequestMoreInformationRequest,
    auth: CurrentAuth,
    provider_id: CurrentProviderId,
    db: DbSession,
    service: Annotated[ProviderReviewService, Depends(get_provider_review_service)],
):
    _require(auth, PermissionCode.SCREENING_REVIEW_COMPLETE_SELF.value)
    review = await service.request_more_information(
        review_id,
        provider_id,
        auth.user.id,
        comments=body.comments,
        follow_up_template_code=body.follow_up_template_code,
        expected_version=body.version,
    )
    await flush_and_refresh(db, review)
    return success(
        {"id": str(review.id), "status": review.status, "decision": review.decision, "version": review.version}
    )
