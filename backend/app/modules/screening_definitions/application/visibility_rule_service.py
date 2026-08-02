"""Visibility (conditional branching) rule authoring (spec section 11).

No PATCH/DELETE endpoint exists for visibility rules anywhere in the
spec (only sections/questions get full CRUD) — a consistent choice in the
source spec, not an oversight, so this module matches it literally.
Correcting a mistake in v1 means cloning a fresh draft version.
"""

from __future__ import annotations

import uuid

from app.modules.screening_definitions.application.guards import ensure_version_editable
from app.modules.screening_definitions.domain.enums import VisibilityTargetType
from app.modules.screening_definitions.domain.events import ScreeningDefinitionEvent
from app.modules.screening_definitions.domain.exceptions import ScreeningDefinitionError
from app.modules.screening_definitions.domain.models import ScreeningTemplateVersion, ScreeningVisibilityRule
from app.modules.screening_definitions.domain.repositories import (
    OutboxRepository,
    QuestionRepository,
    SectionRepository,
    VersionRepository,
    VisibilityRuleRepository,
)
from app.modules.screening_definitions.domain.rule import (
    comparison_allowed_for_type,
    detect_cycle,
    iter_leaves,
    validate_tree_shape,
)

_TARGET_TYPES = frozenset(t.value for t in VisibilityTargetType)


class VisibilityRuleService:
    def __init__(
        self,
        visibility_repo: VisibilityRuleRepository,
        section_repo: SectionRepository,
        question_repo: QuestionRepository,
        version_repo: VersionRepository,
        outbox_repo: OutboxRepository,
    ) -> None:
        self._visibility = visibility_repo
        self._sections = section_repo
        self._questions = question_repo
        self._versions = version_repo
        self._outbox = outbox_repo

    async def _get_editable_version(self, version_id: uuid.UUID) -> ScreeningTemplateVersion:
        version = await self._versions.get_by_id(version_id)
        if version is None:
            raise ScreeningDefinitionError.for_code("SCREENING_VERSION_NOT_FOUND")
        ensure_version_editable(version)
        return version

    async def add_visibility_rule(
        self, version_id: uuid.UUID, *, target_type: str, target_id: uuid.UUID, expression: dict
    ) -> ScreeningVisibilityRule:
        version = await self._get_editable_version(version_id)
        if target_type not in _TARGET_TYPES:
            raise ScreeningDefinitionError.for_code(
                "SCREENING_VISIBILITY_RULE_INVALID", f"Unknown target type '{target_type}'."
            )

        sections = await self._sections.list_for_version(version.id)
        questions = await self._questions.list_for_version(version.id)
        sections_by_id = {s.id: s for s in sections}
        questions_by_id = {q.id: q for q in questions}
        questions_by_code = {q.code: q for q in questions}

        if target_type == VisibilityTargetType.QUESTION.value:
            target = questions_by_id.get(target_id)
            if target is None:
                raise ScreeningDefinitionError.for_code(
                    "SCREENING_QUESTION_NOT_FOUND", "The visibility rule target question was not found."
                )
            target_section = sections_by_id.get(target.section_id)
            target_position = (target_section.display_order, target.display_order) if target_section else (0, 0)
        else:
            target = sections_by_id.get(target_id)
            if target is None:
                raise ScreeningDefinitionError.for_code(
                    "SCREENING_SECTION_NOT_FOUND", "The visibility rule target section was not found."
                )
            target_position = (target.display_order, float("-inf"))

        shape_issues = validate_tree_shape(expression)
        if shape_issues:
            raise ScreeningDefinitionError.for_code("SCREENING_VISIBILITY_RULE_INVALID", shape_issues[0].message)

        for leaf, _ in iter_leaves(expression):
            source_code = leaf.get("source_question_code")
            source_question = questions_by_code.get(source_code) if source_code else None
            if source_question is None:
                raise ScreeningDefinitionError.for_code(
                    "SCREENING_VISIBILITY_RULE_INVALID", f"Unknown source question '{source_code}'."
                )
            comparison = leaf.get("comparison")
            if comparison and not comparison_allowed_for_type(comparison, source_question.question_type):
                raise ScreeningDefinitionError.for_code(
                    "SCREENING_VISIBILITY_RULE_INVALID",
                    f"Comparison '{comparison}' is not valid for question type '{source_question.question_type}'.",
                )
            source_section = sections_by_id.get(source_question.section_id)
            source_position = (
                (source_section.display_order, source_question.display_order) if source_section else (0, 0)
            )
            if source_position >= target_position:
                raise ScreeningDefinitionError.for_code(
                    "SCREENING_VISIBILITY_RULE_INVALID", f"Source question '{source_code}' does not precede its target."
                )

        await self._reject_cycle(version.id, target_type=target_type, target_code=target.code, expression=expression)

        rule = ScreeningVisibilityRule(
            version_id=version.id, target_type=target_type, target_id=target_id, expression=expression
        )
        await self._visibility.add(rule)
        await self._outbox.enqueue(
            ScreeningDefinitionEvent.DEFINITION_CHANGED,
            {"versionId": str(version.id), "visibilityRuleId": str(rule.id)},
            aggregate_id=version.template_id,
        )
        return rule

    async def _reject_cycle(
        self, version_id: uuid.UUID, *, target_type: str, target_code: str, expression: dict
    ) -> None:
        sections = {s.id: s for s in await self._sections.list_for_version(version_id)}
        questions = {q.id: q for q in await self._questions.list_for_version(version_id)}

        def graph_key(rule_target_type: str, rule_target_id: uuid.UUID) -> str | None:
            if rule_target_type == VisibilityTargetType.QUESTION.value:
                question = questions.get(rule_target_id)
                return question.code if question else None
            section = sections.get(rule_target_id)
            return f"__section__{section.code}" if section else None

        new_key = target_code if target_type == VisibilityTargetType.QUESTION.value else f"__section__{target_code}"
        edges: dict[str, set[str]] = {
            new_key: {
                leaf.get("source_question_code")
                for leaf, _ in iter_leaves(expression)
                if leaf.get("source_question_code")
            }
        }

        for rule in await self._visibility.list_for_version(version_id):
            key = graph_key(rule.target_type, rule.target_id)
            if key is None:
                continue
            sources = {
                leaf.get("source_question_code")
                for leaf, _ in iter_leaves(rule.expression)
                if leaf.get("source_question_code")
            }
            edges[key] = edges.get(key, set()) | sources

        cycle = detect_cycle(edges)
        if cycle is not None:
            raise ScreeningDefinitionError.for_code(
                "SCREENING_VISIBILITY_RULE_CYCLE", f"Circular visibility dependency: {' -> '.join(cycle)}."
            )
