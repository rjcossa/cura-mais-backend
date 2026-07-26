"""Pure unit tests for `app.modules.screening_definitions.domain.rule` —
condition-tree shape validation, comparison/type compatibility, and cycle
detection. No database needed (spec 21.4's cycle/type-mismatch scenarios).
"""

from __future__ import annotations

from app.modules.screening_definitions.domain.rule import (
    ValidationIssue,
    comparison_allowed_for_type,
    detect_cycle,
    emergency_rule_has_acknowledgement,
    iter_leaves,
    validate_tree_shape,
)


def test_valid_tree_shape_has_no_issues():
    tree = {
        "operator": "AND",
        "conditions": [{"source_question_code": "Q1", "comparison": "EQUALS", "value": True}],
    }
    assert validate_tree_shape(tree) == []


def test_unknown_operator_is_rejected():
    tree = {"operator": "XOR", "conditions": [{"source_question_code": "Q1", "comparison": "EQUALS", "value": True}]}
    issues = validate_tree_shape(tree)
    assert issues and all(isinstance(i, ValidationIssue) for i in issues)


def test_empty_conditions_group_is_rejected():
    tree = {"operator": "AND", "conditions": []}
    issues = validate_tree_shape(tree)
    assert issues


def test_not_group_with_multiple_conditions_is_rejected():
    tree = {
        "operator": "NOT",
        "conditions": [
            {"source_question_code": "Q1", "comparison": "EQUALS", "value": True},
            {"source_question_code": "Q2", "comparison": "EQUALS", "value": True},
        ],
    }
    issues = validate_tree_shape(tree)
    assert issues


def test_unsupported_comparison_is_rejected():
    tree = {"source_question_code": "Q1", "comparison": "REGEX_MATCH", "value": "x"}
    issues = validate_tree_shape(tree)
    assert issues


def test_leaf_without_source_reference_is_rejected():
    tree = {"comparison": "EQUALS", "value": True}
    issues = validate_tree_shape(tree)
    assert issues


def test_between_requires_two_element_value():
    tree = {"source_question_code": "Q1", "comparison": "BETWEEN", "value": [1]}
    issues = validate_tree_shape(tree)
    assert issues

    tree_ok = {"source_question_code": "Q1", "comparison": "BETWEEN", "value": [1, 10]}
    assert validate_tree_shape(tree_ok) == []


def test_arbitrary_executable_expression_is_rejected_not_executed():
    # A payload masquerading as a condition but with no recognised
    # operator/comparison must fail validation rather than being
    # evaluated in any way — this module never calls eval/exec.
    tree = {"__import__": "os", "comparison": "system('rm -rf /')", "value": None}
    issues = validate_tree_shape(tree)
    assert issues
    assert all(i.code for i in issues)  # rejected with a structured issue, not silently ignored


def test_iter_leaves_walks_nested_groups():
    tree = {
        "operator": "AND",
        "conditions": [
            {"source_question_code": "Q1", "comparison": "EQUALS", "value": True},
            {
                "operator": "OR",
                "conditions": [
                    {"source_question_code": "Q2", "comparison": "EQUALS", "value": "A"},
                    {"source_question_code": "Q3", "comparison": "EQUALS", "value": "B"},
                ],
            },
        ],
    }
    codes = {leaf["source_question_code"] for leaf, _ in iter_leaves(tree)}
    assert codes == {"Q1", "Q2", "Q3"}


def test_comparison_allowed_for_type_numeric_vs_text():
    assert comparison_allowed_for_type("GREATER_THAN", "INTEGER") is True
    assert comparison_allowed_for_type("GREATER_THAN", "SHORT_TEXT") is False
    assert comparison_allowed_for_type("EQUALS", "SHORT_TEXT") is True
    assert comparison_allowed_for_type("CONTAINS", "MULTIPLE_CHOICE") is True
    assert comparison_allowed_for_type("BETWEEN", "DATE") is True
    assert comparison_allowed_for_type("BETWEEN", "YES_NO") is False


def test_detect_cycle_finds_a_direct_cycle():
    edges = {"A": {"B"}, "B": {"A"}}
    cycle = detect_cycle(edges)
    assert cycle is not None
    assert set(cycle) >= {"A", "B"}


def test_detect_cycle_finds_an_indirect_cycle():
    edges = {"A": {"B"}, "B": {"C"}, "C": {"A"}}
    cycle = detect_cycle(edges)
    assert cycle is not None


def test_detect_cycle_returns_none_for_a_dag():
    edges = {"A": {"B", "C"}, "B": {"D"}, "C": {"D"}, "D": set()}
    assert detect_cycle(edges) is None


def test_detect_cycle_handles_self_reference():
    edges = {"A": {"A"}}
    assert detect_cycle(edges) is not None


def test_emergency_rule_requires_acknowledgement_action():
    assert emergency_rule_has_acknowledgement(["SET_PRIORITY", "ADD_FLAG"]) is False
    assert emergency_rule_has_acknowledgement(["SET_PRIORITY", "REQUIRE_EMERGENCY_ACKNOWLEDGEMENT"]) is True
