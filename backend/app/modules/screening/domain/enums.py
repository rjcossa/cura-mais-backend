"""Enum value sets for the Screening (evaluation/triage) module — Agent 3
of the Screening backend split (spec sections 5, 16). Plain `str, Enum`
classes, same convention as every other module's `domain/enums.py`;
values are transcribed directly from the spec's CHECK constraints so the
Python-side and database-side vocabularies never drift apart.
"""

from __future__ import annotations

from enum import Enum


class EvaluationStatus(str, Enum):
    """Spec 5.1 / 16.1 `status` check."""

    PENDING = "PENDING"
    PROCESSING = "PROCESSING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    REQUIRES_MANUAL_REVIEW = "REQUIRES_MANUAL_REVIEW"
    SUPERSEDED = "SUPERSEDED"


# Terminal statuses a superseded/failed evaluation can never leave.
TERMINAL_EVALUATION_STATUSES: frozenset[str] = frozenset(
    {EvaluationStatus.COMPLETED.value, EvaluationStatus.FAILED.value, EvaluationStatus.SUPERSEDED.value}
)

RETRYABLE_EVALUATION_STATUSES: frozenset[str] = frozenset(
    {EvaluationStatus.FAILED.value, EvaluationStatus.REQUIRES_MANUAL_REVIEW.value}
)


class Priority(str, Enum):
    """Spec 5.4 / 16.1 `overall_priority` check. Declared most-to-least
    severe — `PRIORITY_ORDER` below is this exact ordering and is what
    `domain/engine.py::resolve_outcome` uses to pick the most restrictive
    matched priority (spec section 8: "a lower-priority rule must not
    reduce an emergency outcome").
    """

    EMERGENCY = "EMERGENCY"
    URGENT = "URGENT"
    PRIORITY = "PRIORITY"
    STANDARD = "STANDARD"
    LOW = "LOW"
    UNDETERMINED = "UNDETERMINED"


PRIORITY_ORDER: tuple[str, ...] = (
    Priority.EMERGENCY.value,
    Priority.URGENT.value,
    Priority.PRIORITY.value,
    Priority.STANDARD.value,
    Priority.LOW.value,
    Priority.UNDETERMINED.value,
)


class BookingEligibility(str, Enum):
    """Spec 5.4 / 16.1 `booking_eligibility` check, ordered most-to-least
    restrictive — same role as `PRIORITY_ORDER` (spec section 8: "the most
    restrictive applicable action wins").
    """

    BLOCKED = "BLOCKED"
    REVIEW_REQUIRED = "REVIEW_REQUIRED"
    ALLOWED = "ALLOWED"
    UNDETERMINED = "UNDETERMINED"


BOOKING_ELIGIBILITY_ORDER: tuple[str, ...] = (
    BookingEligibility.BLOCKED.value,
    BookingEligibility.REVIEW_REQUIRED.value,
    BookingEligibility.ALLOWED.value,
    BookingEligibility.UNDETERMINED.value,
)


class OutcomeType(str, Enum):
    """Spec 5.4 / 16.4 `outcome_type` check."""

    TRIAGE_PRIORITY = "TRIAGE_PRIORITY"
    BOOKING_ELIGIBILITY = "BOOKING_ELIGIBILITY"
    PROVIDER_REVIEW = "PROVIDER_REVIEW"
    PATIENT_GUIDANCE = "PATIENT_GUIDANCE"
    FOLLOW_UP_REQUIREMENT = "FOLLOW_UP_REQUIREMENT"


class OutcomeSourceType(str, Enum):
    """Spec 16.4 `source_type` check."""

    AUTOMATED_RULE = "AUTOMATED_RULE"
    PROVIDER_REVIEW = "PROVIDER_REVIEW"
    ADMINISTRATIVE = "ADMINISTRATIVE"


class FlagSeverity(str, Enum):
    """Spec 16.5 `severity` check."""

    INFO = "INFO"
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"


class FlagStatus(str, Enum):
    """Spec 16.5 `status` check."""

    OPEN = "OPEN"
    ACKNOWLEDGED = "ACKNOWLEDGED"
    RESOLVED = "RESOLVED"
    DISMISSED = "DISMISSED"


class RecommendationAudience(str, Enum):
    """Spec 16.6 `audience` check."""

    PATIENT = "PATIENT"
    PROVIDER = "PROVIDER"
    BACK_OFFICE = "BACK_OFFICE"


class ProviderReviewStatus(str, Enum):
    """Spec 16.7 `status` check."""

    PENDING = "PENDING"
    IN_PROGRESS = "IN_PROGRESS"
    COMPLETED = "COMPLETED"
    CANCELLED = "CANCELLED"
    EXPIRED = "EXPIRED"


class ProviderReviewDecision(str, Enum):
    """Spec 5.7 / 16.7 `decision` check."""

    ACCEPT_AUTOMATED_OUTCOME = "ACCEPT_AUTOMATED_OUTCOME"
    UPGRADE_PRIORITY = "UPGRADE_PRIORITY"
    DOWNGRADE_PRIORITY = "DOWNGRADE_PRIORITY"
    REQUEST_MORE_INFORMATION = "REQUEST_MORE_INFORMATION"
    ALLOW_BOOKING = "ALLOW_BOOKING"
    BLOCK_BOOKING = "BLOCK_BOOKING"
    MARK_NOT_CLINICALLY_APPLICABLE = "MARK_NOT_CLINICALLY_APPLICABLE"
    REFER_TO_EMERGENCY_GUIDANCE = "REFER_TO_EMERGENCY_GUIDANCE"


# Decisions that count as an "override" of the automated outcome rather
# than a plain rubber-stamp — spec 11.4: "Comments are mandatory for
# overrides."
PROVIDER_REVIEW_OVERRIDE_DECISIONS: frozenset[str] = frozenset(
    {
        ProviderReviewDecision.UPGRADE_PRIORITY.value,
        ProviderReviewDecision.DOWNGRADE_PRIORITY.value,
        ProviderReviewDecision.BLOCK_BOOKING.value,
        ProviderReviewDecision.MARK_NOT_CLINICALLY_APPLICABLE.value,
        ProviderReviewDecision.REFER_TO_EMERGENCY_GUIDANCE.value,
    }
)


class RuleSourceType(str, Enum):
    """Spec section 17 "Supported source types"."""

    ANSWER = "ANSWER"
    SCORE = "SCORE"
    PATIENT_CONTEXT = "PATIENT_CONTEXT"
    ASSIGNMENT_CONTEXT = "ASSIGNMENT_CONTEXT"


class RuleConditionOperator(str, Enum):
    """Typed comparison operators the rule engine supports (spec section
    17 "Support typed comparisons" — the spec doesn't enumerate the exact
    operator vocabulary, so this is a reasonable, deliberately small, fill
    -in, matching the "no arbitrary scripting" mandate).
    """

    EQUALS = "EQUALS"
    NOT_EQUALS = "NOT_EQUALS"
    GREATER_THAN = "GREATER_THAN"
    GREATER_THAN_OR_EQUAL = "GREATER_THAN_OR_EQUAL"
    LESS_THAN = "LESS_THAN"
    LESS_THAN_OR_EQUAL = "LESS_THAN_OR_EQUAL"
    IN = "IN"
    NOT_IN = "NOT_IN"
    CONTAINS = "CONTAINS"
    IS_TRUE = "IS_TRUE"
    IS_FALSE = "IS_FALSE"
    IS_PRESENT = "IS_PRESENT"
    IS_ABSENT = "IS_ABSENT"


_NUMERIC_OPERATORS: frozenset[str] = frozenset(
    {
        RuleConditionOperator.GREATER_THAN.value,
        RuleConditionOperator.GREATER_THAN_OR_EQUAL.value,
        RuleConditionOperator.LESS_THAN.value,
        RuleConditionOperator.LESS_THAN_OR_EQUAL.value,
    }
)


class RuleGroupOperator(str, Enum):
    """Spec section 17 "Support boolean groups: AND, OR, NOT"."""

    AND = "AND"
    OR = "OR"
    NOT = "NOT"


class RuleActionType(str, Enum):
    """Actions a matched rule may apply (spec section 17's own action
    vocabulary isn't enumerated — filled in to cover every outcome/flag/
    recommendation concept sections 5.4-5.7 define).
    """

    SET_PRIORITY = "SET_PRIORITY"
    SET_BOOKING_ELIGIBILITY = "SET_BOOKING_ELIGIBILITY"
    ADD_FLAG = "ADD_FLAG"
    ADD_RECOMMENDATION = "ADD_RECOMMENDATION"
    REQUIRE_PROVIDER_REVIEW = "REQUIRE_PROVIDER_REVIEW"
    REQUIRE_EMERGENCY_ACKNOWLEDGEMENT = "REQUIRE_EMERGENCY_ACKNOWLEDGEMENT"


SUPPORTED_RULE_ACTION_TYPES: frozenset[str] = frozenset(item.value for item in RuleActionType)


class RespondentType(str, Enum):
    """Spec 16.9 `respondent_type` — who acknowledged emergency guidance.
    Only `PATIENT` is reachable today (see
    `infrastructure/identity_adapter.py` for the same self-only limitation
    Appointments already documented); `GUARDIAN`/`DEPENDANT_PROXY` are
    modelled for when dependant support exists.
    """

    PATIENT = "PATIENT"
    GUARDIAN = "GUARDIAN"
    DEPENDANT_PROXY = "DEPENDANT_PROXY"
