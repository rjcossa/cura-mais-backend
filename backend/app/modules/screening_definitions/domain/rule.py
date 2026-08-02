"""Pure, framework-free validation for declarative condition trees and
evaluation-rule graphs (spec sections 11, 13, 17.1-11.2, 21.4, 21.6).

Every function here takes plain dicts/sets (already parsed from the
Pydantic request schema) and returns data — never raises `AppError` and
never touches the database — so it can be unit tested directly, and so
`application/*_service.py` can decide per call site whether a failure
becomes an immediately-raised error (single-rule mutation endpoints) or
one entry in an aggregated `{valid, errors, warnings}` response (spec
8.4's version-validation endpoint).

This is also the module's actual defence against "no arbitrary executable
expression" (spec 13.3): a condition tree is only ever inspected for its
`operator`/`conditions`/`comparison`/`value` keys against a fixed
whitelist. Nothing here ever calls `eval`/`exec` or imports the tree as
code, so anything outside the whitelist simply fails validation rather
than executing.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterator
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from app.modules.screening_definitions.domain.enums import (
    CHOICE_QUESTION_TYPES,
    MULTI_VALUE_COMPARISONS,
    MULTI_VALUE_QUESTION_TYPES,
    ORDERABLE_QUESTION_TYPES,
    ORDERED_COMPARISONS,
    UNIVERSAL_COMPARISONS,
    ComparisonOperator,
    ConditionOperator,
    ConditionSourceType,
    RuleCategory,
    VisibilityTargetType,
)

if TYPE_CHECKING:
    from app.modules.screening_definitions.domain.models import (
        ScreeningEvaluationRule,
        ScreeningQuestion,
        ScreeningQuestionOption,
        ScreeningRuleAction,
        ScreeningRuleCondition,
        ScreeningScoringDimension,
        ScreeningScoringRule,
        ScreeningSection,
        ScreeningTemplateVersion,
        ScreeningVisibilityRule,
    )

_GROUP_OPERATORS = frozenset(o.value for o in ConditionOperator)
_COMPARISONS = frozenset(c.value for c in ComparisonOperator)
_SOURCE_TYPES = frozenset(s.value for s in ConditionSourceType)


@dataclass(slots=True)
class ValidationIssue:
    code: str
    message: str
    path: str | None = None


def is_group_node(node: Any) -> bool:
    return isinstance(node, dict) and node.get("operator") in _GROUP_OPERATORS


def iter_leaves(node: Any, *, path: str = "") -> Iterator[tuple[dict, str]]:
    """Yields every leaf condition (`(leaf_dict, path)`) in a condition
    tree, recursing through AND/OR/NOT group nodes.
    """
    if not isinstance(node, dict):
        return
    if is_group_node(node):
        conditions = node.get("conditions")
        if not isinstance(conditions, list):
            return
        for i, child in enumerate(conditions):
            yield from iter_leaves(child, path=f"{path}.conditions[{i}]" if path else f"conditions[{i}]")
        return
    yield node, path or "conditions[0]"


def validate_tree_shape(
    node: Any, *, path: str = "$", error_code: str = "SCREENING_VISIBILITY_RULE_INVALID"
) -> list[ValidationIssue]:
    """Structural validation only: every group node has a recognised
    operator and a non-empty `conditions` list (exactly one for NOT), and
    every leaf has a `comparison` from the fixed whitelist. Does not
    resolve question codes or types — see `validate_leaf_reference`.
    """
    issues: list[ValidationIssue] = []
    if not isinstance(node, dict):
        return [ValidationIssue(error_code, "The condition expression must be an object.", path)]

    # A node is a *group* whenever it was authored with a non-null
    # `operator` or `conditions` value — not merely whenever those keys
    # are *present*, since a `RuleConditionNode.model_dump()` leaf always
    # includes every field (as `None`) regardless of which ones were
    # actually set (Pydantic dumps the full field set by default).
    if node.get("operator") is not None or node.get("conditions") is not None:
        operator = node.get("operator")
        conditions = node.get("conditions")
        if operator not in _GROUP_OPERATORS:
            issues.append(ValidationIssue(error_code, f"Unsupported condition operator '{operator}'.", path))
            return issues
        if not isinstance(conditions, list) or not conditions:
            issues.append(ValidationIssue(error_code, "A condition group requires at least one condition.", path))
            return issues
        if operator == ConditionOperator.NOT.value and len(conditions) != 1:
            issues.append(ValidationIssue(error_code, "A NOT group must contain exactly one condition.", path))
        for i, child in enumerate(conditions):
            issues.extend(validate_tree_shape(child, path=f"{path}.conditions[{i}]", error_code=error_code))
        return issues

    # Leaf node.
    comparison = node.get("comparison")
    if comparison not in _COMPARISONS:
        issues.append(ValidationIssue(error_code, f"Unsupported comparison '{comparison}'.", path))
    source_type = node.get("source_type")
    if source_type is not None and source_type not in _SOURCE_TYPES:
        issues.append(ValidationIssue(error_code, f"Unsupported condition source type '{source_type}'.", path))
    has_reference = bool(node.get("source_question_code") or node.get("source_code"))
    if not has_reference:
        issues.append(ValidationIssue(error_code, "A condition must reference a source question or code.", path))
    if comparison == ComparisonOperator.BETWEEN.value and not (
        isinstance(node.get("value"), list) and len(node["value"]) == 2
    ):
        issues.append(ValidationIssue(error_code, "BETWEEN requires a value of exactly two elements.", path))
    return issues


def comparison_allowed_for_type(comparison: str, question_type: str) -> bool:
    if comparison in UNIVERSAL_COMPARISONS:
        return True
    if comparison in ORDERED_COMPARISONS:
        return question_type in ORDERABLE_QUESTION_TYPES
    if comparison in MULTI_VALUE_COMPARISONS:
        return question_type in MULTI_VALUE_QUESTION_TYPES or question_type in ORDERABLE_QUESTION_TYPES
    return True


def detect_cycle(edges: dict[str, set[str]]) -> list[str] | None:
    """Standard DFS back-edge cycle detection over a `target -> {sources}`
    dependency graph. Returns the cyclic path (list of codes) if one
    exists, else `None`. Independent of and complementary to the
    "source must precede target in display order" check the service layer
    also runs — see `application/visibility_rule_service.py`.
    """
    WHITE, GREY, BLACK = 0, 1, 2
    color: dict[str, int] = dict.fromkeys(edges, WHITE)
    stack: list[str] = []

    def visit(node: str) -> list[str] | None:
        color[node] = GREY
        stack.append(node)
        for neighbour in edges.get(node, ()):
            if neighbour not in color:
                color[neighbour] = WHITE
            state = color[neighbour]
            if state == GREY:
                cycle_start = stack.index(neighbour)
                return [*stack[cycle_start:], neighbour]
            if state == WHITE:
                found = visit(neighbour)
                if found is not None:
                    return found
        stack.pop()
        color[node] = BLACK
        return None

    for node in list(edges):
        if color[node] == WHITE:
            found = visit(node)
            if found is not None:
                return found
    return None


def emergency_rule_has_acknowledgement(action_types: list[str]) -> bool:
    """Spec 13.3: an EMERGENCY-category rule requires a
    REQUIRE_EMERGENCY_ACKNOWLEDGEMENT action among its declared actions.
    """
    return "REQUIRE_EMERGENCY_ACKNOWLEDGEMENT" in action_types


def _resolve_target_code(
    rule: ScreeningVisibilityRule,
    sections_by_id: dict,
    questions_by_id: dict,
) -> str | None:
    if rule.target_type == VisibilityTargetType.QUESTION.value:
        question = questions_by_id.get(rule.target_id)
        return question.code if question else None
    section = sections_by_id.get(rule.target_id)
    return section.code if section else None


def full_validate_version(
    version: ScreeningTemplateVersion,
    *,
    sections: list[ScreeningSection],
    questions: list[ScreeningQuestion],
    options: list[ScreeningQuestionOption],
    visibility_rules: list[ScreeningVisibilityRule],
    scoring_dimensions: list[ScreeningScoringDimension],
    scoring_rules: list[ScreeningScoringRule],
    evaluation_rules: list[ScreeningEvaluationRule],
    rule_conditions: list[ScreeningRuleCondition],
    rule_actions: list[ScreeningRuleAction],
) -> list[ValidationIssue]:
    """The full-graph validation pass run by `submit_for_review` (spec 5.3)
    and exposed read-only by the `/validate` and `GET version` endpoints
    (spec 8.4, 8.2). Aggregates every issue rather than stopping at the
    first, so a single response can show an author everything wrong at
    once.
    """
    issues: list[ValidationIssue] = []

    if not sections:
        issues.append(ValidationIssue("SCREENING_TEMPLATE_INVALID", "The version has no sections.", "sections"))
    if not questions:
        issues.append(ValidationIssue("SCREENING_TEMPLATE_INVALID", "The version has no questions.", "sections"))

    sections_by_id = {s.id: s for s in sections}
    questions_by_id = {q.id: q for q in questions}
    questions_by_code = {q.code: q for q in questions}

    options_by_question: dict = defaultdict(list)
    for option in options:
        if option.active:
            options_by_question[option.question_id].append(option)

    # Flattened (section.display_order, question.display_order) position,
    # used by the visibility-rule "source precedes target" check below. A
    # section itself is treated as preceding every question inside it.
    position: dict[str, tuple[float, float]] = {}
    for section in sections:
        position[f"__section__{section.code}"] = (section.display_order, float("-inf"))
    for question in questions:
        section = sections_by_id.get(question.section_id)
        if section is not None:
            position[question.code] = (section.display_order, question.display_order)

    for question in questions:
        if question.question_type in CHOICE_QUESTION_TYPES and len(options_by_question.get(question.id, [])) < 2:
            issues.append(
                ValidationIssue(
                    "SCREENING_OPTION_INVALID",
                    f"Question '{question.code}' requires at least two active options.",
                    f"questions[{question.code}].options",
                )
            )

    # --- Visibility rules: shape, references, ordering, cycles --------------
    edges: dict[str, set[str]] = {}
    for rule in visibility_rules:
        target_code = _resolve_target_code(rule, sections_by_id, questions_by_id)
        if target_code is None:
            issues.append(
                ValidationIssue(
                    "SCREENING_VISIBILITY_RULE_INVALID", "The rule target could not be resolved.", "visibilityRules"
                )
            )
            continue
        graph_key = (
            target_code if rule.target_type == VisibilityTargetType.QUESTION.value else f"__section__{target_code}"
        )

        issues.extend(validate_tree_shape(rule.expression, path=f"visibilityRules[{graph_key}]"))

        target_position = position.get(graph_key)
        sources: set[str] = set()
        for leaf, _ in iter_leaves(rule.expression):
            source_code = leaf.get("source_question_code")
            if not source_code or source_code not in questions_by_code:
                issues.append(
                    ValidationIssue(
                        "SCREENING_VISIBILITY_RULE_INVALID",
                        f"Unknown source question '{source_code}'.",
                        "visibilityRules",
                    )
                )
                continue
            sources.add(source_code)
            source_question = questions_by_code[source_code]
            comparison = leaf.get("comparison")
            if comparison and not comparison_allowed_for_type(comparison, source_question.question_type):
                issues.append(
                    ValidationIssue(
                        "SCREENING_VISIBILITY_RULE_INVALID",
                        f"Comparison '{comparison}' is not valid for question type '{source_question.question_type}'.",
                        "visibilityRules",
                    )
                )
            source_position = position.get(source_code)
            if target_position is not None and source_position is not None and source_position >= target_position:
                issues.append(
                    ValidationIssue(
                        "SCREENING_VISIBILITY_RULE_INVALID",
                        f"Source question '{source_code}' does not precede its target.",
                        "visibilityRules",
                    )
                )
        edges[graph_key] = edges.get(graph_key, set()) | sources

    cycle = detect_cycle(edges)
    if cycle is not None:
        issues.append(
            ValidationIssue(
                "SCREENING_VISIBILITY_RULE_CYCLE",
                f"Circular visibility dependency: {' -> '.join(cycle)}.",
                "visibilityRules",
            )
        )

    # --- Scoring rules: question references ----------------------------------
    for rule in scoring_rules:
        if rule.question_code not in questions_by_code:
            issues.append(
                ValidationIssue(
                    "SCREENING_SCORING_RULE_INVALID",
                    f"Unknown question code '{rule.question_code}'.",
                    "scoringDimensions",
                )
            )

    # --- Evaluation rules: shape, references, actions, emergency safety -----
    conditions_by_rule = {c.rule_id: c for c in rule_conditions}
    actions_by_rule: dict = defaultdict(list)
    for action in rule_actions:
        actions_by_rule[action.rule_id].append(action)
    dimension_codes = {d.code for d in scoring_dimensions}

    has_emergency_rule = False
    for rule in evaluation_rules:
        if rule.rule_category == RuleCategory.EMERGENCY.value:
            has_emergency_rule = True

        condition = conditions_by_rule.get(rule.id)
        if condition is None:
            issues.append(
                ValidationIssue(
                    "SCREENING_EVALUATION_RULE_INVALID", f"Rule '{rule.code}' has no condition.", "evaluationRules"
                )
            )
        else:
            issues.extend(
                validate_tree_shape(
                    condition.condition_expression,
                    path=f"evaluationRules[{rule.code}]",
                    error_code="SCREENING_EVALUATION_RULE_INVALID",
                )
            )
            for leaf, _ in iter_leaves(condition.condition_expression):
                source_type = leaf.get("source_type") or ConditionSourceType.ANSWER.value
                code = leaf.get("source_code")
                if source_type == ConditionSourceType.ANSWER.value and code not in questions_by_code:
                    issues.append(
                        ValidationIssue(
                            "SCREENING_EVALUATION_RULE_INVALID",
                            f"Unknown question reference '{code}'.",
                            "evaluationRules",
                        )
                    )
                elif source_type == ConditionSourceType.SCORE.value and code not in dimension_codes:
                    issues.append(
                        ValidationIssue(
                            "SCREENING_EVALUATION_RULE_INVALID",
                            f"Unknown scoring dimension reference '{code}'.",
                            "evaluationRules",
                        )
                    )

        action_types = [a.action_type for a in actions_by_rule.get(rule.id, [])]
        if not action_types:
            issues.append(
                ValidationIssue(
                    "SCREENING_EVALUATION_RULE_INVALID", f"Rule '{rule.code}' has no actions.", "evaluationRules"
                )
            )
        if rule.rule_category == RuleCategory.EMERGENCY.value and not emergency_rule_has_acknowledgement(action_types):
            issues.append(
                ValidationIssue(
                    "SCREENING_EMERGENCY_RULE_REQUIRED",
                    f"Emergency rule '{rule.code}' must include a REQUIRE_EMERGENCY_ACKNOWLEDGEMENT action.",
                    "evaluationRules",
                )
            )

    if has_emergency_rule and not version.emergency_disclaimer_content:
        issues.append(
            ValidationIssue(
                "SCREENING_EMERGENCY_RULE_REQUIRED",
                "An emergency disclaimer is required when the version defines an emergency rule.",
                "emergencyDisclaimerContent",
            )
        )

    return issues
