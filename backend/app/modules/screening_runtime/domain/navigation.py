"""Runtime visibility evaluation (spec sections 4, 10.5, 25.4). This is
Agent 2's own responsibility, not Agent 1's — spec section 4 draws the
line explicitly: "Runtime visibility evaluation ... must use the
published definition supplied by Agent 1," i.e. Agent 1 supplies
structural data (sections/questions/visibility rules), Agent 2 supplies
the engine that evaluates it against a specific respondent's answers.

Every condition reads directly from the current `answers` mapping, never
from another target's *computed* visibility — so a rule can depend on a
question's answer but never on another rule's outcome. That's what makes
a real circular dependency structurally impossible here (Agent 1's own
authoring-time validation is what actually rejects cyclical rule authoring
per its spec section 11.2); this evaluator only needs to fail safely
against a *malformed* rule (spec 25.4's "cycle" test), not detect cycles
itself.
"""

from __future__ import annotations

import logging
from typing import Any

from app.shared.screening_definitions.port import PublishedDefinition, VisibilityRule

logger = logging.getLogger(__name__)

_EMPTY_VALUES = (None, "", [])


class VisibilityResult:
    __slots__ = ("section_visible", "question_visible")

    def __init__(self, section_visible: dict[str, bool], question_visible: dict[str, bool]) -> None:
        self.section_visible = section_visible
        self.question_visible = question_visible


def _evaluate_condition(condition, answers: dict[str, Any]) -> bool:
    has_answer = condition.source_question_code in answers
    actual = answers.get(condition.source_question_code)

    if condition.comparison == "IS_EMPTY":
        return (not has_answer) or actual in _EMPTY_VALUES
    if condition.comparison == "IS_NOT_EMPTY":
        return has_answer and actual not in _EMPTY_VALUES
    if not has_answer:
        # A rule that depends on an unanswered question can't yet be
        # satisfied by a value comparison — treat the target as hidden
        # until the source question is answered (spec 11.2: "a rule may
        # only depend on questions guaranteed to be answered earlier").
        return False

    expected = condition.value
    comparison = condition.comparison
    if comparison == "EQUALS":
        return actual == expected
    if comparison == "NOT_EQUALS":
        return actual != expected
    if comparison == "IN":
        return actual in expected
    if comparison == "NOT_IN":
        return actual not in expected
    if comparison == "GREATER_THAN":
        return actual > expected
    if comparison == "GREATER_THAN_OR_EQUAL":
        return actual >= expected
    if comparison == "LESS_THAN":
        return actual < expected
    if comparison == "LESS_THAN_OR_EQUAL":
        return actual <= expected
    if comparison == "CONTAINS":
        return expected in actual
    if comparison == "BETWEEN":
        low, high = expected
        return low <= actual <= high
    raise ValueError(f"Unsupported visibility comparison: {comparison!r}")


def _evaluate_rule(rule: VisibilityRule, answers: dict[str, Any]) -> bool:
    if not rule.conditions:
        return True
    outcomes = [_evaluate_condition(c, answers) for c in rule.conditions]
    return all(outcomes) if rule.operator == "AND" else any(outcomes)


def compute_visibility(definition: PublishedDefinition, answers: dict[str, Any]) -> VisibilityResult:
    """Evaluates every visibility rule against `answers` (a plain
    `{questionCode: value}` mapping — file-question "values" are whatever
    `answer_service.py` stores, e.g. an answer-file id) and propagates a
    hidden section down to all of its questions. Everything without an
    explicit rule defaults to visible, and a malformed/unrecognised rule
    fails open (visible) rather than crashing the session — spec 25.4
    requires the module to "fail safely," and hiding a question a patient
    genuinely needs to answer is a worse failure mode than showing one
    extra question.
    """
    rule_outcomes: dict[str, bool] = {}
    for rule in definition.visibility_rules:
        try:
            rule_outcomes[rule.target_code] = _evaluate_rule(rule, answers)
        except Exception:  # noqa: BLE001 - a malformed published rule must not crash the session
            logger.warning(
                "Screening visibility rule for target %s in version %s failed to evaluate; defaulting to visible",
                rule.target_code,
                definition.version_id,
            )
            rule_outcomes[rule.target_code] = True

    section_visible = {section.code: rule_outcomes.get(section.code, True) for section in definition.sections}

    question_visible: dict[str, bool] = {}
    for question in definition.questions:
        if not question.active:
            question_visible[question.code] = False
            continue
        if not section_visible.get(question.section_code, True):
            question_visible[question.code] = False
            continue
        question_visible[question.code] = rule_outcomes.get(question.code, True)

    return VisibilityResult(section_visible=section_visible, question_visible=question_visible)


def _ordered_visible_sections(definition: PublishedDefinition, visibility: VisibilityResult) -> list:
    return sorted(
        (s for s in definition.sections if visibility.section_visible.get(s.code, True)),
        key=lambda s: s.display_order,
    )


def _ordered_visible_questions(definition: PublishedDefinition, visibility: VisibilityResult) -> list:
    section_order = {s.code: s.display_order for s in definition.sections}
    return sorted(
        (q for q in definition.questions if visibility.question_visible.get(q.code, False)),
        key=lambda q: (section_order.get(q.section_code, 0), q.display_order),
    )


def determine_current_section(definition: PublishedDefinition, visibility: VisibilityResult, answered_codes: set[str]):
    """The first visible section still missing a required visible answer,
    falling back to the last visible section once everything is answered
    (spec 9.1/9.2's "current section").
    """
    visible_sections = _ordered_visible_sections(definition, visibility)
    for section in visible_sections:
        questions = [
            q
            for q in definition.questions
            if q.section_code == section.code and visibility.question_visible.get(q.code, False)
        ]
        if any(q.required and q.code not in answered_codes for q in questions):
            return section
    return visible_sections[-1] if visible_sections else None


def determine_next_question(definition: PublishedDefinition, visibility: VisibilityResult, answered_codes: set[str]):
    """The next unanswered visible question in section/question display
    order (spec 9.2/10.5's "return the next visible question").
    """
    for question in _ordered_visible_questions(definition, visibility):
        if question.code not in answered_codes:
            return question
    return None
