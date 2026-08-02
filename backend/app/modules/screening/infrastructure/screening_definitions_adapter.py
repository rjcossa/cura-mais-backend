"""Real adapter into the Screening Definitions module, satisfying
`app.modules.screening.infrastructure.definitions_adapter.DefinitionPort`
for real — constructed fresh per call site, bound to the caller's
`AsyncSession` (see `app.modules.appointments.infrastructure.providers_adapter`
for the precedent this follows). `MockDefinitionAdapter`/
`get_definitions_adapter()` are left untouched — still what
`api/deps.py::get_evaluation_service` falls back to unless a real port is
injected instead, and still what existing tests register fixtures into
directly.

Translation posture: Screening Definitions' evaluation-rule condition
tree is already fully recursive (`domain/rule.py`'s `RuleConditionNode`),
matching this module's own `RuleConditionGroup`/`RuleCondition` shape, so
translation is structural, not lossy, for every comparison operator
except two documented approximations (`IS_EMPTY`/`IS_NOT_EMPTY` ->
`IS_ABSENT`/`IS_PRESENT`, which don't distinguish "missing" from
"present-but-blank" the way the source operators do — see
`_translate_leaf`). `BETWEEN` translates losslessly into an AND of two
comparisons since this module's condition groups nest arbitrarily.

Anything this adapter cannot safely translate — a `SET_PRIORITY`/
`ADD_FLAG`/`ADD_RECOMMENDATION` action missing a configuration value this
engine requires unconditionally (`domain/engine.py::resolve_outcome`
indexes `params["priority"]`/`params["code"]`/etc. directly, no `.get`
fallback), or an unrecognised comparison/group operator — fails the
*whole* translation (returns `None`) rather than silently serving a
partial rule set into a clinical triage decision. Callers already treat
`None` as "no definition found"
(`application/evaluation_service.py`'s existing
`SCREENING_DEFINITION_NOT_FOUND` fail-safe path). The one exception is an
action type with no Evaluation-side equivalent at all
(`REQUEST_FOLLOW_UP_QUESTIONNAIRE`, or any future/unrecognised type):
dropping just that one action from a rule's list is safe because
Evaluation's engine has no mechanism that would have consumed it anyway,
and a rule's *other* actions are unaffected.

Two constructs are deliberately passed through unchanged even though this
module's own engine cannot yet act on them — not pre-empted here, so
they fail through the engine's own already-tested
`RuleEngineError -> REQUIRES_MANUAL_REVIEW` path instead of a second,
duplicate check in this adapter: a scoring dimension using `MIN`/
`AVERAGE`/`COUNT` aggregation (`domain/engine.py::calculate_scores` only
implements `SUM`/`MAX`), and an ordered comparison (`GREATER_THAN` etc.)
against a `DATE`/`TIME`/`DATETIME` question (the engine's numeric-operator
branch requires the comparison value itself to be numeric, so a date
string always fails that check regardless of `value_type`).
"""

from __future__ import annotations

import logging
import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.screening.domain.definitions import (
    EvaluationDefinition,
    EvaluationRule,
    RuleAction,
    RuleCondition,
    RuleConditionGroup,
    ScoringContribution,
    ScoringDimension,
)
from app.modules.screening_definitions.application.definition_ports import DefinitionQueryService
from app.modules.screening_definitions.infrastructure.providers_adapter import ProvidersAdapter
from app.modules.screening_definitions.infrastructure.repositories import (
    SqlAlchemyEvaluationRuleRepository,
    SqlAlchemyOptionRepository,
    SqlAlchemyQuestionRepository,
    SqlAlchemyRuleActionRepository,
    SqlAlchemyRuleConditionRepository,
    SqlAlchemyScoringDimensionRepository,
    SqlAlchemyScoringRuleRepository,
    SqlAlchemySectionRepository,
    SqlAlchemyTemplateRepository,
    SqlAlchemyVersionRepository,
    SqlAlchemyVisibilityRuleRepository,
)

logger = logging.getLogger(__name__)

_ENGINE_VERSION = "screening-definitions-v1"

_DIRECT_OPERATORS = frozenset(
    {
        "EQUALS",
        "NOT_EQUALS",
        "GREATER_THAN",
        "GREATER_THAN_OR_EQUAL",
        "LESS_THAN",
        "LESS_THAN_OR_EQUAL",
        "IN",
        "NOT_IN",
        "CONTAINS",
    }
)
_NUMBER_QUESTION_TYPES = frozenset(
    {"INTEGER", "DECIMAL", "SCALE", "HEIGHT", "WEIGHT", "TEMPERATURE", "HEART_RATE", "OXYGEN_SATURATION"}
)


class _UntranslatableRule(Exception):
    pass


def _value_type_for_answer(question_type: str | None) -> str:
    if question_type == "YES_NO":
        return "boolean"
    if question_type in _NUMBER_QUESTION_TYPES:
        return "number"
    return "string"


def _value_type_for_literal(value: Any) -> str:
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, (int, float)):
        return "number"
    return "string"


def _reference_and_value_type(leaf: dict, questions_by_code: dict) -> tuple[str, str, str]:
    source_type = leaf.get("source_type") or "ANSWER"
    reference = leaf.get("source_code") or leaf.get("source_question_code")
    if not reference:
        raise _UntranslatableRule("condition leaf has no source reference")
    if source_type == "ANSWER":
        question = questions_by_code.get(reference)
        value_type = _value_type_for_answer(question["question_type"] if question else None)
    elif source_type == "SCORE":
        value_type = "number"
    else:
        value_type = _value_type_for_literal(leaf.get("value"))
    return source_type, reference, value_type


def _translate_leaf(leaf: dict, questions_by_code: dict) -> RuleCondition | RuleConditionGroup:
    comparison = leaf.get("comparison")
    source_type, reference, value_type = _reference_and_value_type(leaf, questions_by_code)
    if comparison in _DIRECT_OPERATORS:
        return RuleCondition(
            source_type=source_type,
            reference=reference,
            operator=comparison,
            value=leaf.get("value"),
            value_type=value_type,
        )
    if comparison == "IS_EMPTY":
        return RuleCondition(source_type=source_type, reference=reference, operator="IS_ABSENT", value_type=value_type)
    if comparison == "IS_NOT_EMPTY":
        return RuleCondition(source_type=source_type, reference=reference, operator="IS_PRESENT", value_type=value_type)
    if comparison == "BETWEEN":
        low, high = leaf["value"]
        return RuleConditionGroup(
            operator="AND",
            conditions=(
                RuleCondition(
                    source_type=source_type,
                    reference=reference,
                    operator="GREATER_THAN_OR_EQUAL",
                    value=low,
                    value_type=value_type,
                ),
                RuleCondition(
                    source_type=source_type,
                    reference=reference,
                    operator="LESS_THAN_OR_EQUAL",
                    value=high,
                    value_type=value_type,
                ),
            ),
        )
    raise _UntranslatableRule(f"unsupported comparison operator '{comparison}'")


def _translate_node(node: dict, questions_by_code: dict) -> RuleCondition | RuleConditionGroup:
    operator = node.get("operator")
    conditions = node.get("conditions")
    if operator is None and conditions is None:
        return _translate_leaf(node, questions_by_code)
    if operator not in ("AND", "OR", "NOT") or not isinstance(conditions, list):
        raise _UntranslatableRule(f"unsupported condition group operator '{operator}'")
    children = tuple(_translate_node(child, questions_by_code) for child in conditions)
    return RuleConditionGroup(operator=operator, conditions=children)


def _translate_action(action: dict) -> RuleAction | None:
    """Returns `None` only for an action type with no Evaluation-side
    equivalent at all — safe to drop, see module docstring. Raises
    `_UntranslatableRule` (caught by the caller, fails the whole
    definition) when the action type *does* have an equivalent but its
    authored `configuration` is missing a value this engine's
    `resolve_outcome` would index unconditionally.
    """
    action_type = action["action_type"]
    configuration = dict(action.get("configuration") or {})
    if action_type == "SET_PRIORITY":
        if "priority" not in configuration:
            raise _UntranslatableRule("SET_PRIORITY action has no 'priority' in its configuration")
        return RuleAction(action_type="SET_PRIORITY", parameters=configuration)
    if action_type == "BLOCK_BOOKING":
        configuration["bookingEligibility"] = "BLOCKED"
        return RuleAction(action_type="SET_BOOKING_ELIGIBILITY", parameters=configuration)
    if action_type == "ALLOW_BOOKING":
        configuration["bookingEligibility"] = "ALLOWED"
        return RuleAction(action_type="SET_BOOKING_ELIGIBILITY", parameters=configuration)
    if action_type == "ADD_FLAG":
        code = configuration.get("flagCode") or configuration.get("code")
        if not code:
            raise _UntranslatableRule("ADD_FLAG action has no 'flagCode' in its configuration")
        configuration["code"] = code
        return RuleAction(action_type="ADD_FLAG", parameters=configuration)
    if action_type == "ADD_RECOMMENDATION":
        code = configuration.get("recommendationCode") or configuration.get("code")
        message_template_code = configuration.get("messageTemplateCode")
        if not code or not message_template_code:
            raise _UntranslatableRule(
                "ADD_RECOMMENDATION action is missing 'recommendationCode' or 'messageTemplateCode'"
            )
        configuration["code"] = code
        return RuleAction(action_type="ADD_RECOMMENDATION", parameters=configuration)
    if action_type in ("REQUIRE_PROVIDER_REVIEW", "REQUIRE_EMERGENCY_ACKNOWLEDGEMENT"):
        return RuleAction(action_type=action_type, parameters=configuration)
    logger.warning(
        "Screening Definitions action type '%s' has no Screening Evaluation equivalent; dropping", action_type
    )
    return None


def _translate_rule(rule: dict, questions_by_code: dict) -> EvaluationRule:
    condition = _translate_node(rule["conditions"], questions_by_code)
    if not isinstance(condition, RuleConditionGroup):
        condition = RuleConditionGroup(operator="AND", conditions=(condition,))
    actions = tuple(translated for action in rule["actions"] if (translated := _translate_action(action)) is not None)
    return EvaluationRule(
        code=rule["code"],
        category=rule["rule_category"],
        priority=rule["priority"],
        condition=condition,
        actions=actions,
        stop_on_match=rule["stop_processing_on_match"],
    )


def _translate_contribution(rule: dict) -> ScoringContribution:
    matcher = rule.get("answer_matcher") or {}
    operator = matcher.get("operator", "EQUALS")
    if operator != "EQUALS":
        raise _UntranslatableRule(
            f"scoring rule for '{rule['question_code']}' uses unsupported answer_matcher operator '{operator}'"
        )
    return ScoringContribution(
        question_code=rule["question_code"], match_value=matcher.get("value"), points=float(rule["score"])
    )


def _translate_dimension(dimension: dict) -> ScoringDimension:
    return ScoringDimension(
        code=dimension["code"],
        aggregation=dimension["aggregation_method"],
        contributions=tuple(_translate_contribution(r) for r in dimension["rules"]),
        min_score=dimension["minimum_score"],
        max_score=dimension["maximum_score"],
    )


class ScreeningDefinitionsAdapter:
    def __init__(self, session: AsyncSession) -> None:
        self._query = DefinitionQueryService(
            SqlAlchemyTemplateRepository(session),
            SqlAlchemyVersionRepository(session),
            SqlAlchemySectionRepository(session),
            SqlAlchemyQuestionRepository(session),
            SqlAlchemyOptionRepository(session),
            SqlAlchemyVisibilityRuleRepository(session),
            SqlAlchemyScoringDimensionRepository(session),
            SqlAlchemyScoringRuleRepository(session),
            SqlAlchemyEvaluationRuleRepository(session),
            SqlAlchemyRuleConditionRepository(session),
            SqlAlchemyRuleActionRepository(session),
            ProvidersAdapter(session),
        )

    async def get_evaluation_definition(self, version_id: uuid.UUID) -> EvaluationDefinition | None:
        if not await self._query.is_version_published(version_id):
            return None
        return await self._translate(version_id)

    async def get_definition_checksum(self, version_id: uuid.UUID) -> str | None:
        return await self._query.get_definition_checksum(version_id)

    async def _translate(self, version_id: uuid.UUID) -> EvaluationDefinition | None:
        definition = await self._query.get_complete_definition(version_id)
        if definition is None:
            return None
        checksum = await self._query.get_definition_checksum(version_id)
        if checksum is None:
            return None
        questions_by_code = {q["code"]: q for s in definition["sections"] for q in s["questions"]}
        try:
            dimensions = tuple(_translate_dimension(d) for d in definition["scoring_dimensions"])
            rules = tuple(_translate_rule(r, questions_by_code) for r in definition["evaluation_rules"] if r["enabled"])
        except _UntranslatableRule:
            logger.exception(
                "Screening Definitions version %s has content this adapter cannot safely translate", version_id
            )
            return None
        return EvaluationDefinition(
            version_id=version_id,
            checksum=checksum,
            engine_version=_ENGINE_VERSION,
            scoring_dimensions=dimensions,
            rules=rules,
        )
