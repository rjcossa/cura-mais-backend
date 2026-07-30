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

from enum import Enum


class EngagementType(str, Enum):
    GENERAL_WELLNESS = "GENERAL_WELLNESS"
    CLINICAL_NUTRITION = "CLINICAL_NUTRITION"
    SPORTS_NUTRITION = "SPORTS_NUTRITION"
    PAEDIATRIC = "PAEDIATRIC"
    MATERNAL = "MATERNAL"
    WEIGHT_MANAGEMENT = "WEIGHT_MANAGEMENT"
    CHRONIC_CONDITION_SUPPORT = "CHRONIC_CONDITION_SUPPORT"
    OTHER = "OTHER"


class EngagementStatus(str, Enum):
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
TERMINAL_ENGAGEMENT_STATUSES = frozenset({EngagementStatus.COMPLETED, EngagementStatus.TERMINATED, EngagementStatus.EXPIRED})


class MemberType(str, Enum):
    PROVIDER = "PROVIDER"
    PATIENT = "PATIENT"
    DEPENDANT = "DEPENDANT"
    GUARDIAN = "GUARDIAN"
    INSTITUTION_USER = "INSTITUTION_USER"
    CARE_TEAM_USER = "CARE_TEAM_USER"


class MemberRole(str, Enum):
    PRIMARY_NUTRITIONIST = "PRIMARY_NUTRITIONIST"
    SUPERVISING_NUTRITIONIST = "SUPERVISING_NUTRITIONIST"
    ASSISTANT = "ASSISTANT"
    PATIENT = "PATIENT"
    GUARDIAN = "GUARDIAN"
    CARE_TEAM_VIEWER = "CARE_TEAM_VIEWER"
    CARE_COORDINATOR = "CARE_COORDINATOR"


class MemberStatus(str, Enum):
    PENDING = "PENDING"
    ACTIVE = "ACTIVE"
    REJECTED = "REJECTED"
    REVOKED = "REVOKED"
    EXPIRED = "EXPIRED"


class AssessmentType(str, Enum):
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


class AssessmentStatus(str, Enum):
    DRAFT = "DRAFT"
    IN_PROGRESS = "IN_PROGRESS"
    COMPLETED = "COMPLETED"
    SUPERSEDED = "SUPERSEDED"
    VOIDED = "VOIDED"


class FactCategory(str, Enum):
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


class FactValueType(str, Enum):
    BOOLEAN = "BOOLEAN"
    NUMBER = "NUMBER"
    TEXT = "TEXT"
    CODE = "CODE"
    DATE = "DATE"
    QUANTITY = "QUANTITY"
    RANGE = "RANGE"
    CODE_LIST = "CODE_LIST"
    OBJECT = "OBJECT"


class FactSourceType(str, Enum):
    PATIENT_DECLARED = "PATIENT_DECLARED"
    GUARDIAN_DECLARED = "GUARDIAN_DECLARED"
    NUTRITIONIST_OBSERVED = "NUTRITIONIST_OBSERVED"
    SCREENING_RESPONSE = "SCREENING_RESPONSE"
    MEDICAL_RECORD = "MEDICAL_RECORD"
    DEVICE = "DEVICE"
    INSTITUTION_IMPORT = "INSTITUTION_IMPORT"


class FactVerificationStatus(str, Enum):
    UNVERIFIED = "UNVERIFIED"
    PATIENT_CONFIRMED = "PATIENT_CONFIRMED"
    PROFESSIONALLY_REVIEWED = "PROFESSIONALLY_REVIEWED"
    CLINICALLY_VERIFIED = "CLINICALLY_VERIFIED"
    DISPUTED = "DISPUTED"
    SUPERSEDED = "SUPERSEDED"


class GoalType(str, Enum):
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


class GoalStatus(str, Enum):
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


class MeasurementType(str, Enum):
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


class MeasurementSourceType(str, Enum):
    CLIENT_REPORTED = "CLIENT_REPORTED"
    GUARDIAN_REPORTED = "GUARDIAN_REPORTED"
    NUTRITIONIST_MEASURED = "NUTRITIONIST_MEASURED"
    CLINICAL_RECORD_REFERENCE = "CLINICAL_RECORD_REFERENCE"
    DEVICE_IMPORTED = "DEVICE_IMPORTED"
    INSTITUTION_IMPORTED = "INSTITUTION_IMPORTED"
    CALCULATED = "CALCULATED"


class MeasurementVerificationStatus(str, Enum):
    UNVERIFIED = "UNVERIFIED"
    PENDING_REVIEW = "PENDING_REVIEW"
    VERIFIED = "VERIFIED"
    FLAGGED = "FLAGGED"
    REJECTED = "REJECTED"
    SUPERSEDED = "SUPERSEDED"


class ActorType(str, Enum):
    PATIENT = "PATIENT"
    PROVIDER = "PROVIDER"
    BACK_OFFICE = "BACK_OFFICE"
    SYSTEM = "SYSTEM"


class EntityType(str, Enum):
    """Discriminator for the single, polymorphic `nutrition_status_history`
    table (spec section 4.2 names one shared history table, unlike Orders'
    spec which named three separate ones)."""

    ENGAGEMENT = "ENGAGEMENT"
    ASSESSMENT = "ASSESSMENT"
    GOAL = "GOAL"


class AuditOutcome(str, Enum):
    SUCCESS = "SUCCESS"
    FAILURE = "FAILURE"
    DENIED = "DENIED"


class CalculationType(str, Enum):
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


class CalculationRecordStatus(str, Enum):
    COMPLETED = "COMPLETED"
    NOT_CALCULABLE = "NOT_CALCULABLE"
    FAILED = "FAILED"
    SUPERSEDED = "SUPERSEDED"


class CalculationReviewStatus(str, Enum):
    NOT_REQUIRED = "NOT_REQUIRED"
    PENDING = "PENDING"
    ACCEPTED = "ACCEPTED"
    OVERRIDDEN = "OVERRIDDEN"
    REJECTED = "REJECTED"


class CalculationReviewDecision(str, Enum):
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


class RecipeStatus(str, Enum):
    """Template-level status. A template is the stable identity a
    nutritionist shares and reuses; its *content* lives in versions, which
    have their own lifecycle below.
    """

    ACTIVE = "ACTIVE"
    ARCHIVED = "ARCHIVED"


class RecipeVisibilityScope(str, Enum):
    """Who may read a recipe besides its owner (spec 15).

    `ORGANISATION` is declared but unreachable: there is no organisation or
    practice aggregate in this codebase for a nutritionist to belong to, so
    nothing can evaluate it. `PLATFORM` requires moderation approval — see
    `RecipeVersionStatus`.
    """

    PRIVATE = "PRIVATE"
    ORGANISATION = "ORGANISATION"
    PLATFORM = "PLATFORM"


class RecipeVersionStatus(str, Enum):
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
TERMINAL_RECIPE_VERSION_STATUSES = frozenset(
    {RecipeVersionStatus.SUPERSEDED.value, RecipeVersionStatus.ARCHIVED.value}
)


class RecipeModerationDecision(str, Enum):
    APPROVE = "APPROVE"
    REJECT = "REJECT"
