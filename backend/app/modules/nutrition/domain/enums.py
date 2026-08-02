"""Status and type vocabularies for the Nutrition module (spec sections 7-8).

The full spec vocabulary is declared up front for every dimension this
build's services actually construct, even values that aren't reachable
yet (e.g. `EXPIRED` engagement/assignment statuses, which need a
scheduled job — Iteration 8). Same rationale as every other module's
`domain/enums.py`: cheap to declare now, keeps DB CHECK constraints
spec-complete. Vocabularies for tables not built yet (plans, assignments,
meal logs, safety flags, referrals, ...) are not declared here — see
NUTRITION_MODULE_HANDOFF.md for what's deferred. Recipe vocabularies are
at the bottom of this file.
"""

from __future__ import annotations

from enum import StrEnum


class EngagementType(StrEnum):
    GENERAL_WELLNESS = "GENERAL_WELLNESS"
    CLINICAL_NUTRITION = "CLINICAL_NUTRITION"
    SPORTS_NUTRITION = "SPORTS_NUTRITION"
    PAEDIATRIC = "PAEDIATRIC"
    MATERNAL = "MATERNAL"
    WEIGHT_MANAGEMENT = "WEIGHT_MANAGEMENT"
    CHRONIC_CONDITION_SUPPORT = "CHRONIC_CONDITION_SUPPORT"
    OTHER = "OTHER"


class EngagementStatus(StrEnum):
    PROPOSED = "PROPOSED"
    PENDING_CONSENT = "PENDING_CONSENT"
    PENDING_INTAKE = "PENDING_INTAKE"
    ACTIVE = "ACTIVE"
    PAUSED = "PAUSED"
    COMPLETED = "COMPLETED"
    TERMINATED = "TERMINATED"
    EXPIRED = "EXPIRED"


# Terminal engagement statuses — no further writes (assessments, goals,
# measurements, care-team changes) are accepted once reached.
TERMINAL_ENGAGEMENT_STATUSES = frozenset(
    {EngagementStatus.COMPLETED, EngagementStatus.TERMINATED, EngagementStatus.EXPIRED}
)


class MemberType(StrEnum):
    PROVIDER = "PROVIDER"
    PATIENT = "PATIENT"
    DEPENDANT = "DEPENDANT"
    GUARDIAN = "GUARDIAN"
    INSTITUTION_USER = "INSTITUTION_USER"
    CARE_TEAM_USER = "CARE_TEAM_USER"


class MemberRole(StrEnum):
    PRIMARY_NUTRITIONIST = "PRIMARY_NUTRITIONIST"
    SUPERVISING_NUTRITIONIST = "SUPERVISING_NUTRITIONIST"
    ASSISTANT = "ASSISTANT"
    PATIENT = "PATIENT"
    GUARDIAN = "GUARDIAN"
    CARE_TEAM_VIEWER = "CARE_TEAM_VIEWER"
    CARE_COORDINATOR = "CARE_COORDINATOR"


class MemberStatus(StrEnum):
    PENDING = "PENDING"
    ACTIVE = "ACTIVE"
    REJECTED = "REJECTED"
    REVOKED = "REVOKED"
    EXPIRED = "EXPIRED"


class AssessmentType(StrEnum):
    INITIAL_INTAKE = "INITIAL_INTAKE"
    DIETARY_RECALL = "DIETARY_RECALL"
    FOOD_FREQUENCY = "FOOD_FREQUENCY"
    SPORTS_PERFORMANCE = "SPORTS_PERFORMANCE"
    HYDRATION = "HYDRATION"
    FOLLOW_UP = "FOLLOW_UP"
    PAEDIATRIC = "PAEDIATRIC"
    MATERNAL = "MATERNAL"
    CONDITION_SUPPORT = "CONDITION_SUPPORT"
    CUSTOM = "CUSTOM"


class AssessmentStatus(StrEnum):
    DRAFT = "DRAFT"
    IN_PROGRESS = "IN_PROGRESS"
    COMPLETED = "COMPLETED"
    SUPERSEDED = "SUPERSEDED"
    VOIDED = "VOIDED"


class FactCategory(StrEnum):
    FOOD_ALLERGY = "FOOD_ALLERGY"
    FOOD_INTOLERANCE = "FOOD_INTOLERANCE"
    DIETARY_PATTERN = "DIETARY_PATTERN"
    RELIGIOUS_RESTRICTION = "RELIGIOUS_RESTRICTION"
    ETHICAL_RESTRICTION = "ETHICAL_RESTRICTION"
    DISLIKED_FOOD = "DISLIKED_FOOD"
    PREFERRED_FOOD = "PREFERRED_FOOD"
    ACTIVITY_LEVEL = "ACTIVITY_LEVEL"
    TRAINING_LOAD = "TRAINING_LOAD"
    HYDRATION_PATTERN = "HYDRATION_PATTERN"
    FOOD_BUDGET = "FOOD_BUDGET"
    FOOD_ACCESS = "FOOD_ACCESS"
    COOKING_ACCESS = "COOKING_ACCESS"
    MEAL_TIMING = "MEAL_TIMING"
    SUPPLEMENT_USE = "SUPPLEMENT_USE"
    SLEEP_RECOVERY = "SLEEP_RECOVERY"
    REPORTED_SYMPTOM = "REPORTED_SYMPTOM"
    OTHER = "OTHER"


class FactValueType(StrEnum):
    BOOLEAN = "BOOLEAN"
    NUMBER = "NUMBER"
    TEXT = "TEXT"
    CODE = "CODE"
    DATE = "DATE"
    QUANTITY = "QUANTITY"
    RANGE = "RANGE"
    CODE_LIST = "CODE_LIST"
    OBJECT = "OBJECT"


class FactSourceType(StrEnum):
    PATIENT_DECLARED = "PATIENT_DECLARED"
    GUARDIAN_DECLARED = "GUARDIAN_DECLARED"
    NUTRITIONIST_OBSERVED = "NUTRITIONIST_OBSERVED"
    SCREENING_RESPONSE = "SCREENING_RESPONSE"
    MEDICAL_RECORD = "MEDICAL_RECORD"
    DEVICE = "DEVICE"
    INSTITUTION_IMPORT = "INSTITUTION_IMPORT"


class FactVerificationStatus(StrEnum):
    UNVERIFIED = "UNVERIFIED"
    PATIENT_CONFIRMED = "PATIENT_CONFIRMED"
    PROFESSIONALLY_REVIEWED = "PROFESSIONALLY_REVIEWED"
    CLINICALLY_VERIFIED = "CLINICALLY_VERIFIED"
    DISPUTED = "DISPUTED"
    SUPERSEDED = "SUPERSEDED"


class GoalType(StrEnum):
    WEIGHT_CHANGE = "WEIGHT_CHANGE"
    BODY_COMPOSITION = "BODY_COMPOSITION"
    PERFORMANCE = "PERFORMANCE"
    ENDURANCE = "ENDURANCE"
    STRENGTH = "STRENGTH"
    RECOVERY = "RECOVERY"
    HYDRATION = "HYDRATION"
    MEAL_REGULARITY = "MEAL_REGULARITY"
    DIETARY_DIVERSITY = "DIETARY_DIVERSITY"
    MEDICAL_NUTRITION_SUPPORT = "MEDICAL_NUTRITION_SUPPORT"
    GENERAL_WELLNESS = "GENERAL_WELLNESS"
    CUSTOM = "CUSTOM"


class GoalStatus(StrEnum):
    DRAFT = "DRAFT"
    PROPOSED = "PROPOSED"
    ACTIVE = "ACTIVE"
    PAUSED = "PAUSED"
    ACHIEVED = "ACHIEVED"
    NOT_ACHIEVED = "NOT_ACHIEVED"
    CANCELLED = "CANCELLED"
    SUPERSEDED = "SUPERSEDED"


TERMINAL_GOAL_STATUSES = frozenset(
    {GoalStatus.ACHIEVED, GoalStatus.NOT_ACHIEVED, GoalStatus.CANCELLED, GoalStatus.SUPERSEDED}
)


class MeasurementType(StrEnum):
    WEIGHT = "WEIGHT"
    HEIGHT = "HEIGHT"
    WAIST_CIRCUMFERENCE = "WAIST_CIRCUMFERENCE"
    HIP_CIRCUMFERENCE = "HIP_CIRCUMFERENCE"
    BODY_FAT_PERCENTAGE = "BODY_FAT_PERCENTAGE"
    LEAN_MASS = "LEAN_MASS"
    MUSCLE_MASS = "MUSCLE_MASS"
    HYDRATION_MARKER = "HYDRATION_MARKER"
    RESTING_ENERGY_ESTIMATE = "RESTING_ENERGY_ESTIMATE"
    TRAINING_DURATION = "TRAINING_DURATION"
    PERFORMANCE_METRIC = "PERFORMANCE_METRIC"
    BMI = "BMI"
    CUSTOM = "CUSTOM"


class MeasurementSourceType(StrEnum):
    CLIENT_REPORTED = "CLIENT_REPORTED"
    GUARDIAN_REPORTED = "GUARDIAN_REPORTED"
    NUTRITIONIST_MEASURED = "NUTRITIONIST_MEASURED"
    CLINICAL_RECORD_REFERENCE = "CLINICAL_RECORD_REFERENCE"
    DEVICE_IMPORTED = "DEVICE_IMPORTED"
    INSTITUTION_IMPORTED = "INSTITUTION_IMPORTED"
    CALCULATED = "CALCULATED"


class MeasurementVerificationStatus(StrEnum):
    UNVERIFIED = "UNVERIFIED"
    PENDING_REVIEW = "PENDING_REVIEW"
    VERIFIED = "VERIFIED"
    FLAGGED = "FLAGGED"
    REJECTED = "REJECTED"
    SUPERSEDED = "SUPERSEDED"


class ActorType(StrEnum):
    PATIENT = "PATIENT"
    PROVIDER = "PROVIDER"
    BACK_OFFICE = "BACK_OFFICE"
    SYSTEM = "SYSTEM"


class EntityType(StrEnum):
    """Discriminator for the single, polymorphic `nutrition_status_history`
    table (spec section 4.2 names one shared history table, unlike Orders'
    spec which named three separate ones)."""

    ENGAGEMENT = "ENGAGEMENT"
    ASSESSMENT = "ASSESSMENT"
    GOAL = "GOAL"


class AuditOutcome(StrEnum):
    SUCCESS = "SUCCESS"
    FAILURE = "FAILURE"
    DENIED = "DENIED"


class CalculationType(StrEnum):
    """Spec 23.8's `nutrition_calculation_type_check` vocabulary.

    `MEAL_NUTRIENTS`/`PLAN_NUTRIENTS` need the plan aggregate;
    `GOAL_PROGRESS`/`ADHERENCE_SUMMARY` need meal logs and adherence
    entries. `RECIPE_NUTRIENTS` is a special case worth understanding
    before "finishing" it: recipe nutrients **are** built, but they do not
    live in `nutrition_calculation_records`. That table is engagement-scoped
    (`engagement_id` NOT NULL) and single-valued, and a recipe is neither —
    it is a reusable artifact owned by a nutritionist, carrying a vector of
    nutrients. Recipe aggregation therefore lives on
    `nutrition_recipe_versions.nutrient_summary`; see
    `domain/recipe_nutrients.py`'s docstring for the full reasoning. All of
    these values stay declared for CHECK-constraint completeness — the same
    "declare full vocab, reach a subset" convention the rest of this module
    follows.
    """

    BMI = "BMI"
    BMR = "BMR"
    TDEE = "TDEE"
    ENERGY_TARGET = "ENERGY_TARGET"
    PROTEIN_TARGET = "PROTEIN_TARGET"
    CARBOHYDRATE_TARGET = "CARBOHYDRATE_TARGET"
    FAT_TARGET = "FAT_TARGET"
    HYDRATION_TARGET = "HYDRATION_TARGET"
    RECIPE_NUTRIENTS = "RECIPE_NUTRIENTS"
    MEAL_NUTRIENTS = "MEAL_NUTRIENTS"
    PLAN_NUTRIENTS = "PLAN_NUTRIENTS"
    GOAL_PROGRESS = "GOAL_PROGRESS"
    ADHERENCE_SUMMARY = "ADHERENCE_SUMMARY"
    CUSTOM = "CUSTOM"


class CalculationRecordStatus(StrEnum):
    COMPLETED = "COMPLETED"
    NOT_CALCULABLE = "NOT_CALCULABLE"
    FAILED = "FAILED"
    SUPERSEDED = "SUPERSEDED"


class CalculationReviewStatus(StrEnum):
    NOT_REQUIRED = "NOT_REQUIRED"
    PENDING = "PENDING"
    ACCEPTED = "ACCEPTED"
    OVERRIDDEN = "OVERRIDDEN"
    REJECTED = "REJECTED"


class CalculationReviewDecision(StrEnum):
    """Request-level decision vocabulary for spec 13.8's review endpoint.
    Maps onto `CalculationReviewStatus`, but is deliberately a separate type:
    the caller states an intent (`ACCEPT_WITH_OVERRIDE`), the record ends up
    in a state (`OVERRIDDEN`).
    """

    ACCEPT = "ACCEPT"
    ACCEPT_WITH_OVERRIDE = "ACCEPT_WITH_OVERRIDE"
    REJECT = "REJECT"


# A calculation whose result was safety-clamped, or which came back
# NOT_CALCULABLE/FAILED, is not safe to treat as advisory-and-final: spec
# 19.6 says results are "advisory until reviewed where policy requires
# professional review", and a clamp is precisely such a case. Everything
# else starts NOT_REQUIRED.
CALCULATION_REVIEW_REQUIRED_STATUSES = frozenset(
    {CalculationRecordStatus.NOT_CALCULABLE.value, CalculationRecordStatus.FAILED.value}
)


# --- Recipes (spec 15, 23.9) -------------------------------------------------


class RecipeStatus(StrEnum):
    """Template-level status. A template is the stable identity a
    nutritionist shares and reuses; its *content* lives in versions, which
    have their own lifecycle below.
    """

    ACTIVE = "ACTIVE"
    ARCHIVED = "ARCHIVED"


class RecipeVisibilityScope(StrEnum):
    """Who may read a recipe besides its owner (spec 15).

    `ORGANISATION` is declared but unreachable: there is no organisation or
    practice aggregate in this codebase for a nutritionist to belong to, so
    nothing can evaluate it. `PLATFORM` requires moderation approval — see
    `RecipeVersionStatus`.
    """

    PRIVATE = "PRIVATE"
    ORGANISATION = "ORGANISATION"
    PLATFORM = "PLATFORM"


class RecipeVersionStatus(StrEnum):
    """Version-level lifecycle (spec 15's recipe versioning and moderation).

    `DRAFT` is the only mutable state — ingredients, servings, and steps
    can only change there, which is what makes a published version's
    nutrient summary trustworthy. `PENDING_MODERATION` and
    `REJECTED` are only ever reached by a version whose template asks for
    `PLATFORM` visibility; a private recipe publishes straight from
    `DRAFT`, because there is nobody but its author to protect.
    """

    DRAFT = "DRAFT"
    PENDING_MODERATION = "PENDING_MODERATION"
    REJECTED = "REJECTED"
    PUBLISHED = "PUBLISHED"
    SUPERSEDED = "SUPERSEDED"
    ARCHIVED = "ARCHIVED"


MUTABLE_RECIPE_VERSION_STATUSES = frozenset({RecipeVersionStatus.DRAFT.value})
TERMINAL_RECIPE_VERSION_STATUSES = frozenset({RecipeVersionStatus.SUPERSEDED.value, RecipeVersionStatus.ARCHIVED.value})


class RecipeModerationDecision(StrEnum):
    APPROVE = "APPROVE"
    REJECT = "REJECT"


# --- Plans (spec 14, 23.10-23.12) --------------------------------------------


class PlanStatus(StrEnum):
    """Plan-level status. A plan is the stable identity a nutritionist keeps
    revising for one engagement; its *content* lives in versions, exactly as
    a recipe's does.
    """

    ACTIVE = "ACTIVE"
    ARCHIVED = "ARCHIVED"


class PlanType(StrEnum):
    """What kind of plan this is (spec 14.1). Deliberately the same
    vocabulary as `EngagementType` minus the values that describe a *care
    relationship* rather than a *plan* — a plan is not "general wellness",
    it is the structured eating pattern produced within such an engagement.
    """

    MEAL_PLAN = "MEAL_PLAN"
    THERAPEUTIC = "THERAPEUTIC"
    SPORTS = "SPORTS"
    WEIGHT_MANAGEMENT = "WEIGHT_MANAGEMENT"
    MATERNAL = "MATERNAL"
    PAEDIATRIC = "PAEDIATRIC"
    OTHER = "OTHER"


class PlanVersionStatus(StrEnum):
    """Version-level lifecycle (spec 14, 16.1).

    `DRAFT` is the only mutable state — days, meals, items, alternatives and
    targets can change there and nowhere else, which is what makes a
    `PUBLISHED` version's nutrient summary and validation result mean
    something. A published version is never edited: publishing a later
    version supersedes it, so a patient already following version 1 keeps
    seeing version 1.

    `PENDING_REVIEW`/`REJECTED` exist for the Iteration 5 review workflow.
    This iteration reaches them (`submit_for_review`, `reject`) but the
    reviewer-assignment queue itself is Iteration 5's.

    `WITHDRAWN` is for a published version pulled back for safety — distinct
    from `SUPERSEDED`, which means "a newer version replaced it normally".
    Conflating them would lose exactly the distinction a safety recall needs.
    """

    DRAFT = "DRAFT"
    PENDING_REVIEW = "PENDING_REVIEW"
    REJECTED = "REJECTED"
    PUBLISHED = "PUBLISHED"
    SUPERSEDED = "SUPERSEDED"
    WITHDRAWN = "WITHDRAWN"


MUTABLE_PLAN_VERSION_STATUSES = frozenset({PlanVersionStatus.DRAFT.value})
TERMINAL_PLAN_VERSION_STATUSES = frozenset(
    {PlanVersionStatus.SUPERSEDED.value, PlanVersionStatus.WITHDRAWN.value, PlanVersionStatus.REJECTED.value}
)


class PlanReviewDecision(StrEnum):
    APPROVE = "APPROVE"
    REJECT = "REJECT"


class PlanTargetSourceType(StrEnum):
    """Where a plan target's numbers came from.

    `CALCULATION` targets carry a real FK to `nutrition_calculation_records`,
    which is what makes "this plan's protein target came from this formula,
    these inputs, and this professional's override" answerable — copying the
    number alone would lose the provenance the calculation engine exists to
    provide. `MANUAL` is for a target a professional set outright, with no
    calculation behind it.
    """

    CALCULATION = "CALCULATION"
    MANUAL = "MANUAL"


class PlanItemType(StrEnum):
    """What a meal item points at.

    `RECIPE` items reference a **specific published recipe version**, never
    the template — a later edit to the recipe must not silently restate a
    plan a patient is already following. `FOOD` references the Food
    Catalogue directly for a single ingredient eaten as-is. `FREE_TEXT` is
    an instruction with no structured food behind it ("a glass of water"),
    and contributes nothing to the nutrient summary by construction.
    """

    RECIPE = "RECIPE"
    FOOD = "FOOD"
    FREE_TEXT = "FREE_TEXT"


class PlanMealCode(StrEnum):
    BREAKFAST = "BREAKFAST"
    MORNING_SNACK = "MORNING_SNACK"
    LUNCH = "LUNCH"
    AFTERNOON_SNACK = "AFTERNOON_SNACK"
    DINNER = "DINNER"
    EVENING_SNACK = "EVENING_SNACK"
    PRE_WORKOUT = "PRE_WORKOUT"
    POST_WORKOUT = "POST_WORKOUT"
    OTHER = "OTHER"


class PlanValidationStatus(StrEnum):
    """Result of the most recent validation run on a version.

    `NOT_RUN` and `FAILED` both block publication; `PASSED_WITH_WARNINGS`
    does not. The distinction matters: a warning is a professional judgement
    call ("this is 12% below the energy target"), whereas an error is a
    statement that the plan cannot be safely given to *this* patient (an
    allergen they react to, a recipe version that is no longer published).
    """

    NOT_RUN = "NOT_RUN"
    PASSED = "PASSED"
    PASSED_WITH_WARNINGS = "PASSED_WITH_WARNINGS"
    FAILED = "FAILED"


PUBLISHABLE_PLAN_VALIDATION_STATUSES = frozenset(
    {PlanValidationStatus.PASSED.value, PlanValidationStatus.PASSED_WITH_WARNINGS.value}
)


class PlanFindingSeverity(StrEnum):
    INFO = "INFO"
    WARNING = "WARNING"
    ERROR = "ERROR"
