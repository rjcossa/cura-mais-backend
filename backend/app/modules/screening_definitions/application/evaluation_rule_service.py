"""Evaluation (including emergency) rule authoring (spec section 13).

Like visibility rules, no PATCH/DELETE endpoint exists in the spec for
evaluation rules — see `visibility_rule_service.py`'s module docstring for
the same reasoning. Correction means a fresh draft version via clone.
"""

from __future__ import annotations

import uuid

from app.modules.screening_definitions.application.guards import ensure_version_editable
from app.modules.screening_definitions.domain.enums import ConditionSourceType, RuleActionType, RuleCategory
from app.modules.screening_definitions.domain.events import ScreeningDefinitionEvent
from app.modules.screening_definitions.domain.exceptions import ScreeningDefinitionError
from app.modules.screening_definitions.domain.models import (
    ScreeningEvaluationRule,
    ScreeningRuleAction,
    ScreeningRuleCondition,
    ScreeningTemplateVersion,
)
from app.modules.screening_definitions.domain.repositories import (
    EvaluationRuleRepository,
    OutboxRepository,
    QuestionRepository,
    RuleActionRepository,
    RuleConditionRepository,
    ScoringDimensionRepository,
    VersionRepository,
)
from app.modules.screening_definitions.domain.rule import (
    emergency_rule_has_acknowledgement,
    iter_leaves,
    validate_tree_shape,
)

_RULE_CATEGORIES = frozenset(c.value for c in RuleCategory)
_ACTION_TYPES = frozenset(a.value for a in RuleActionType)
_SOURCE_TYPES = frozenset(s.value for s in ConditionSourceType)


class EvaluationRuleService:
    def __init__(
        self,
        evaluation_repo: EvaluationRuleRepository,
        condition_repo: RuleConditionRepository,
        action_repo: RuleActionRepository,
        question_repo: QuestionRepository,
        dimension_repo: ScoringDimensionRepository,
        version_repo: VersionRepository,
        outbox_repo: OutboxRepository,
    ) -> None:
        self._rules = evaluation_repo
        self._conditions = condition_repo
        self._actions = action_repo
        self._questions = question_repo
        self._dimensions = dimension_repo
        self._versions = version_repo
        self._outbox = outbox_repo

    async def _get_editable_version(self, version_id: uuid.UUID) -> ScreeningTemplateVersion:
        version = await self._versions.get_by_id(version_id)
        if version is None:
            raise ScreeningDefinitionError.for_code("SCREENING_VERSION_NOT_FOUND")
        ensure_version_editable(version)
        return version

    async def create_evaluation_rule(
        self,
        version_id: uuid.UUID,
        *,
        code: str,
        name: str,
        priority: int,
        rule_category: str,
        stop_processing_on_match: bool,
        conditions: dict,
        actions: list[dict],
    ) -> ScreeningEvaluationRule:
        version = await self._get_editable_version(version_id)

        if rule_category not in _RULE_CATEGORIES:
            raise ScreeningDefinitionError.for_code(
                "SCREENING_EVALUATION_RULE_INVALID", f"Unknown rule category '{rule_category}'."
            )

        existing = await self._rules.list_for_version(version.id)
        if any(r.code == code for r in existing):
            raise ScreeningDefinitionError.for_code(
                "SCREENING_EVALUATION_RULE_INVALID", f"A rule with code '{code}' already exists."
            )

        shape_issues = validate_tree_shape(conditions, error_code="SCREENING_EVALUATION_RULE_INVALID")
        if shape_issues:
            raise ScreeningDefinitionError.for_code("SCREENING_EVALUATION_RULE_INVALID", shape_issues[0].message)

        questions = {q.code for q in await self._questions.list_for_version(version.id)}
        dimensions = {d.code for d in await self._dimensions.list_for_version(version.id)}
        for leaf, _ in iter_leaves(conditions):
            source_type = leaf.get("source_type") or ConditionSourceType.ANSWER.value
            if source_type not in _SOURCE_TYPES:
                raise ScreeningDefinitionError.for_code(
                    "SCREENING_EVALUATION_RULE_INVALID", f"Unknown condition source type '{source_type}'."
                )
            code_ref = leaf.get("source_code") or leaf.get("source_question_code")
            if source_type == ConditionSourceType.ANSWER.value and code_ref not in questions:
                raise ScreeningDefinitionError.for_code(
                    "SCREENING_EVALUATION_RULE_INVALID", f"Unknown question reference '{code_ref}'."
                )
            if source_type == ConditionSourceType.SCORE.value and code_ref not in dimensions:
                raise ScreeningDefinitionError.for_code(
                    "SCREENING_EVALUATION_RULE_INVALID", f"Unknown scoring dimension reference '{code_ref}'."
                )
            # PATIENT_CONTEXT / ASSIGNMENT_CONTEXT: accepted structurally
            # only — their field whitelist is Agent 3's concern at
            # evaluation time (spec 18.1), not authoring time.

        action_types = [a["action_type"] for a in actions]
        for action_type in action_types:
            if action_type not in _ACTION_TYPES:
                raise ScreeningDefinitionError.for_code(
                    "SCREENING_EVALUATION_RULE_INVALID", f"Unknown action type '{action_type}'."
                )

        if rule_category == RuleCategory.EMERGENCY.value and not emergency_rule_has_acknowledgement(action_types):
            raise ScreeningDefinitionError.for_code("SCREENING_EMERGENCY_RULE_REQUIRED")

        rule = ScreeningEvaluationRule(
            version_id=version.id,
            code=code,
            name=name,
            priority=priority,
            rule_category=rule_category,
            stop_processing_on_match=stop_processing_on_match,
            enabled=True,
        )
        await self._rules.add(rule)

        await self._conditions.add(ScreeningRuleCondition(rule_id=rule.id, condition_expression=conditions))
        for index, action in enumerate(actions):
            await self._actions.add(
                ScreeningRuleAction(
                    rule_id=rule.id,
                    action_type=action["action_type"],
                    configuration=action.get("configuration", {}),
                    display_order=index,
                )
            )

        await self._outbox.enqueue(
            ScreeningDefinitionEvent.DEFINITION_CHANGED,
            {"versionId": str(version.id), "evaluationRuleId": str(rule.id)},
            aggregate_id=version.template_id,
        )
        return rule

    async def get_condition_and_actions(
        self, rule_id: uuid.UUID
    ) -> tuple[ScreeningRuleCondition | None, list[ScreeningRuleAction]]:
        """The rule ORM object returned by `create_evaluation_rule` has no
        `conditions`/`actions` attributes (no `relationship()`, per this
        codebase's convention) — callers building a full response re-fetch
        through this rather than reaching into this service's private
        repositories directly.
        """
        conditions = await self._conditions.list_for_rules([rule_id])
        actions = await self._actions.list_for_rule(rule_id)
        return (conditions[0] if conditions else None), sorted(actions, key=lambda a: a.display_order)
