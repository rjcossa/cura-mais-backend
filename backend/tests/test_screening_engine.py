"""Pure rule/scoring engine unit tests (spec section 23.2, 23.3) — no
database, no HTTP client; `domain/engine.py` is framework-free and
deterministic by design.
"""

from __future__ import annotations

import pytest

from app.modules.screening.domain.definitions import (
    EvaluationDefinition,
    EvaluationRule,
    RuleAction,
    RuleCondition,
    RuleConditionGroup,
    ScoringContribution,
    ScoringDimension,
)
from app.modules.screening.domain.engine import (
    RuleEngineError,
    RuleEvalContext,
    calculate_scores,
    evaluate_rules,
    resolve_outcome,
)


def _cond(reference, operator, value, value_type="string", source_type="ANSWER"):
    return RuleCondition(
        source_type=source_type, reference=reference, operator=operator, value=value, value_type=value_type
    )


def test_and_condition_all_match_applies_actions():
    rule = EvaluationRule(
        code="R1",
        category="STANDARD",
        priority=10,
        condition=RuleConditionGroup(
            operator="AND",
            conditions=(
                _cond("chestPain", "EQUALS", True, "boolean"),
                _cond("age", "GREATER_THAN_OR_EQUAL", 18, "number"),
            ),
        ),
        actions=(RuleAction(action_type="SET_PRIORITY", parameters={"priority": "URGENT"}),),
    )
    ctx = RuleEvalContext(answers={"chestPain": True, "age": 30})
    results = evaluate_rules([rule], ctx)
    assert results[0].matched is True
    assert results[0].applied_actions == [{"actionType": "SET_PRIORITY", "parameters": {"priority": "URGENT"}}]


def test_and_condition_one_false_does_not_match():
    rule = EvaluationRule(
        code="R1",
        category="STANDARD",
        priority=10,
        condition=RuleConditionGroup(
            operator="AND",
            conditions=(
                _cond("chestPain", "EQUALS", True, "boolean"),
                _cond("age", "GREATER_THAN_OR_EQUAL", 18, "number"),
            ),
        ),
        actions=(RuleAction(action_type="SET_PRIORITY", parameters={"priority": "URGENT"}),),
    )
    ctx = RuleEvalContext(answers={"chestPain": True, "age": 12})
    results = evaluate_rules([rule], ctx)
    assert results[0].matched is False
    assert results[0].applied_actions == []


def test_or_condition_matches_deterministically():
    rule = EvaluationRule(
        code="R1",
        category="STANDARD",
        priority=10,
        condition=RuleConditionGroup(operator="OR", conditions=(_cond("a", "EQUALS", "x"), _cond("b", "EQUALS", "y"))),
        actions=(RuleAction(action_type="ADD_FLAG", parameters={"code": "F", "severity": "LOW"}),),
    )
    ctx = RuleEvalContext(answers={"a": "not-x", "b": "y"})
    results = evaluate_rules([rule], ctx)
    assert results[0].matched is True


def test_not_condition_inverts():
    rule = EvaluationRule(
        code="R1",
        category="STANDARD",
        priority=10,
        condition=RuleConditionGroup(operator="NOT", conditions=(_cond("resolved", "IS_TRUE", None, "boolean"),)),
        actions=(),
    )
    ctx_true = RuleEvalContext(answers={"resolved": True})
    ctx_false = RuleEvalContext(answers={"resolved": False})
    assert evaluate_rules([rule], ctx_true)[0].matched is False
    assert evaluate_rules([rule], ctx_false)[0].matched is True


def test_typed_comparison_does_not_silently_coerce():
    rule = EvaluationRule(
        code="R1",
        category="STANDARD",
        priority=10,
        condition=RuleConditionGroup(operator="AND", conditions=(_cond("painLevel", "GREATER_THAN", 5, "number"),)),
        actions=(),
    )
    ctx = RuleEvalContext(answers={"painLevel": "a lot"})  # string where a number was declared
    with pytest.raises(RuleEngineError):
        evaluate_rules([rule], ctx)


def test_rule_priority_emergency_processed_first_and_stop_processing_holds():
    emergency_rule = EvaluationRule(
        code="EMERGENCY_RULE",
        category="EMERGENCY",
        priority=1,
        condition=RuleConditionGroup(operator="AND", conditions=(_cond("severeBleeding", "IS_TRUE", None, "boolean"),)),
        actions=(
            RuleAction(action_type="SET_PRIORITY", parameters={"priority": "EMERGENCY"}),
            RuleAction(action_type="SET_BOOKING_ELIGIBILITY", parameters={"bookingEligibility": "BLOCKED"}),
        ),
        stop_on_match=True,
    )
    standard_rule = EvaluationRule(
        code="STANDARD_RULE",
        category="STANDARD",
        priority=100,
        condition=RuleConditionGroup(operator="AND", conditions=()),  # empty AND -> always matches
        actions=(RuleAction(action_type="SET_PRIORITY", parameters={"priority": "STANDARD"}),),
    )
    ctx = RuleEvalContext(answers={"severeBleeding": True})
    results = evaluate_rules([emergency_rule, standard_rule], ctx)

    assert results[0].rule_code == "EMERGENCY_RULE"
    assert results[0].matched is True
    assert results[1].rule_code == "STANDARD_RULE"
    # Recorded as evaluated (spec: "record every evaluated rule")...
    assert results[1].matched is True
    # ...but its actions were never applied because the emergency rule
    # already stopped processing (spec: "later lower-priority rules do
    # not alter restricted outcome").
    assert results[1].applied_actions == []

    definition = EvaluationDefinition(version_id=__import__("uuid").uuid4(), checksum="c", engine_version="1.0.0")
    outcome = resolve_outcome(results, definition)
    assert outcome.priority == "EMERGENCY"
    assert outcome.booking_eligibility == "BLOCKED"


def test_conflicting_actions_most_restrictive_wins():
    rule_a = EvaluationRule(
        code="A",
        category="STANDARD",
        priority=1,
        condition=RuleConditionGroup(operator="AND", conditions=()),
        actions=(
            RuleAction(action_type="SET_PRIORITY", parameters={"priority": "STANDARD"}),
            RuleAction(action_type="SET_BOOKING_ELIGIBILITY", parameters={"bookingEligibility": "ALLOWED"}),
        ),
    )
    rule_b = EvaluationRule(
        code="B",
        category="URGENT",
        priority=2,
        condition=RuleConditionGroup(operator="AND", conditions=()),
        actions=(
            RuleAction(action_type="SET_PRIORITY", parameters={"priority": "URGENT"}),
            RuleAction(action_type="SET_BOOKING_ELIGIBILITY", parameters={"bookingEligibility": "BLOCKED"}),
        ),
    )
    ctx = RuleEvalContext()
    results = evaluate_rules([rule_a, rule_b], ctx)
    definition = EvaluationDefinition(version_id=__import__("uuid").uuid4(), checksum="c", engine_version="1.0.0")
    outcome = resolve_outcome(results, definition)
    assert outcome.priority == "URGENT"  # more severe than STANDARD
    assert outcome.booking_eligibility == "BLOCKED"  # more restrictive than ALLOWED


def test_unsupported_action_type_raises():
    rule = EvaluationRule(
        code="R1",
        category="STANDARD",
        priority=1,
        condition=RuleConditionGroup(operator="AND", conditions=()),
        actions=(RuleAction(action_type="RUN_ARBITRARY_SCRIPT", parameters={}),),
    )
    with pytest.raises(RuleEngineError):
        evaluate_rules([rule], RuleEvalContext())


def test_scoring_sum_aggregation():
    dimension = ScoringDimension(
        code="ANXIETY",
        aggregation="SUM",
        contributions=(
            ScoringContribution(question_code="q1", match_value="YES", points=3),
            ScoringContribution(question_code="q2", match_value="YES", points=4),
        ),
    )
    results = calculate_scores([dimension], {"q1": "YES", "q2": "YES"}, calculation_version="1.0.0")
    assert results[0].raw_score == 7
    assert {c["questionCode"] for c in results[0].contribution_details} == {"q1", "q2"}


def test_scoring_max_aggregation():
    dimension = ScoringDimension(
        code="ANXIETY",
        aggregation="MAX",
        contributions=(
            ScoringContribution(question_code="q1", match_value="YES", points=3),
            ScoringContribution(question_code="q2", match_value="YES", points=9),
        ),
    )
    results = calculate_scores([dimension], {"q1": "YES", "q2": "YES"}, calculation_version="1.0.0")
    assert results[0].raw_score == 9


def test_scoring_no_matching_rules_uses_configured_default():
    dimension = ScoringDimension(
        code="ANXIETY",
        aggregation="SUM",
        contributions=(ScoringContribution(question_code="q1", match_value="YES", points=3),),
        default_score=-1,
    )
    results = calculate_scores([dimension], {"q1": "NO"}, calculation_version="1.0.0")
    assert results[0].raw_score == -1
    assert results[0].contribution_details == []


def test_scoring_out_of_bound_score_is_clamped():
    dimension = ScoringDimension(
        code="ANXIETY",
        aggregation="SUM",
        contributions=(ScoringContribution(question_code="q1", match_value="YES", points=50),),
        min_score=0,
        max_score=10,
    )
    results = calculate_scores([dimension], {"q1": "YES"}, calculation_version="1.0.0")
    assert results[0].raw_score == 50
    assert results[0].normalised_score == 10  # clamped to max


def test_score_explainability_includes_source_question_and_points():
    dimension = ScoringDimension(
        code="ANXIETY",
        aggregation="SUM",
        contributions=(ScoringContribution(question_code="q1", match_value="YES", points=3),),
    )
    results = calculate_scores([dimension], {"q1": "YES"}, calculation_version="1.0.0")
    assert results[0].contribution_details == [{"questionCode": "q1", "answerValue": "YES", "points": 3}]
