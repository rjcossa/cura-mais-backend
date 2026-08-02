"""Nutrition module error codes mapped to HTTP status codes (Nutrition spec
section 26), following the exact same pattern as every other module's
`domain/exceptions.py` (e.g. `app.modules.orders.domain.exceptions.OrderError`).

Scoped so far to what's actually implemented (engagement lifecycle,
assessment/facts, goals, measurements, advisory-target calculations, and
recipes). Plan/log/progress/safety/referral error codes (spec 26.3, 26.4)
are added additively as those iterations are built — see
NUTRITION_MODULE_HANDOFF.md.
"""

from __future__ import annotations

from app.core.exceptions import AppError, ErrorField

_REGISTRY: dict[str, tuple[int, str]] = {
    # Engagement and access (spec 26.1)
    "NUTRITION_ENGAGEMENT_NOT_FOUND": (404, "The nutrition engagement was not found."),
    "NUTRITION_ENGAGEMENT_ALREADY_EXISTS": (409, "An open nutrition engagement already exists for this scope."),
    "NUTRITION_ENGAGEMENT_STATE_INVALID": (409, "This action is not allowed in the engagement's current state."),
    "NUTRITION_ENGAGEMENT_NOT_ACTIVE": (409, "The nutrition engagement is not active."),
    "NUTRITION_ENGAGEMENT_VERSION_CONFLICT": (
        409,
        "The engagement was modified elsewhere. Please refresh and try again.",
    ),
    "NUTRITION_MEMBER_NOT_FOUND": (404, "The care-team member was not found."),
    "NUTRITION_MEMBER_NOT_AUTHORISED": (403, "You are not an authorised member of this engagement."),
    "NUTRITION_PROVIDER_NOT_AUTHORISED": (403, "You are not authorised to act as the primary nutritionist here."),
    "NUTRITION_PROVIDER_NOT_ACTIVE": (422, "This nutritionist's provider profile is not active."),
    "NUTRITION_PROVIDER_NOT_VERIFIED": (422, "This nutritionist is not verified."),
    "NUTRITION_SUBJECT_NOT_FOUND": (404, "The patient could not be found."),
    "NUTRITION_GUARDIAN_AUTHORITY_REQUIRED": (422, "Dependant engagements are not supported yet."),
    "NUTRITION_CONSENT_REQUIRED": (422, "A consent reference is required."),
    # Assessment, goal, measurement (spec 26.2)
    "NUTRITION_ASSESSMENT_NOT_FOUND": (404, "The nutrition assessment was not found."),
    "NUTRITION_SCREENING_RESPONSE_NOT_FOUND": (404, "The referenced screening response was not found."),
    "NUTRITION_SCREENING_RESPONSE_PATIENT_MISMATCH": (
        422,
        "The referenced screening response does not belong to this patient.",
    ),
    "NUTRITION_ASSESSMENT_STATE_INVALID": (409, "This action is not allowed in the assessment's current state."),
    "NUTRITION_ASSESSMENT_IMMUTABLE": (409, "A completed assessment's facts cannot be changed."),
    "NUTRITION_ASSESSMENT_FACT_INVALID": (422, "This assessment fact is invalid."),
    "NUTRITION_ASSESSMENT_ATTESTATION_REQUIRED": (
        422,
        "Professional attestation is required to complete an assessment.",
    ),
    "NUTRITION_ASSESSMENT_VERSION_CONFLICT": (
        409,
        "The assessment was modified elsewhere. Please refresh and try again.",
    ),
    "NUTRITION_GOAL_NOT_FOUND": (404, "The nutrition goal was not found."),
    "NUTRITION_GOAL_INVALID": (422, "This goal is invalid."),
    "NUTRITION_GOAL_STATE_INVALID": (409, "This status change is not allowed from the goal's current state."),
    "NUTRITION_GOAL_VERSION_CONFLICT": (409, "The goal was modified elsewhere. Please refresh and try again."),
    "NUTRITION_MEASUREMENT_NOT_FOUND": (404, "The nutrition measurement was not found."),
    "NUTRITION_MEASUREMENT_INVALID": (422, "This measurement is invalid."),
    "NUTRITION_MEASUREMENT_UNIT_INCOMPATIBLE": (422, "This unit is not compatible with this measurement type."),
    # Calculations (spec 26.2, 13.7-13.8)
    "NUTRITION_CALCULATION_NOT_FOUND": (404, "The calculation record was not found."),
    "NUTRITION_CALCULATION_INPUT_MISSING": (422, "This calculation is missing one or more required inputs."),
    "NUTRITION_CALCULATION_NOT_REPRODUCIBLE": (
        409,
        "Re-running this calculation from its stored inputs no longer produces the recorded result.",
    ),
    "NUTRITION_CALCULATION_REVIEW_REQUIRED": (409, "This calculation must be reviewed before it can be used."),
    "NUTRITION_CALCULATION_ALREADY_REVIEWED": (409, "This calculation has already been reviewed."),
    "NUTRITION_CALCULATION_FORMULA_NOT_APPROVED": (422, "That calculation method is not an approved formula."),
    "NUTRITION_CALCULATION_TYPE_NOT_SUPPORTED": (422, "That calculation type is not supported yet."),
    "NUTRITION_CALCULATION_OVERRIDE_INVALID": (422, "An override requires a value and a reason code."),
    "NUTRITION_CALCULATION_OVERRIDE_UNSAFE": (
        422,
        "The override value falls outside the safe range for this calculation.",
    ),
    # Recipes (spec 26.3)
    "NUTRITION_RECIPE_NOT_FOUND": (404, "The recipe was not found."),
    "NUTRITION_RECIPE_VERSION_NOT_FOUND": (404, "The recipe version was not found."),
    "NUTRITION_RECIPE_NOT_OWNED": (403, "You are not the owner of this recipe."),
    "NUTRITION_RECIPE_IMMUTABLE": (409, "Only a draft recipe version can be changed."),
    "NUTRITION_RECIPE_STATE_INVALID": (409, "This action is not allowed in the recipe version's current state."),
    "NUTRITION_RECIPE_DRAFT_EXISTS": (409, "This recipe already has an open draft version."),
    "NUTRITION_RECIPE_INGREDIENT_NOT_FOUND": (404, "The ingredient was not found on this recipe version."),
    "NUTRITION_RECIPE_INGREDIENT_DUPLICATE": (409, "That food is already an ingredient of this recipe version."),
    "NUTRITION_RECIPE_NOT_CALCULABLE": (
        422,
        "This recipe's nutrients could not be calculated. "
        "Check that every ingredient resolves to a catalogue quantity.",
    ),
    "NUTRITION_FOOD_NOT_FOUND": (404, "The food was not found in the catalogue."),
    "NUTRITION_FOOD_NOT_AVAILABLE": (422, "This food is inactive or recalled and cannot be used in a recipe."),
    "NUTRITION_FOOD_UNIT_NOT_CONVERTIBLE": (
        422,
        "The catalogue cannot convert that quantity for this food. Use grams, or a measure the food declares.",
    ),
    "NUTRITION_RECIPE_MODERATION_NOT_REQUIRED": (
        409,
        "Only a recipe requesting platform visibility goes through moderation.",
    ),
    # Plans (spec 26.3)
    "NUTRITION_PLAN_NOT_FOUND": (404, "The nutrition plan was not found."),
    "NUTRITION_PLAN_VERSION_NOT_FOUND": (404, "The plan version was not found."),
    "NUTRITION_PLAN_DAY_NOT_FOUND": (404, "The plan day was not found."),
    "NUTRITION_PLAN_MEAL_NOT_FOUND": (404, "The plan meal was not found."),
    "NUTRITION_PLAN_ITEM_NOT_FOUND": (404, "The plan item was not found."),
    "NUTRITION_PLAN_TARGET_NOT_FOUND": (404, "The plan target was not found."),
    "NUTRITION_PLAN_STATE_INVALID": (409, "This action is not allowed in the plan's current state."),
    "NUTRITION_PLAN_VERSION_STATE_INVALID": (409, "This action is not allowed in the plan version's current state."),
    "NUTRITION_PLAN_VERSION_NOT_EDITABLE": (409, "Only a draft plan version can be changed. Start a new draft."),
    "NUTRITION_PLAN_DRAFT_ALREADY_OPEN": (409, "This plan already has an open draft version."),
    "NUTRITION_PLAN_VERSION_CONFLICT": (409, "The plan was modified elsewhere. Please refresh and try again."),
    "NUTRITION_PLAN_DAY_ALREADY_EXISTS": (409, "That day number is already defined for this plan version."),
    "NUTRITION_PLAN_DAY_OUT_OF_RANGE": (422, "That day number is outside the plan's declared duration."),
    "NUTRITION_PLAN_MEAL_ALREADY_EXISTS": (409, "That meal is already defined for this day."),
    "NUTRITION_PLAN_TARGET_ALREADY_EXISTS": (409, "That target is already set on this plan version."),
    "NUTRITION_PLAN_TARGET_INVALID": (422, "The target's values are inconsistent."),
    "NUTRITION_PLAN_ITEM_INVALID": (422, "The plan item's fields do not match its item type."),
    "NUTRITION_PLAN_RECIPE_NOT_PUBLISHED": (
        422,
        "Only a published recipe version can be added to a plan.",
    ),
    "NUTRITION_PLAN_CALCULATION_NOT_APPLICABLE": (
        422,
        "That calculation record belongs to a different engagement.",
    ),
    "NUTRITION_PLAN_NOT_VALIDATED": (
        409,
        "Run validation before publishing this plan version.",
    ),
    "NUTRITION_PLAN_VALIDATION_FAILED": (
        409,
        "This plan version has unresolved validation errors and cannot be published.",
    ),
    "NUTRITION_PLAN_NOT_CALCULABLE": (
        422,
        "This plan's nutrients could not be calculated. Check that every item resolves to a nutrient source.",
    ),
    "NUTRITION_PLAN_WITHDRAWAL_REASON_REQUIRED": (422, "Withdrawing a published plan version requires a reason."),
    # Platform (spec 26.5)
    "NUTRITION_RESOURCE_VERSION_CONFLICT": (409, "The resource was modified elsewhere. Please refresh and try again."),
    "PERMISSION_DENIED": (403, "You do not have permission to perform this action."),
}


class NutritionError(AppError):
    @classmethod
    def for_code(
        cls,
        code: str,
        message: str | None = None,
        *,
        fields: list[ErrorField] | None = None,
        details: dict | None = None,
    ) -> NutritionError:
        status_code, default_message = _REGISTRY.get(code, (400, "The request could not be completed."))
        return cls(
            code=code, message=message or default_message, status_code=status_code, fields=fields, details=details
        )
