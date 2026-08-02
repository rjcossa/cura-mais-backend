"""Back-office screening evaluation administration (spec section 12 —
`BackOfficeScreeningEvaluationController`).

`POST .../definitions` and `POST .../simulate-response-submitted` are not
in the spec's own endpoint list — they exist only because Agent 1
(definition authoring) and Agent 2 (response capture) don't exist in this
codebase yet (spec section 3.3 excludes both from this agent). They
stand in for "Agent 1 published a definition" and "Agent 2 delivered a
`ScreeningResponseSubmitted` event" respectively, the same role
Appointments' own back-office "simulate payment/consultation event"
endpoints play for its missing Payments/Consultation modules.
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
    DbSession,
    flush_and_refresh,
    get_backoffice_service,
    get_query_service,
)
from app.modules.screening.application.backoffice_service import BackOfficeService
from app.modules.screening.application.query_service import ScreeningQueryService
from app.modules.screening.application.schemas import (
    EscalateEvaluationRequest,
    EvaluationDetailOut,
    EvaluationSearchOut,
    EvaluationSummaryOut,
    FlagOut,
    RecommendationOut,
    RegisterDefinitionRequest,
    RetryEvaluationRequest,
    RuleMatchOut,
    ScoreResultOut,
    SimulateResponseSubmittedRequest,
)
from app.modules.screening.domain.definitions import (
    EvaluationDefinition,
    EvaluationRule,
    RuleAction,
    RuleCondition,
    RuleConditionGroup,
    ScoringContribution,
    ScoringDimension,
)
from app.modules.screening.infrastructure.definitions_adapter import get_definitions_adapter
from app.modules.screening.infrastructure.guidance import get_guidance_message

router = APIRouter(
    prefix="/back-office/screening-evaluations",
    tags=["Screening — Back Office"],
    responses={401: {"model": ErrorEnvelope}, 403: {"model": ErrorEnvelope}},
)


def _require(auth: CurrentAuth, code: str) -> None:
    if code not in auth.claims.permissions:
        raise PermissionDeniedError()


def _to_domain_condition(node) -> RuleCondition | RuleConditionGroup:
    if hasattr(node, "conditions"):
        return RuleConditionGroup(
            operator=node.operator, conditions=tuple(_to_domain_condition(c) for c in node.conditions)
        )
    return RuleCondition(
        source_type=node.source_type,
        reference=node.reference,
        operator=node.operator,
        value=node.value,
        value_type=node.value_type,
    )


@router.post("/definitions", summary="Register a published evaluation definition (Agent 1 stand-in)")
async def register_definition(body: RegisterDefinitionRequest, auth: CurrentAuth):
    _require(auth, PermissionCode.SCREENING_EVALUATION_RETRY.value)
    definition = EvaluationDefinition(
        version_id=body.version_id,
        checksum=body.checksum,
        engine_version=body.engine_version,
        scoring_dimensions=tuple(
            ScoringDimension(
                code=d.code,
                aggregation=d.aggregation,
                contributions=tuple(
                    ScoringContribution(question_code=c.question_code, match_value=c.match_value, points=c.points)
                    for c in d.contributions
                ),
                default_score=d.default_score,
                min_score=d.min_score,
                max_score=d.max_score,
            )
            for d in body.scoring_dimensions
        ),
        rules=tuple(
            EvaluationRule(
                code=r.code,
                category=r.category,
                priority=r.priority,
                condition=_to_domain_condition(r.condition),
                actions=tuple(RuleAction(action_type=a.action_type, parameters=a.parameters) for a in r.actions),
                stop_on_match=r.stop_on_match,
            )
            for r in body.rules
        ),
        default_priority=body.default_priority,
        default_booking_eligibility=body.default_booking_eligibility,
    )
    get_definitions_adapter().register_definition(definition)
    return success({"versionId": str(definition.version_id), "checksum": definition.checksum})


@router.post("/simulate-response-submitted", summary="Simulate a ScreeningResponseSubmitted event (Agent 2 stand-in)")
async def simulate_response_submitted(
    body: SimulateResponseSubmittedRequest,
    auth: CurrentAuth,
    db: DbSession,
    service: Annotated[BackOfficeService, Depends(get_backoffice_service)],
):
    _require(auth, PermissionCode.SCREENING_EVALUATION_RETRY.value)
    evaluation = await service.simulate_response_submitted(
        event_id=body.event_id,
        response_snapshot_id=body.response_snapshot_id,
        template_version_id=body.template_version_id,
        patient_id=body.patient_id,
        dependant_id=body.dependant_id,
        provider_id=body.provider_id,
        service_id=body.service_id,
        appointment_id=body.appointment_id,
        answers=body.answers,
        expected_definition_checksum=body.expected_definition_checksum,
    )
    await flush_and_refresh(db, evaluation)
    return success(
        {
            "evaluationId": str(evaluation.id),
            "status": evaluation.status,
            "overallPriority": evaluation.overall_priority,
            "bookingEligibility": evaluation.booking_eligibility,
            "providerReviewRequired": evaluation.provider_review_required,
        }
    )


@router.get("", summary="Search screening evaluations")
async def search_evaluations(
    auth: CurrentAuth,
    service: Annotated[BackOfficeService, Depends(get_backoffice_service)],
    status: str | None = Query(default=None),
    priority: str | None = Query(default=None),
    provider_review_required: bool | None = Query(default=None, alias="providerReviewRequired"),
    provider_id: uuid.UUID | None = Query(default=None, alias="providerId"),
    patient_id: uuid.UUID | None = Query(default=None, alias="patientId"),
    date_from: datetime.date | None = Query(default=None, alias="dateFrom"),
    date_to: datetime.date | None = Query(default=None, alias="dateTo"),
    page: int = Query(default=0, ge=0),
    size: int = Query(default=20, ge=1, le=100),
):
    _require(auth, PermissionCode.SCREENING_EVALUATION_SEARCH.value)
    date_from_dt = datetime.datetime.combine(date_from, datetime.time.min, tzinfo=datetime.UTC) if date_from else None
    date_to_dt = datetime.datetime.combine(date_to, datetime.time.max, tzinfo=datetime.UTC) if date_to else None
    rows, total = await service.search(
        status=status,
        priority=priority,
        provider_review_required=provider_review_required,
        provider_id=provider_id,
        patient_id=patient_id,
        date_from=date_from_dt,
        date_to=date_to_dt,
        page=page,
        size=size,
    )
    items = [
        EvaluationSummaryOut(
            id=e.id,
            status=e.status,
            overall_priority=e.overall_priority,
            booking_eligibility=e.booking_eligibility,
            provider_review_required=e.provider_review_required,
            patient_id=e.patient_id,
            provider_id=e.provider_id,
            appointment_id=e.appointment_id,
            created_at=e.created_at,
        )
        for e in rows
    ]
    out = EvaluationSearchOut(items=items, total=total, page=page, size=size)
    return success(out.model_dump(by_alias=True, mode="json"))


@router.get("/{evaluation_id}", summary="Get screening evaluation detail")
async def get_evaluation_detail(
    evaluation_id: uuid.UUID,
    auth: CurrentAuth,
    query_service: Annotated[ScreeningQueryService, Depends(get_query_service)],
):
    _require(auth, PermissionCode.SCREENING_EVALUATION_SEARCH.value)
    evaluation, scores, rule_matches, flags, recommendations = await query_service.get_evaluation_detail(evaluation_id)
    out = EvaluationDetailOut(
        id=evaluation.id,
        status=evaluation.status,
        overall_priority=evaluation.overall_priority,
        booking_eligibility=evaluation.booking_eligibility,
        provider_review_required=evaluation.provider_review_required,
        emergency_acknowledgement_required=evaluation.emergency_acknowledgement_required,
        response_snapshot_id=evaluation.response_snapshot_id,
        template_version_id=evaluation.template_version_id,
        patient_id=evaluation.patient_id,
        provider_id=evaluation.provider_id,
        service_id=evaluation.service_id,
        appointment_id=evaluation.appointment_id,
        failure_code=evaluation.failure_code,
        failure_message=evaluation.failure_message,
        scores=[
            ScoreResultOut(
                dimension_code=s.dimension_code,
                raw_score=s.raw_score,
                normalised_score=s.normalised_score,
                minimum_score=s.minimum_score,
                maximum_score=s.maximum_score,
                contribution_details=s.contribution_details,
                calculation_version=s.calculation_version,
            )
            for s in scores
        ],
        rule_matches=[
            RuleMatchOut(
                rule_code=m.rule_code,
                rule_category=m.rule_category,
                evaluation_order=m.evaluation_order,
                matched=m.matched,
                matched_conditions=m.matched_conditions,
                applied_actions=m.applied_actions,
            )
            for m in rule_matches
        ],
        flags=[
            FlagOut(
                id=f.id,
                flag_code=f.flag_code,
                severity=f.severity,
                status=f.status,
                source_rule_code=f.source_rule_code,
            )
            for f in flags
        ],
        recommendations=[
            RecommendationOut(
                recommendation_code=r.recommendation_code,
                audience=r.audience,
                message_template_code=r.message_template_code,
                label=get_guidance_message(r.message_template_code)["label"],
                message=get_guidance_message(r.message_template_code)["message"],
                source_rule_code=r.source_rule_code,
            )
            for r in recommendations
        ],
        completed_at=evaluation.completed_at,
        created_at=evaluation.created_at,
    )
    return success(out.model_dump(by_alias=True, mode="json"))


@router.post("/{evaluation_id}/retry", summary="Retry a failed evaluation")
async def retry_evaluation(
    evaluation_id: uuid.UUID,
    body: RetryEvaluationRequest,
    auth: CurrentAuth,
    db: DbSession,
    service: Annotated[BackOfficeService, Depends(get_backoffice_service)],
):
    _require(auth, PermissionCode.SCREENING_EVALUATION_RETRY.value)
    evaluation = await service.retry(evaluation_id)
    await flush_and_refresh(db, evaluation)
    return success(
        {
            "evaluationId": str(evaluation.id),
            "status": evaluation.status,
            "supersedesEvaluationId": str(evaluation.supersedes_evaluation_id),
        }
    )


@router.post("/{evaluation_id}/escalate", summary="Administrative escalation")
async def escalate_evaluation(
    evaluation_id: uuid.UUID,
    body: EscalateEvaluationRequest,
    auth: CurrentAuth,
    db: DbSession,
    service: Annotated[BackOfficeService, Depends(get_backoffice_service)],
):
    _require(auth, PermissionCode.SCREENING_EVALUATION_RETRY.value)
    has_clinical_role = PermissionCode.SCREENING_PRIORITY_OVERRIDE.value in auth.claims.permissions
    evaluation = await service.escalate(
        evaluation_id,
        auth.user.id,
        comments=body.comments,
        override_priority=body.override_priority,
        override_booking_eligibility=body.override_booking_eligibility,
        has_clinical_role=has_clinical_role,
    )
    await flush_and_refresh(db, evaluation)
    return success(
        {
            "evaluationId": str(evaluation.id),
            "overallPriority": evaluation.overall_priority,
            "bookingEligibility": evaluation.booking_eligibility,
        }
    )
