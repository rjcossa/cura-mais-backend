"""The scoring and rule engine (spec sections 7, 17, and the "Core Domain
Concepts" in section 5). Pure, framework-free functions — no I/O, no
database access, deterministic given the same inputs, matching spec
section 17's own requirement: "Be side-effect free during rule
calculation. Apply side effects only after a complete evaluation result
is resolved."

`application/evaluation_service.py` is the only caller: it loads the
definition/snapshot (I/O), calls `calculate_scores` then `evaluate_rules`
then `resolve_outcome` (all pure), and only *then* persists anything.

A `RuleEngineError` raised by either `evaluate_rules` or `calculate_scores`
means the definition or response is structurally unusable (an unsupported
action/operator, a type mismatch, an unsupported aggregation) — the
caller must treat the whole evaluation as failed-safe
(`REQUIRES_MANUAL_REVIEW`), never fall back to a default priority (spec
section 4 principle 5-6: "must fail safely... a failed evaluation must
not be treated as low risk").
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from app.modules.screening.domain.definitions import (
    EvaluationDefinition,
    EvaluationRule,
    RuleCondition,
    RuleConditionGroup,
    ScoringDimension,
)
from app.modules.screening.domain.enums import (
    BOOKING_ELIGIBILITY_ORDER,
    PRIORITY_ORDER,
    SUPPORTED_RULE_ACTION_TYPES,
    BookingEligibility,
    Priority,
    RuleActionType,
    RuleConditionOperator,
    RuleGroupOperator,
    RuleSourceType,
)

_MISSING = object()

_NUMERIC_OPERATORS = frozenset(
    {
        RuleConditionOperator.GREATER_THAN.value,
        RuleConditionOperator.GREATER_THAN_OR_EQUAL.value,
        RuleConditionOperator.LESS_THAN.value,
        RuleConditionOperator.LESS_THAN_OR_EQUAL.value,
    }
)


class RuleEngineError(Exception):
    def __init__(self, message: str, *, reason_code: str = "SCREENING_EVALUATION_RULE_INVALID") -> None:
        super().__init__(message)
        self.reason_code = reason_code


# --- Rule matching -----------------------------------------------------


@dataclass(slots=True, frozen=True)
class RuleEvalContext:
    answers: dict[str, Any] = field(default_factory=dict)
    scores: dict[str, float] = field(default_factory=dict)
    patient_context: dict[str, Any] = field(default_factory=dict)
    assignment_context: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True, frozen=True)
class RuleMatchResult:
    rule_code: str
    rule_category: str
    evaluation_order: int
    matched: bool
    matched_conditions: list[dict[str, Any]]
    applied_actions: list[dict[str, Any]]


def _matches_declared_type(value: Any, value_type: str) -> bool:
    if value_type == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if value_type == "boolean":
        return isinstance(value, bool)
    if value_type == "string":
        return isinstance(value, str)
    raise RuleEngineError(f"Unsupported condition value_type '{value_type}'")


def _resolve_reference(source_type: str, reference: str, ctx: RuleEvalContext) -> Any:
    if source_type == RuleSourceType.ANSWER.value:
        return ctx.answers.get(reference, _MISSING)
    if source_type == RuleSourceType.SCORE.value:
        return ctx.scores.get(reference, _MISSING)
    if source_type == RuleSourceType.PATIENT_CONTEXT.value:
        return ctx.patient_context.get(reference, _MISSING)
    if source_type == RuleSourceType.ASSIGNMENT_CONTEXT.value:
        return ctx.assignment_context.get(reference, _MISSING)
    raise RuleEngineError(f"Unsupported condition source_type '{source_type}'")


def _evaluate_condition(cond: RuleCondition, ctx: RuleEvalContext) -> tuple[bool, dict[str, Any]]:
    actual = _resolve_reference(cond.source_type, cond.reference, ctx)
    op = cond.operator
    present = actual is not _MISSING and actual is not None

    if op == RuleConditionOperator.IS_PRESENT.value:
        matched = present
    elif op == RuleConditionOperator.IS_ABSENT.value:
        matched = not present
    elif not present:
        # Every remaining operator requires an actual value. A missing/
        # unanswered question simply fails to match — not a system error.
        matched = False
    else:
        if not _matches_declared_type(actual, cond.value_type):
            raise RuleEngineError(
                f"Type mismatch evaluating '{cond.reference}': expected {cond.value_type}, got {type(actual).__name__}",
                reason_code="SCREENING_EVALUATION_RULE_INVALID",
            )
        if op == RuleConditionOperator.IS_TRUE.value:
            matched = actual is True
        elif op == RuleConditionOperator.IS_FALSE.value:
            matched = actual is False
        elif op == RuleConditionOperator.EQUALS.value:
            matched = actual == cond.value
        elif op == RuleConditionOperator.NOT_EQUALS.value:
            matched = actual != cond.value
        elif op in _NUMERIC_OPERATORS:
            if not _matches_declared_type(cond.value, "number"):
                raise RuleEngineError(f"Non-numeric comparison value for operator '{op}' on '{cond.reference}'")
            if op == RuleConditionOperator.GREATER_THAN.value:
                matched = actual > cond.value
            elif op == RuleConditionOperator.GREATER_THAN_OR_EQUAL.value:
                matched = actual >= cond.value
            elif op == RuleConditionOperator.LESS_THAN.value:
                matched = actual < cond.value
            else:
                matched = actual <= cond.value
        elif op in (RuleConditionOperator.IN.value, RuleConditionOperator.NOT_IN.value):
            if not isinstance(cond.value, (list, tuple, set)):
                raise RuleEngineError(f"Operator '{op}' on '{cond.reference}' requires a list of values")
            matched = (actual in cond.value) if op == RuleConditionOperator.IN.value else (actual not in cond.value)
        elif op == RuleConditionOperator.CONTAINS.value:
            if not isinstance(actual, (list, tuple, set)):
                raise RuleEngineError(f"Operator CONTAINS on '{cond.reference}' requires a multi-value answer")
            matched = cond.value in actual
        else:
            raise RuleEngineError(f"Unsupported condition operator '{op}'")

    detail = {
        "sourceType": cond.source_type,
        "reference": cond.reference,
        "operator": op,
        "expected": cond.value,
        "actual": None if actual is _MISSING else actual,
        "matched": matched,
    }
    return matched, detail


def _evaluate_node(node: RuleCondition | RuleConditionGroup, ctx: RuleEvalContext) -> tuple[bool, list[dict[str, Any]]]:
    if isinstance(node, RuleCondition):
        matched, detail = _evaluate_condition(node, ctx)
        return matched, [detail]

    if not isinstance(node, RuleConditionGroup):
        raise RuleEngineError(f"Unsupported condition node type '{type(node).__name__}'")

    child_results = [_evaluate_node(child, ctx) for child in node.conditions]
    leaves: list[dict[str, Any]] = []
    for _, child_leaves in child_results:
        leaves.extend(child_leaves)
    child_matches = [matched for matched, _ in child_results]

    if node.operator == RuleGroupOperator.AND.value:
        group_matched = all(child_matches) if child_matches else True
    elif node.operator == RuleGroupOperator.OR.value:
        group_matched = any(child_matches) if child_matches else False
    elif node.operator == RuleGroupOperator.NOT.value:
        if len(child_matches) != 1:
            raise RuleEngineError("A NOT condition group must have exactly one child condition")
        group_matched = not child_matches[0]
    else:
        raise RuleEngineError(f"Unsupported condition group operator '{node.operator}'")

    return group_matched, leaves


def evaluate_rules(rules: list[EvaluationRule], ctx: RuleEvalContext) -> list[RuleMatchResult]:
    """Evaluates every rule in deterministic priority order (ascending
    `priority`, then `code` as a stable tiebreaker). Once a matched rule
    with `stop_on_match=True` fires, later rules are still evaluated and
    recorded (spec: "Record every evaluated rule") but their actions are
    not applied (spec: "Apply stop-processing policy" — a lower-priority
    rule must not alter an already-restricted outcome).
    """
    sorted_rules = sorted(rules, key=lambda r: (r.priority, r.code))
    stopped = False
    results: list[RuleMatchResult] = []

    for order, rule in enumerate(sorted_rules, start=1):
        matched, leaves = _evaluate_node(rule.condition, ctx)
        applied_actions: list[dict[str, Any]] = []
        if matched and not stopped:
            for action in rule.actions:
                if action.action_type not in SUPPORTED_RULE_ACTION_TYPES:
                    raise RuleEngineError(
                        f"Unsupported action type '{action.action_type}' on rule '{rule.code}'",
                        reason_code="SCREENING_EVALUATION_UNSUPPORTED_ACTION",
                    )
                applied_actions.append({"actionType": action.action_type, "parameters": dict(action.parameters)})
            if rule.stop_on_match:
                stopped = True

        results.append(
            RuleMatchResult(
                rule_code=rule.code,
                rule_category=rule.category,
                evaluation_order=order,
                matched=matched,
                matched_conditions=leaves,
                applied_actions=applied_actions,
            )
        )

    return results


# --- Scoring -------------------------------------------------------------


@dataclass(slots=True, frozen=True)
class ScoreCalculationResult:
    dimension_code: str
    raw_score: float
    normalised_score: float
    minimum_score: float | None
    maximum_score: float | None
    contribution_details: list[dict[str, Any]]
    calculation_version: str


def calculate_scores(
    dimensions: list[ScoringDimension], answers: dict[str, Any], *, calculation_version: str
) -> list[ScoreCalculationResult]:
    results: list[ScoreCalculationResult] = []
    for dimension in dimensions:
        matched = []
        for contribution in dimension.contributions:
            answer_value = answers.get(contribution.question_code, _MISSING)
            if answer_value is _MISSING:
                continue
            if isinstance(answer_value, (list, tuple, set)):
                if contribution.match_value in answer_value:
                    matched.append(contribution)
            elif answer_value == contribution.match_value:
                matched.append(contribution)

        if not matched:
            raw_score = dimension.default_score
        elif dimension.aggregation == "SUM":
            raw_score = sum(c.points for c in matched)
        elif dimension.aggregation == "MAX":
            raw_score = max(c.points for c in matched)
        else:
            raise RuleEngineError(
                f"Unsupported scoring aggregation '{dimension.aggregation}' on dimension '{dimension.code}'"
            )

        normalised = raw_score
        if dimension.min_score is not None:
            normalised = max(normalised, dimension.min_score)
        if dimension.max_score is not None:
            normalised = min(normalised, dimension.max_score)

        results.append(
            ScoreCalculationResult(
                dimension_code=dimension.code,
                raw_score=raw_score,
                normalised_score=normalised,
                minimum_score=dimension.min_score,
                maximum_score=dimension.max_score,
                contribution_details=[
                    {"questionCode": c.question_code, "answerValue": c.match_value, "points": c.points} for c in matched
                ],
                calculation_version=calculation_version,
            )
        )
    return results


# --- Outcome resolution ----------------------------------------------------


@dataclass(slots=True, frozen=True)
class FlagResult:
    code: str
    severity: str
    source_rule_code: str | None


@dataclass(slots=True, frozen=True)
class RecommendationResult:
    code: str
    audience: str
    message_template_code: str
    priority: int
    source_rule_code: str | None


@dataclass(slots=True, frozen=True)
class ResolvedOutcome:
    priority: str
    priority_source_rule_code: str | None
    booking_eligibility: str
    booking_source_rule_code: str | None
    provider_review_required: bool
    provider_review_source_rule_code: str | None
    emergency_acknowledgement_required: bool
    flags: list[FlagResult]
    recommendations: list[RecommendationResult]


def resolve_outcome(rule_matches: list[RuleMatchResult], definition: EvaluationDefinition) -> ResolvedOutcome:
    """Combines every applied action across every matched rule into one
    outcome (spec section 8 "Outcome Precedence"): the most severe
    `SET_PRIORITY` wins, the most restrictive `SET_BOOKING_ELIGIBILITY`
    wins, and reaching `EMERGENCY` always forces `BLOCKED` booking plus a
    required emergency acknowledgement — a deterministic floor (not a
    hidden heuristic) that a lower-priority rule's actions can never loosen,
    matching spec section 4 principle 4 ("emergency rules must take
    precedence") and principle 7 ("patient-facing emergency guidance must
    be immediately available").
    """
    priority_candidates: list[tuple[str, str]] = []
    booking_candidates: list[tuple[str, str]] = []
    provider_review_required = False
    provider_review_source: str | None = None
    emergency_ack_required = False
    flags: list[FlagResult] = []
    recommendations: list[RecommendationResult] = []

    for match in rule_matches:
        for action in match.applied_actions:
            action_type = action["actionType"]
            params = action["parameters"]
            if action_type == RuleActionType.SET_PRIORITY.value:
                priority_candidates.append((params["priority"], match.rule_code))
            elif action_type == RuleActionType.SET_BOOKING_ELIGIBILITY.value:
                booking_candidates.append((params["bookingEligibility"], match.rule_code))
            elif action_type == RuleActionType.ADD_FLAG.value:
                flags.append(
                    FlagResult(
                        code=params["code"], severity=params.get("severity", "MEDIUM"), source_rule_code=match.rule_code
                    )
                )
            elif action_type == RuleActionType.ADD_RECOMMENDATION.value:
                recommendations.append(
                    RecommendationResult(
                        code=params["code"],
                        audience=params.get("audience", "PATIENT"),
                        message_template_code=params["messageTemplateCode"],
                        priority=params.get("priority", 0),
                        source_rule_code=match.rule_code,
                    )
                )
            elif action_type == RuleActionType.REQUIRE_PROVIDER_REVIEW.value:
                provider_review_required = True
                provider_review_source = match.rule_code
            elif action_type == RuleActionType.REQUIRE_EMERGENCY_ACKNOWLEDGEMENT.value:
                emergency_ack_required = True

    if priority_candidates:
        priority, priority_source = min(priority_candidates, key=lambda c: PRIORITY_ORDER.index(c[0]))
    else:
        priority, priority_source = definition.default_priority, None

    if booking_candidates:
        booking, booking_source = min(booking_candidates, key=lambda c: BOOKING_ELIGIBILITY_ORDER.index(c[0]))
    else:
        booking, booking_source = definition.default_booking_eligibility, None

    if priority == Priority.EMERGENCY.value:
        booking = BookingEligibility.BLOCKED.value
        emergency_ack_required = True

    return ResolvedOutcome(
        priority=priority,
        priority_source_rule_code=priority_source,
        booking_eligibility=booking,
        booking_source_rule_code=booking_source,
        provider_review_required=provider_review_required,
        provider_review_source_rule_code=provider_review_source,
        emergency_acknowledgement_required=emergency_ack_required,
        flags=flags,
        recommendations=recommendations,
    )
