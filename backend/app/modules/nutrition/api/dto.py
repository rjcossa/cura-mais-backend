"""Shared ORM-object -> response-DTO conversion helpers, used by more than
one Nutrition route file. Explicit field-by-field construction (not
`.model_validate(obj, from_attributes=True)`) wherever a DTO field name
differs from its ORM column name (e.g. `category`/`code`/`value` vs.
`fact_category`/`fact_code`/`value_json`) — same convention
`app.modules.orders.api.dto` establishes for its own `seller_order_out`.
"""

from __future__ import annotations

from app.modules.nutrition.application.schemas import (
    AssessmentFactOut,
    AssessmentOut,
    CalculationOut,
    EngagementMemberOut,
    EngagementOut,
    GoalOut,
    MeasurementOut,
    RecipeIngredientOut,
    RecipeOut,
    RecipeVersionOut,
)


def calculation_out(record) -> CalculationOut:
    """`from_attributes` is safe here, unlike most DTOs in this file: every
    `CalculationOut` field name matches its ORM column exactly (the
    calculation record was transcribed straight from spec 23.8's DDL, with
    no renames).
    """
    return CalculationOut.model_validate(record, from_attributes=True)


def engagement_out(engagement) -> EngagementOut:
    return EngagementOut(
        id=engagement.id,
        engagement_number=engagement.engagement_number,
        patient_id=engagement.patient_id,
        dependant_id=engagement.dependant_id,
        primary_nutritionist_provider_id=engagement.primary_nutritionist_provider_id,
        institution_id=engagement.institution_id,
        engagement_type=engagement.engagement_type,
        programme_code=engagement.programme_code,
        purpose_code=engagement.purpose_code,
        status=engagement.status,
        consent_reference_id=engagement.consent_reference_id,
        start_date=engagement.start_date,
        expected_end_date=engagement.expected_end_date,
        version=engagement.version,
        created_at=engagement.created_at,
    )


def member_out(member) -> EngagementMemberOut:
    return EngagementMemberOut(
        id=member.id,
        engagement_id=member.engagement_id,
        member_type=member.member_type,
        role_code=member.role_code,
        provider_id=member.provider_id,
        user_id=member.user_id,
        status=member.status,
        access_scopes=member.access_scopes,
        valid_until=member.valid_until,
        created_at=member.created_at,
    )


def assessment_out(assessment) -> AssessmentOut:
    return AssessmentOut(
        id=assessment.id,
        engagement_id=assessment.engagement_id,
        assessment_number=assessment.assessment_number,
        assessment_type=assessment.assessment_type,
        screening_response_id=assessment.screening_response_id,
        consultation_id=assessment.consultation_id,
        status=assessment.status,
        professional_summary=assessment.interpreted_summary_encrypted,
        authored_by_provider_id=assessment.authored_by_provider_id,
        assessment_date=assessment.assessment_date,
        completed_at=assessment.completed_at,
        version=assessment.version,
        created_at=assessment.created_at,
    )


def fact_out(fact) -> AssessmentFactOut:
    return AssessmentFactOut(
        id=fact.id,
        category=fact.fact_category,
        code=fact.fact_code,
        value_type=fact.value_type,
        value=fact.value_json,
        unit_code=fact.unit_code,
        source_type=fact.source_type,
        source_reference=fact.source_reference,
        verification_status=fact.verification_status,
        safety_critical=fact.safety_critical,
        recorded_by=fact.recorded_by,
        recorded_at=fact.recorded_at,
    )


def goal_out(goal) -> GoalOut:
    return GoalOut(
        id=goal.id,
        engagement_id=goal.engagement_id,
        goal_type=goal.goal_type,
        title=goal.title,
        description=goal.description_encrypted,
        baseline_value=goal.baseline_value,
        baseline_unit_code=goal.baseline_unit_code,
        target_min_value=goal.target_min_value,
        target_preferred_value=goal.target_preferred_value,
        target_max_value=goal.target_max_value,
        target_unit_code=goal.target_unit_code,
        target_direction=goal.target_direction,
        priority=goal.priority,
        safety_classification=goal.safety_classification,
        status=goal.status,
        start_date=goal.start_date,
        target_date=goal.target_date,
        patient_agreed=goal.patient_agreed,
        patient_agreed_at=goal.patient_agreed_at,
        version=goal.version,
        created_at=goal.created_at,
    )


def measurement_out(measurement) -> MeasurementOut:
    return MeasurementOut(
        id=measurement.id,
        engagement_id=measurement.engagement_id,
        measurement_type=measurement.measurement_type,
        original_value=measurement.original_value,
        original_unit_code=measurement.original_unit_code,
        canonical_value=measurement.canonical_value,
        canonical_unit_code=measurement.canonical_unit_code,
        method_code=measurement.method_code,
        source_type=measurement.source_type,
        verification_status=measurement.verification_status,
        measured_at=measurement.measured_at,
        recorded_at=measurement.recorded_at,
        version=measurement.version,
    )


def recipe_ingredient_out(ingredient) -> RecipeIngredientOut:
    return RecipeIngredientOut.model_validate(ingredient, from_attributes=True)


def recipe_version_out(version, ingredients) -> RecipeVersionOut:
    """`from_attributes` for the scalar fields, with ingredients passed in
    rather than lazy-loaded: there is no `relationship()` graph in this
    module, so a caller that needs them fetches them explicitly (and a
    caller that doesn't — the moderation queue — pays nothing).
    """
    out = RecipeVersionOut.model_validate(version, from_attributes=True)
    out.ingredients = [recipe_ingredient_out(i) for i in ingredients]
    return out


def recipe_out(recipe, versions) -> RecipeOut:
    return RecipeOut(
        id=recipe.id,
        recipe_number=recipe.recipe_number,
        owner_provider_id=recipe.owner_provider_id,
        title=recipe.title,
        summary=recipe.summary,
        cuisine_code=recipe.cuisine_code,
        tags=recipe.tags,
        status=recipe.status,
        visibility_scope=recipe.visibility_scope,
        current_version_id=recipe.current_version_id,
        published_version_id=recipe.published_version_id,
        created_at=recipe.created_at,
        version=recipe.version,
        versions=[recipe_version_out(v, []) for v in versions],
    )
