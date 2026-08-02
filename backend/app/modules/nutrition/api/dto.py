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
    PlanDayOut,
    PlanItemOut,
    PlanMealOut,
    PlanOut,
    PlanTargetOut,
    PlanValidationFindingOut,
    PlanValidationRunOut,
    PlanVersionDetailOut,
    PlanVersionOut,
    RecipeIngredientOut,
    RecipeOut,
    RecipeVersionOut,
)
from app.modules.nutrition.infrastructure.crypto import get_content_cipher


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
        professional_summary=get_content_cipher().decrypt(assessment.interpreted_summary_encrypted),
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
        description=get_content_cipher().decrypt(goal.description_encrypted),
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


def plan_out(plan) -> PlanOut:
    return PlanOut(
        id=plan.id,
        plan_number=plan.plan_number,
        engagement_id=plan.engagement_id,
        title=plan.title,
        summary=plan.summary,
        plan_type=plan.plan_type,
        status=plan.status,
        current_version_id=plan.current_version_id,
        published_version_id=plan.published_version_id,
        created_at=plan.created_at,
        version=plan.version,
    )


def plan_version_out(version) -> PlanVersionOut:
    """`from_attributes` is safe here: every `PlanVersionOut` field name
    matches its ORM column exactly.
    """
    return PlanVersionOut.model_validate(version, from_attributes=True)


def plan_target_out(target) -> PlanTargetOut:
    return PlanTargetOut.model_validate(target, from_attributes=True)


def plan_item_out(item, alternatives=()) -> PlanItemOut:
    out = PlanItemOut.model_validate(item, from_attributes=True)
    out.alternatives = [PlanItemOut.model_validate(a, from_attributes=True) for a in alternatives]
    return out


def plan_version_detail_out(version, days, meals, items, alternatives, targets) -> PlanVersionDetailOut:
    """Assembles the whole tree from flat lists.

    The repositories return each level flat (one query per level rather than
    a `relationship()` graph — this module has none, like every other), so
    the nesting happens here, in one pass, instead of N+1 queries.
    """
    alternatives_by_item: dict = {}
    for alternative in alternatives:
        alternatives_by_item.setdefault(alternative.plan_item_id, []).append(alternative)

    items_by_meal: dict = {}
    for item in items:
        items_by_meal.setdefault(item.plan_meal_id, []).append(item)

    meals_by_day: dict = {}
    for meal in meals:
        meals_by_day.setdefault(meal.plan_day_id, []).append(meal)

    out = PlanVersionDetailOut.model_validate(version, from_attributes=True)
    out.targets = [plan_target_out(t) for t in targets]
    out.days = [
        PlanDayOut(
            id=day.id,
            day_number=day.day_number,
            label=day.label,
            notes=day.notes,
            meals=[
                PlanMealOut(
                    id=meal.id,
                    meal_code=meal.meal_code,
                    sequence_number=meal.sequence_number,
                    scheduled_time=meal.scheduled_time,
                    notes=meal.notes,
                    items=[
                        plan_item_out(item, alternatives_by_item.get(item.id, []))
                        for item in items_by_meal.get(meal.id, [])
                    ],
                )
                for meal in meals_by_day.get(day.id, [])
            ],
        )
        for day in days
    ]
    return out


def plan_validation_run_out(run, findings) -> PlanValidationRunOut:
    out = PlanValidationRunOut.model_validate(run, from_attributes=True)
    out.findings = [PlanValidationFindingOut.model_validate(f, from_attributes=True) for f in findings]
    return out
