"""Pydantic request/response DTOs for every Screening evaluation endpoint.
All subclass `CamelModel` (`app.core.schema_base`) for automatic camelCase
aliasing, same convention as every other module's `schemas.py`.
"""

from __future__ import annotations

import datetime
import uuid
from typing import Any

from pydantic import Field

from app.core.schema_base import CamelModel

# --- Definition authoring stand-in (Agent 1 mock — spec section 3.3 this
# agent must not implement authoring for real, but a way to register a
# definition over HTTP is needed for manual/API-driven testing without a
# real Agent 1) ------------------------------------------------------------


class RuleConditionIn(CamelModel):
    source_type: str
    reference: str
    operator: str
    value: Any = None
    value_type: str = "string"


class RuleConditionGroupIn(CamelModel):
    operator: str
    conditions: list[RuleConditionIn | RuleConditionGroupIn] = Field(default_factory=list)


RuleConditionGroupIn.model_rebuild()


class RuleActionIn(CamelModel):
    action_type: str
    parameters: dict[str, Any] = Field(default_factory=dict)


class EvaluationRuleIn(CamelModel):
    code: str
    category: str
    priority: int
    condition: RuleConditionGroupIn
    actions: list[RuleActionIn] = Field(default_factory=list)
    stop_on_match: bool = False


class ScoringContributionIn(CamelModel):
    question_code: str
    match_value: Any = None
    points: float


class ScoringDimensionIn(CamelModel):
    code: str
    aggregation: str
    contributions: list[ScoringContributionIn] = Field(default_factory=list)
    default_score: float = 0.0
    min_score: float | None = None
    max_score: float | None = None


class RegisterDefinitionRequest(CamelModel):
    version_id: uuid.UUID
    checksum: str
    engine_version: str
    scoring_dimensions: list[ScoringDimensionIn] = Field(default_factory=list)
    rules: list[EvaluationRuleIn] = Field(default_factory=list)
    default_priority: str = "STANDARD"
    default_booking_eligibility: str = "ALLOWED"


# --- Evaluation trigger stand-in (Agent 2 mock — spec section 6) ----------


class SimulateResponseSubmittedRequest(CamelModel):
    event_id: uuid.UUID
    response_snapshot_id: uuid.UUID
    template_version_id: uuid.UUID
    patient_id: uuid.UUID
    dependant_id: uuid.UUID | None = None
    provider_id: uuid.UUID | None = None
    service_id: uuid.UUID | None = None
    appointment_id: uuid.UUID | None = None
    answers: dict[str, Any] = Field(default_factory=dict)
    expected_definition_checksum: str | None = None


# --- Evaluation detail / explainability ------------------------------------


class ScoreResultOut(CamelModel):
    dimension_code: str
    raw_score: float
    normalised_score: float | None
    minimum_score: float | None
    maximum_score: float | None
    contribution_details: list[dict]
    calculation_version: str


class RuleMatchOut(CamelModel):
    rule_code: str
    rule_category: str
    evaluation_order: int
    matched: bool
    matched_conditions: list[dict]
    applied_actions: list[dict]


class FlagOut(CamelModel):
    id: uuid.UUID
    flag_code: str
    severity: str
    status: str
    source_rule_code: str | None


class RecommendationOut(CamelModel):
    recommendation_code: str
    audience: str
    message_template_code: str
    label: str
    message: str
    source_rule_code: str | None


class EvaluationSummaryOut(CamelModel):
    id: uuid.UUID
    status: str
    overall_priority: str
    booking_eligibility: str
    provider_review_required: bool
    patient_id: uuid.UUID
    provider_id: uuid.UUID | None
    appointment_id: uuid.UUID | None
    created_at: datetime.datetime


class EvaluationSearchOut(CamelModel):
    items: list[EvaluationSummaryOut]
    total: int
    page: int
    size: int


class EvaluationDetailOut(CamelModel):
    id: uuid.UUID
    status: str
    overall_priority: str
    booking_eligibility: str
    provider_review_required: bool
    emergency_acknowledgement_required: bool
    response_snapshot_id: uuid.UUID
    template_version_id: uuid.UUID
    patient_id: uuid.UUID
    provider_id: uuid.UUID | None
    service_id: uuid.UUID | None
    appointment_id: uuid.UUID | None
    failure_code: str | None
    failure_message: str | None
    scores: list[ScoreResultOut]
    rule_matches: list[RuleMatchOut]
    flags: list[FlagOut]
    recommendations: list[RecommendationOut]
    completed_at: datetime.datetime | None
    created_at: datetime.datetime


# --- Patient-facing result (spec section 9) --------------------------------


class GuidanceItemOut(CamelModel):
    code: str
    message: str


class PatientScreeningResultOut(CamelModel):
    evaluation_id: uuid.UUID
    status: str
    priority: str | None
    label: str | None
    is_diagnosis: bool = False
    guidance: list[GuidanceItemOut]
    booking_eligibility: str
    provider_review_required: bool
    emergency_acknowledgement_required: bool
    evaluated_at: datetime.datetime | None
    disclaimer: str | None = None


# --- Emergency acknowledgement (spec section 10) ---------------------------


class EmergencyAcknowledgementRequest(CamelModel):
    acknowledged: bool
    selected_action: str | None = None
    displayed_emergency_contact_code: str | None = None


class EmergencyAcknowledgementOut(CamelModel):
    id: uuid.UUID
    evaluation_id: uuid.UUID
    guidance_code: str
    guidance_version: str
    acknowledged_at: datetime.datetime
    booking_eligibility: str


# --- Provider review (spec section 11) -------------------------------------


class ProviderReviewQueueItemOut(CamelModel):
    id: uuid.UUID
    evaluation_id: uuid.UUID
    status: str
    priority: str
    due_at: datetime.datetime | None
    appointment_id: uuid.UUID | None
    created_at: datetime.datetime


class ProviderReviewQueueOut(CamelModel):
    items: list[ProviderReviewQueueItemOut]
    total: int
    page: int
    size: int


class ProviderReviewDetailOut(CamelModel):
    id: uuid.UUID
    evaluation_id: uuid.UUID
    status: str
    provider_id: uuid.UUID
    priority: str
    due_at: datetime.datetime | None
    started_at: datetime.datetime | None
    completed_at: datetime.datetime | None
    decision: str | None
    final_priority: str | None
    booking_eligibility: str | None
    comments: str | None
    patient_message_code: str | None
    appointment_id: uuid.UUID | None
    patient_summary: dict
    scores: list[ScoreResultOut]
    rule_matches: list[RuleMatchOut]
    flags: list[FlagOut]
    automated_outcome: dict
    version: int


class StartReviewRequest(CamelModel):
    version: int | None = None


class CompleteReviewRequest(CamelModel):
    decision: str
    final_priority: str | None = None
    booking_eligibility: str | None = None
    comments: str | None = None
    patient_message_code: str | None = None
    version: int


class RequestMoreInformationRequest(CamelModel):
    comments: str
    follow_up_template_code: str = "SCREENING_FOLLOW_UP_QUESTIONNAIRE"
    version: int


# --- Back office (spec section 12) -----------------------------------------


class RetryEvaluationRequest(CamelModel):
    reason: str | None = None


class EscalateEvaluationRequest(CamelModel):
    comments: str
    override_priority: str | None = None
    override_booking_eligibility: str | None = None
