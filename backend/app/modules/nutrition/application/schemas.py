"""Pydantic request/response DTOs for the Nutrition module (engagement,
assessment, goal, and measurement APIs — Iterations 1-2). All subclass
`CamelModel` (`app.core.schema_base`) for automatic camelCase aliasing,
same convention as every other module's `schemas.py`.

Enum-shaped fields (`engagementType`, `assessmentType`, `goalType`,
`measurementType`, ...) are typed as plain `str` here, not the domain
`Enum` classes — matching `app.modules.orders.application.schemas`'s own
convention of validating closed vocabularies inside the service layer
with a dedicated `NutritionError` code (e.g.
`NUTRITION_ENGAGEMENT_STATE_INVALID`) rather than letting Pydantic raise a
generic validation error for an unrecognised value.
"""

from __future__ import annotations

import datetime
import uuid
from decimal import Decimal
from typing import Any

from pydantic import Field

from app.core.schema_base import CamelModel

# --- Engagements (spec 11.1-11.8) -------------------------------------------


class CreateEngagementRequest(CamelModel):
    patient_id: uuid.UUID
    dependant_id: uuid.UUID | None = None
    primary_nutritionist_id: uuid.UUID
    institution_id: uuid.UUID | None = None
    engagement_type: str
    programme_code: str | None = None
    purpose: str
    consent_reference: uuid.UUID
    source_appointment_id: uuid.UUID | None = None
    patient_timezone: str = "Africa/Maputo"


class UpdateEngagementRequest(CamelModel):
    purpose: str | None = None
    programme_code: str | None = None
    institution_id: uuid.UUID | None = None
    expected_end_date: datetime.date | None = None


class AddCareTeamMemberRequest(CamelModel):
    provider_id: uuid.UUID
    role: str
    access_scope: list[str] = Field(default_factory=list)
    valid_until: datetime.datetime | None = None


class PauseEngagementRequest(CamelModel):
    reason: str | None = None


class CompleteEngagementRequest(CamelModel):
    summary: str


class TerminateEngagementRequest(CamelModel):
    reason: str


class EngagementMemberOut(CamelModel):
    id: uuid.UUID
    engagement_id: uuid.UUID
    member_type: str
    role_code: str
    provider_id: uuid.UUID | None
    user_id: uuid.UUID | None
    status: str
    access_scopes: list[str]
    valid_until: datetime.datetime | None
    created_at: datetime.datetime


class EngagementOut(CamelModel):
    id: uuid.UUID
    engagement_number: str
    patient_id: uuid.UUID
    dependant_id: uuid.UUID | None
    primary_nutritionist_provider_id: uuid.UUID
    institution_id: uuid.UUID | None
    engagement_type: str
    programme_code: str | None
    purpose_code: str
    status: str
    consent_reference_id: uuid.UUID | None
    start_date: datetime.date | None
    expected_end_date: datetime.date | None
    version: int
    created_at: datetime.datetime


class EngagementDetailOut(EngagementOut):
    members: list[EngagementMemberOut] = Field(default_factory=list)


class PageMetaOut(CamelModel):
    page: int
    size: int
    total: int


# --- Assessments (spec 12.1-12.5) -------------------------------------------


class CreateAssessmentRequest(CamelModel):
    assessment_type: str
    screening_response_id: uuid.UUID | None = None
    consultation_id: uuid.UUID | None = None


class UpsertFactRequest(CamelModel):
    category: str
    value: Any
    value_type: str | None = None
    unit_code: str | None = None
    source_type: str = "NUTRITIONIST_OBSERVED"
    source_reference: str | None = None
    verification_status: str = "UNVERIFIED"
    safety_critical: bool = False


class CompleteAssessmentRequest(CamelModel):
    professional_summary: str | None = None
    attestation_accepted: bool


class AssessmentFactOut(CamelModel):
    id: uuid.UUID
    category: str
    code: str
    value_type: str
    value: Any
    unit_code: str | None
    source_type: str
    source_reference: str | None
    verification_status: str
    safety_critical: bool
    recorded_by: uuid.UUID
    recorded_at: datetime.datetime


class AssessmentOut(CamelModel):
    id: uuid.UUID
    engagement_id: uuid.UUID
    assessment_number: str
    assessment_type: str
    screening_response_id: uuid.UUID | None
    consultation_id: uuid.UUID | None
    status: str
    professional_summary: str | None
    authored_by_provider_id: uuid.UUID
    assessment_date: datetime.date
    completed_at: datetime.datetime | None
    version: int
    created_at: datetime.datetime


class AssessmentDetailOut(AssessmentOut):
    facts: list[AssessmentFactOut] = Field(default_factory=list)


# --- Goals (spec 13.1-13.3) --------------------------------------------------


class ValueUnit(CamelModel):
    value: Decimal
    unit: str


class GoalTarget(CamelModel):
    minimum: Decimal | None = None
    preferred: Decimal | None = None
    maximum: Decimal | None = None
    unit: str | None = None
    direction: str | None = None


class CreateGoalRequest(CamelModel):
    goal_type: str
    title: str
    description: str | None = None
    baseline: ValueUnit | None = None
    baseline_measurement_id: uuid.UUID | None = None
    target: GoalTarget | None = None
    target_date: datetime.date | None = None
    priority: int = Field(default=3, ge=1, le=5)
    patient_agreed: bool = False


class UpdateGoalRequest(CamelModel):
    title: str | None = None
    description: str | None = None
    target: GoalTarget | None = None
    target_date: datetime.date | None = None
    priority: int | None = Field(default=None, ge=1, le=5)


class ChangeGoalStatusRequest(CamelModel):
    target_status: str
    reason: str | None = None


class GoalOut(CamelModel):
    id: uuid.UUID
    engagement_id: uuid.UUID
    goal_type: str
    title: str
    description: str | None
    baseline_value: Decimal | None
    baseline_unit_code: str | None
    target_min_value: Decimal | None
    target_preferred_value: Decimal | None
    target_max_value: Decimal | None
    target_unit_code: str | None
    target_direction: str | None
    priority: int
    safety_classification: str
    status: str
    start_date: datetime.date | None
    target_date: datetime.date | None
    patient_agreed: bool
    patient_agreed_at: datetime.datetime | None
    version: int
    created_at: datetime.datetime


# --- Measurements (spec 13.4-13.6) ------------------------------------------


class RecordMeasurementRequest(CamelModel):
    measurement_type: str
    value: Decimal
    unit: str
    measured_at: datetime.datetime
    source_type: str = "NUTRITIONIST_MEASURED"
    method_code: str | None = None
    verification_status: str = "VERIFIED"
    goal_id: uuid.UUID | None = None


class SubmitMeasurementRequest(CamelModel):
    measurement_type: str
    value: Decimal
    unit: str
    measured_at: datetime.datetime
    goal_id: uuid.UUID | None = None


class MeasurementOut(CamelModel):
    id: uuid.UUID
    engagement_id: uuid.UUID
    measurement_type: str
    original_value: Decimal
    original_unit_code: str
    canonical_value: Decimal
    canonical_unit_code: str
    method_code: str | None
    source_type: str
    verification_status: str
    measured_at: datetime.datetime
    recorded_at: datetime.datetime
    version: int


# --- Calculations (spec 13.7-13.8) -------------------------------------------


class CalculateRequest(CamelModel):
    """Spec 13.7's request body, plus the demographic and policy inputs the
    formulas need.

    `ageYears`/`biologicalSex` are carried here rather than read from the
    patient record because Identity has no date-of-birth or sex field, and
    Nutrition's assessment-fact category vocabulary has no demographic slot
    either. They are captured in the calculation's input snapshot, so the
    result stays reproducible. Absent, a sex-specific BMR formula returns
    `NOT_CALCULABLE` naming Katch-McArdle as the alternative — never zero.

    `method` is matched against the approved formula allowlist
    (`domain/calculations.FORMULAS`), accepting either the full code
    (`BMR_MIFFLIN_ST_JEOR`) or the spec example's short form
    (`MIFFLIN_ST_JEOR`).
    """

    calculation_type: str
    method: str | None = None
    input_measurement_ids: list[uuid.UUID] = Field(default_factory=list)
    age_years: Decimal | None = Field(default=None, ge=0, le=120)
    biological_sex: str | None = None
    activity_factor: Decimal | None = Field(default=None, gt=0)
    goal_energy_adjustment_kcal: Decimal | None = None
    grams_per_kg: Decimal | None = Field(default=None, gt=0)
    millilitres_per_kg: Decimal | None = Field(default=None, gt=0)


class OverrideResultIn(CamelModel):
    value: Decimal
    unit: str | None = None


class ReviewCalculationRequest(CamelModel):
    """Spec 13.8. `decision` is ACCEPT | ACCEPT_WITH_OVERRIDE | REJECT."""

    decision: str
    override_result: OverrideResultIn | None = None
    reason_code: str | None = None
    reason: str | None = None


class CalculationOut(CamelModel):
    id: uuid.UUID
    engagement_id: uuid.UUID
    calculation_type: str
    formula_code: str
    formula_version: str
    policy_version: str
    calculation_status: str
    raw_result_value: Decimal | None
    final_result_value: Decimal | None
    result_unit_code: str | None
    rounding_strategy: str | None
    safety_clamped: bool
    warnings: list
    review_status: str
    override_value: Decimal | None
    override_unit_code: str | None
    override_reason_code: str | None
    reviewed_at: datetime.datetime | None
    calculated_at: datetime.datetime
    supersedes_calculation_id: uuid.UUID | None
    input_snapshot: dict
    input_hash: str
    assumptions_snapshot: dict
    result_snapshot: dict


# --- Recipes (spec 15, 23.9) -------------------------------------------------


class CreateRecipeRequest(CamelModel):
    title: str = Field(min_length=1, max_length=300)
    summary: str | None = None
    cuisine_code: str | None = Field(default=None, max_length=80)
    tags: list[str] = Field(default_factory=list)
    visibility_scope: str = "PRIVATE"
    servings: Decimal = Field(gt=0)
    serving_size_value: Decimal | None = Field(default=None, gt=0)
    serving_size_unit_code: str | None = Field(default=None, max_length=80)
    preparation_time_minutes: int | None = Field(default=None, ge=0)
    method_steps: list[str] = Field(default_factory=list)


class UpdateRecipeDraftRequest(CamelModel):
    """Every field optional — a PATCH-shaped body on a POST-shaped route,
    matching how the rest of this module's update endpoints behave.
    """

    servings: Decimal | None = Field(default=None, gt=0)
    serving_size_value: Decimal | None = Field(default=None, gt=0)
    serving_size_unit_code: str | None = Field(default=None, max_length=80)
    preparation_time_minutes: int | None = Field(default=None, ge=0)
    method_steps: list[str] | None = None


class AddRecipeIngredientRequest(CamelModel):
    food_catalogue_item_id: uuid.UUID
    quantity: Decimal = Field(gt=0)
    quantity_unit_code: str = Field(min_length=1, max_length=80)
    preparation_note: str | None = Field(default=None, max_length=500)
    is_optional: bool = False


class ModerateRecipeRequest(CamelModel):
    """Spec 15's moderation decision. `decision` is APPROVE | REJECT; a
    rejection requires a reason code, which the service enforces rather
    than leaving to the client.
    """

    decision: str
    reason_code: str | None = Field(default=None, max_length=120)
    comments: str | None = None


class RecipeIngredientOut(CamelModel):
    id: uuid.UUID
    sequence_number: int
    food_catalogue_item_id: uuid.UUID
    food_catalogue_version: int
    food_snapshot: dict
    quantity: Decimal
    quantity_unit_code: str
    canonical_quantity_g: Decimal | None
    preparation_note: str | None
    is_optional: bool
    nutrient_contribution: dict
    allergens: list


class RecipeVersionOut(CamelModel):
    id: uuid.UUID
    recipe_id: uuid.UUID
    version_number: int
    status: str
    servings: Decimal
    serving_size_value: Decimal | None
    serving_size_unit_code: str | None
    preparation_time_minutes: int | None
    method_steps: list
    nutrient_summary: dict
    allergen_summary: list
    submitted_at: datetime.datetime | None
    moderated_at: datetime.datetime | None
    moderation_reason_code: str | None
    published_at: datetime.datetime | None
    superseded_by_version_id: uuid.UUID | None
    version: int
    ingredients: list[RecipeIngredientOut] = Field(default_factory=list)


class RecipeOut(CamelModel):
    id: uuid.UUID
    recipe_number: str
    owner_provider_id: uuid.UUID
    title: str
    summary: str | None
    cuisine_code: str | None
    tags: list
    status: str
    visibility_scope: str
    current_version_id: uuid.UUID | None
    published_version_id: uuid.UUID | None
    created_at: datetime.datetime
    version: int
    versions: list[RecipeVersionOut] = Field(default_factory=list)


# --- Plans (spec 14, 16.1, 23.10-23.12) --------------------------------------


class CreatePlanRequest(CamelModel):
    title: str = Field(min_length=1, max_length=300)
    summary: str | None = None
    plan_type: str
    duration_days: int = Field(default=7, ge=1, le=366)


class UpdatePlanDraftRequest(CamelModel):
    duration_days: int | None = Field(default=None, ge=1, le=366)
    notes: str | None = None


class AddPlanDayRequest(CamelModel):
    day_number: int = Field(ge=1, le=366)
    label: str | None = Field(default=None, max_length=200)


class AddPlanMealRequest(CamelModel):
    meal_code: str
    scheduled_time: datetime.time | None = None
    notes: str | None = None


class AddPlanItemRequest(CamelModel):
    """One item, or one alternative — the two share a shape deliberately, so
    that swapping an item for its alternative is a like-for-like comparison.

    Which fields are required depends on `itemType`; the service validates
    that combination (`NUTRITION_PLAN_ITEM_INVALID`) rather than expressing
    it as three separate Pydantic models, matching this module's convention
    of keeping closed-vocabulary rules in the service layer.
    """

    item_type: str
    recipe_version_id: uuid.UUID | None = None
    food_catalogue_item_id: uuid.UUID | None = None
    description: str | None = None
    servings: Decimal | None = Field(default=None, gt=0)
    quantity: Decimal | None = Field(default=None, gt=0)
    quantity_unit_code: str | None = None


class SetPlanTargetRequest(CamelModel):
    target_code: str = Field(min_length=1, max_length=80)
    unit_code: str = Field(min_length=1, max_length=40)
    source_type: str
    calculation_record_id: uuid.UUID | None = None
    minimum_value: Decimal | None = None
    preferred_value: Decimal | None = None
    maximum_value: Decimal | None = None


class ReviewPlanRequest(CamelModel):
    decision: str
    reason_code: str | None = Field(default=None, max_length=120)
    comments: str | None = None


class WithdrawPlanRequest(CamelModel):
    reason_code: str = Field(min_length=1, max_length=120)


class PlanTargetOut(CamelModel):
    id: uuid.UUID
    target_code: str
    source_type: str
    calculation_record_id: uuid.UUID | None
    minimum_value: Decimal | None
    preferred_value: Decimal | None
    maximum_value: Decimal | None
    unit_code: str


class PlanItemOut(CamelModel):
    id: uuid.UUID
    sequence_number: int
    item_type: str
    recipe_version_id: uuid.UUID | None
    food_catalogue_item_id: uuid.UUID | None
    description: str | None
    servings: Decimal | None
    quantity: Decimal | None
    quantity_unit_code: str | None
    nutrient_contribution: dict
    allergens: list
    alternatives: list[PlanItemOut] = Field(default_factory=list)


class PlanMealOut(CamelModel):
    id: uuid.UUID
    meal_code: str
    sequence_number: int
    scheduled_time: datetime.time | None
    notes: str | None
    items: list[PlanItemOut] = Field(default_factory=list)


class PlanDayOut(CamelModel):
    id: uuid.UUID
    day_number: int
    label: str | None
    notes: str | None
    meals: list[PlanMealOut] = Field(default_factory=list)


class PlanVersionOut(CamelModel):
    id: uuid.UUID
    plan_id: uuid.UUID
    version_number: int
    status: str
    duration_days: int
    notes: str | None
    nutrient_summary: dict
    allergen_summary: list
    validation_status: str
    last_validation_run_id: uuid.UUID | None
    submitted_at: datetime.datetime | None
    reviewed_at: datetime.datetime | None
    review_reason_code: str | None
    published_at: datetime.datetime | None
    superseded_by_version_id: uuid.UUID | None
    withdrawn_at: datetime.datetime | None
    withdrawal_reason_code: str | None
    version: int


class PlanVersionDetailOut(PlanVersionOut):
    days: list[PlanDayOut] = Field(default_factory=list)
    targets: list[PlanTargetOut] = Field(default_factory=list)


class PlanOut(CamelModel):
    id: uuid.UUID
    plan_number: str
    engagement_id: uuid.UUID
    title: str
    summary: str | None
    plan_type: str
    status: str
    current_version_id: uuid.UUID | None
    published_version_id: uuid.UUID | None
    created_at: datetime.datetime
    version: int


class PlanDetailOut(PlanOut):
    versions: list[PlanVersionOut] = Field(default_factory=list)


class PlanReviewQueueRowOut(CamelModel):
    """One row of the back-office review queue (spec 16.11).

    Flattened plan identity onto the version rather than nesting a whole
    `PlanOut`: a queue is scanned, and the reviewer needs who/what/when, not
    the plan aggregate. The full plan is one `GET` away by `planId`.
    """

    plan_version_id: uuid.UUID
    plan_id: uuid.UUID
    plan_number: str
    plan_title: str
    engagement_id: uuid.UUID
    version_number: int
    validation_status: str
    duration_days: int
    submitted_at: datetime.datetime | None
    submitted_by: uuid.UUID | None


class PlanValidationFindingOut(CamelModel):
    id: uuid.UUID
    severity: str
    finding_code: str
    message: str
    subject_type: str | None
    subject_id: uuid.UUID | None
    details: dict


class PlanValidationRunOut(CamelModel):
    id: uuid.UUID
    plan_version_id: uuid.UUID
    run_number: int
    status: str
    error_count: int
    warning_count: int
    context_snapshot: dict
    created_at: datetime.datetime
    findings: list[PlanValidationFindingOut] = Field(default_factory=list)
