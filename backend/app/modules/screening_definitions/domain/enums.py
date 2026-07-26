"""Enum value sets for the Screening Definitions module (agent-1 spec
sections 4-5, 11, 13, 15). Plain `str, Enum` classes, same convention as
every other module's `domain/enums.py` — values transcribed directly from
the spec's CHECK constraints so the Python-side and database-side
vocabularies never drift apart.
"""

from __future__ import annotations

from enum import Enum


class TemplateType(str, Enum):
    """Spec 15.1 `template_type` check."""

    PRE_CONSULTATION = "PRE_CONSULTATION"
    POST_BOOKING = "POST_BOOKING"
    NUTRITION_ASSESSMENT = "NUTRITION_ASSESSMENT"
    HEALTH_CAMPAIGN = "HEALTH_CAMPAIGN"
    FOLLOW_UP = "FOLLOW_UP"
    GENERAL_ASSESSMENT = "GENERAL_ASSESSMENT"


class OwnerType(str, Enum):
    """Spec 15.1 `owner_type` check."""

    PLATFORM = "PLATFORM"
    PROVIDER = "PROVIDER"
    INSTITUTION = "INSTITUTION"


class VersionStatus(str, Enum):
    """Spec 4.2 / 15.2 `status` check."""

    DRAFT = "DRAFT"
    IN_REVIEW = "IN_REVIEW"
    APPROVED = "APPROVED"
    PUBLISHED = "PUBLISHED"
    RETIRED = "RETIRED"
    REJECTED = "REJECTED"


# Spec section 5: DRAFT -> IN_REVIEW -> APPROVED -> PUBLISHED, with
# REJECTED looping back to DRAFT for correction and PUBLISHED -> RETIRED.
# A DRAFT may also go straight to PUBLISHED when the template doesn't
# require clinical approval (5.5) — `version_service.py` checks that
# precondition itself rather than encoding it here, since it depends on
# `requires_clinical_approval`, not just the current status.
VERSION_STATUS_TRANSITIONS: dict[str, frozenset[str]] = {
    VersionStatus.DRAFT.value: frozenset({VersionStatus.IN_REVIEW.value, VersionStatus.PUBLISHED.value}),
    VersionStatus.IN_REVIEW.value: frozenset({VersionStatus.APPROVED.value, VersionStatus.REJECTED.value}),
    VersionStatus.APPROVED.value: frozenset({VersionStatus.PUBLISHED.value}),
    VersionStatus.PUBLISHED.value: frozenset({VersionStatus.RETIRED.value}),
    VersionStatus.RETIRED.value: frozenset(),
    VersionStatus.REJECTED.value: frozenset({VersionStatus.IN_REVIEW.value}),
}

# Statuses an author may still mutate content on (spec 5.2: "Only DRAFT
# and, when explicitly returned for correction, REJECTED versions are
# editable").
EDITABLE_VERSION_STATUSES: frozenset[str] = frozenset({VersionStatus.DRAFT.value, VersionStatus.REJECTED.value})


class QuestionType(str, Enum):
    """Spec 4.4 / 15.4 `question_type` check."""

    SINGLE_CHOICE = "SINGLE_CHOICE"
    MULTIPLE_CHOICE = "MULTIPLE_CHOICE"
    YES_NO = "YES_NO"
    SHORT_TEXT = "SHORT_TEXT"
    LONG_TEXT = "LONG_TEXT"
    INTEGER = "INTEGER"
    DECIMAL = "DECIMAL"
    DATE = "DATE"
    TIME = "TIME"
    DATETIME = "DATETIME"
    SCALE = "SCALE"
    HEIGHT = "HEIGHT"
    WEIGHT = "WEIGHT"
    TEMPERATURE = "TEMPERATURE"
    BLOOD_PRESSURE = "BLOOD_PRESSURE"
    HEART_RATE = "HEART_RATE"
    OXYGEN_SATURATION = "OXYGEN_SATURATION"
    FILE_UPLOAD = "FILE_UPLOAD"
    IMAGE_UPLOAD = "IMAGE_UPLOAD"
    MEDICATION_LIST = "MEDICATION_LIST"
    CONDITION_LIST = "CONDITION_LIST"
    ALLERGY_LIST = "ALLERGY_LIST"


# Question types requiring >= 2 active options at submit-for-review time
# (spec 5.3 "Choice questions have fewer than the required number of
# options").
CHOICE_QUESTION_TYPES: frozenset[str] = frozenset({QuestionType.SINGLE_CHOICE.value, QuestionType.MULTIPLE_CHOICE.value})

# Question types whose answer is a single orderable scalar, i.e. eligible
# for GREATER_THAN/LESS_THAN/BETWEEN visibility/scoring comparisons.
# BLOOD_PRESSURE is deliberately excluded — its answer is a
# systolic/diastolic pair (spec 10.6), not a single comparable value.
ORDERABLE_QUESTION_TYPES: frozenset[str] = frozenset(
    {
        QuestionType.INTEGER.value,
        QuestionType.DECIMAL.value,
        QuestionType.DATE.value,
        QuestionType.TIME.value,
        QuestionType.DATETIME.value,
        QuestionType.SCALE.value,
        QuestionType.HEIGHT.value,
        QuestionType.WEIGHT.value,
        QuestionType.TEMPERATURE.value,
        QuestionType.HEART_RATE.value,
        QuestionType.OXYGEN_SATURATION.value,
    }
)

# Question types whose answer is a set of selected values, eligible for
# CONTAINS/IN/NOT_IN.
MULTI_VALUE_QUESTION_TYPES: frozenset[str] = frozenset(
    {
        QuestionType.MULTIPLE_CHOICE.value,
        QuestionType.MEDICATION_LIST.value,
        QuestionType.CONDITION_LIST.value,
        QuestionType.ALLERGY_LIST.value,
    }
)


class VisibilityTargetType(str, Enum):
    """Spec 11.1 / 15.6 `target_type` check."""

    SECTION = "SECTION"
    QUESTION = "QUESTION"


class ComparisonOperator(str, Enum):
    """Spec 11.1's supported comparisons list."""

    EQUALS = "EQUALS"
    NOT_EQUALS = "NOT_EQUALS"
    IN = "IN"
    NOT_IN = "NOT_IN"
    GREATER_THAN = "GREATER_THAN"
    GREATER_THAN_OR_EQUAL = "GREATER_THAN_OR_EQUAL"
    LESS_THAN = "LESS_THAN"
    LESS_THAN_OR_EQUAL = "LESS_THAN_OR_EQUAL"
    CONTAINS = "CONTAINS"
    IS_EMPTY = "IS_EMPTY"
    IS_NOT_EMPTY = "IS_NOT_EMPTY"
    BETWEEN = "BETWEEN"


# Comparisons that require the source question's answer to be orderable
# (numeric/date/scale) — anything else against, say, SHORT_TEXT or YES_NO
# is a type mismatch (spec 21.4 "numeric comparison against a text answer
# is rejected").
ORDERED_COMPARISONS: frozenset[str] = frozenset(
    {
        ComparisonOperator.GREATER_THAN.value,
        ComparisonOperator.GREATER_THAN_OR_EQUAL.value,
        ComparisonOperator.LESS_THAN.value,
        ComparisonOperator.LESS_THAN_OR_EQUAL.value,
        ComparisonOperator.BETWEEN.value,
    }
)

# Comparisons that only make sense against a multi-value answer.
MULTI_VALUE_COMPARISONS: frozenset[str] = frozenset(
    {ComparisonOperator.CONTAINS.value, ComparisonOperator.IN.value, ComparisonOperator.NOT_IN.value}
)

# Comparisons valid against any question type (presence checks, equality).
UNIVERSAL_COMPARISONS: frozenset[str] = frozenset(
    {
        ComparisonOperator.EQUALS.value,
        ComparisonOperator.NOT_EQUALS.value,
        ComparisonOperator.IS_EMPTY.value,
        ComparisonOperator.IS_NOT_EMPTY.value,
    }
)


class ConditionOperator(str, Enum):
    """Boolean group operator for a condition-tree node (spec 11.1, 13.1)."""

    AND = "AND"
    OR = "OR"
    NOT = "NOT"


class ConditionSourceType(str, Enum):
    """Spec 13.1 evaluation-rule condition `sourceType`. Visibility rules
    (11.1) have no `sourceType` field at all — every leaf implicitly
    references a question via `sourceQuestionCode`, equivalent to ANSWER.
    """

    ANSWER = "ANSWER"
    SCORE = "SCORE"
    PATIENT_CONTEXT = "PATIENT_CONTEXT"
    ASSIGNMENT_CONTEXT = "ASSIGNMENT_CONTEXT"


class ScoringAggregationMethod(str, Enum):
    """Spec 15.7 `aggregation_method` check."""

    SUM = "SUM"
    MAX = "MAX"
    MIN = "MIN"
    AVERAGE = "AVERAGE"
    COUNT = "COUNT"


class RuleCategory(str, Enum):
    """Spec 13.2 / 15.9 `rule_category` check."""

    EMERGENCY = "EMERGENCY"
    URGENT = "URGENT"
    STANDARD = "STANDARD"
    ADMINISTRATIVE = "ADMINISTRATIVE"
    ELIGIBILITY = "ELIGIBILITY"
    SCORING = "SCORING"
    FOLLOW_UP = "FOLLOW_UP"


class RuleActionType(str, Enum):
    """Spec 4.9 / 15.10 `action_type` check."""

    SET_PRIORITY = "SET_PRIORITY"
    ADD_FLAG = "ADD_FLAG"
    ADD_RECOMMENDATION = "ADD_RECOMMENDATION"
    REQUIRE_PROVIDER_REVIEW = "REQUIRE_PROVIDER_REVIEW"
    BLOCK_BOOKING = "BLOCK_BOOKING"
    ALLOW_BOOKING = "ALLOW_BOOKING"
    REQUIRE_EMERGENCY_ACKNOWLEDGEMENT = "REQUIRE_EMERGENCY_ACKNOWLEDGEMENT"
    REQUEST_FOLLOW_UP_QUESTIONNAIRE = "REQUEST_FOLLOW_UP_QUESTIONNAIRE"


class ApprovalDecision(str, Enum):
    """Spec 15.11 `decision` check."""

    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    CHANGES_REQUIRED = "CHANGES_REQUIRED"
