"""Question and question-option authoring within a version (spec section
10). Deep per-type `answer_configuration` semantics (min/max, patterns,
plausible ranges, MIME allow-lists, etc. — spec 10.6) are stored faithfully
but not exhaustively validated here: Agent 1 authors the configuration,
Agent 2 is the one that actually applies it against a real answer (its own
spec 10.4), so that is where field-by-field semantic correctness ultimately
gets exercised. Agent 1's own responsibility is structural: the value is a
JSON object, and (for choice questions) the option set is well-formed.
"""

from __future__ import annotations

import uuid

from app.modules.screening_definitions.application.guards import ensure_version_editable
from app.modules.screening_definitions.domain.enums import (
    CHOICE_QUESTION_TYPES,
    ConditionSourceType,
    QuestionType,
)
from app.modules.screening_definitions.domain.events import ScreeningDefinitionEvent
from app.modules.screening_definitions.domain.exceptions import ScreeningDefinitionError
from app.modules.screening_definitions.domain.models import (
    ScreeningQuestion,
    ScreeningQuestionOption,
    ScreeningTemplateVersion,
)
from app.modules.screening_definitions.domain.repositories import (
    EvaluationRuleRepository,
    OptionRepository,
    OutboxRepository,
    QuestionRepository,
    RuleConditionRepository,
    ScoringDimensionRepository,
    ScoringRuleRepository,
    SectionRepository,
    VersionRepository,
    VisibilityRuleRepository,
)
from app.modules.screening_definitions.domain.rule import iter_leaves

_QUESTION_TYPES = frozenset(t.value for t in QuestionType)


class QuestionService:
    def __init__(
        self,
        question_repo: QuestionRepository,
        option_repo: OptionRepository,
        section_repo: SectionRepository,
        version_repo: VersionRepository,
        visibility_repo: VisibilityRuleRepository,
        dimension_repo: ScoringDimensionRepository,
        scoring_rule_repo: ScoringRuleRepository,
        evaluation_repo: EvaluationRuleRepository,
        condition_repo: RuleConditionRepository,
        outbox_repo: OutboxRepository,
    ) -> None:
        self._questions = question_repo
        self._options = option_repo
        self._sections = section_repo
        self._versions = version_repo
        self._visibility = visibility_repo
        self._dimensions = dimension_repo
        self._scoring_rules = scoring_rule_repo
        self._evaluation = evaluation_repo
        self._conditions = condition_repo
        self._outbox = outbox_repo

    async def _get_editable_version(self, version_id: uuid.UUID) -> ScreeningTemplateVersion:
        version = await self._versions.get_by_id(version_id)
        if version is None:
            raise ScreeningDefinitionError.for_code("SCREENING_VERSION_NOT_FOUND")
        ensure_version_editable(version)
        return version

    async def get_question(self, question_id: uuid.UUID) -> ScreeningQuestion:
        question = await self._questions.get_by_id(question_id)
        if question is None:
            raise ScreeningDefinitionError.for_code("SCREENING_QUESTION_NOT_FOUND")
        return question

    async def add_question(
        self,
        section_id: uuid.UUID,
        *,
        code: str,
        question_type: str,
        prompt: dict,
        help_text: dict | None,
        required: bool,
        display_order: int,
        clinical_data_code: str | None,
        answer_configuration: dict,
    ) -> ScreeningQuestion:
        section = await self._sections.get_by_id(section_id)
        if section is None:
            raise ScreeningDefinitionError.for_code("SCREENING_SECTION_NOT_FOUND")
        version = await self._get_editable_version(section.version_id)

        if question_type not in _QUESTION_TYPES:
            raise ScreeningDefinitionError.for_code(
                "SCREENING_QUESTION_TYPE_INVALID", f"Unknown question type '{question_type}'."
            )
        if not isinstance(answer_configuration, dict):
            raise ScreeningDefinitionError.for_code("SCREENING_QUESTION_CONFIGURATION_INVALID")

        version_questions = await self._questions.list_for_version(version.id)
        if any(q.code == code for q in version_questions):
            raise ScreeningDefinitionError.for_code("SCREENING_QUESTION_CODE_ALREADY_EXISTS")

        section_questions = await self._questions.list_for_section(section_id)
        if any(q.display_order == display_order for q in section_questions):
            raise ScreeningDefinitionError.for_code(
                "SCREENING_TEMPLATE_INVALID", "Another question in this section already uses this display order."
            )

        question = ScreeningQuestion(
            version_id=version.id,
            section_id=section_id,
            code=code,
            question_type=question_type,
            prompt=prompt,
            help_text=help_text,
            required=required,
            display_order=display_order,
            clinical_data_code=clinical_data_code,
            answer_configuration=answer_configuration,
            active=True,
        )
        await self._questions.add(question)
        await self._outbox.enqueue(
            ScreeningDefinitionEvent.DEFINITION_CHANGED,
            {"versionId": str(version.id), "questionId": str(question.id)},
            aggregate_id=version.template_id,
        )
        return question

    async def update_question(
        self, question_id: uuid.UUID, *, updates: dict, expected_version: int
    ) -> ScreeningQuestion:
        question = await self.get_question(question_id)
        version = await self._get_editable_version(question.version_id)

        if question.version != expected_version:
            raise ScreeningDefinitionError.for_code("SCREENING_VERSION_CONFLICT")
        if (
            "answer_configuration" in updates
            and updates["answer_configuration"] is not None
            and not isinstance(updates["answer_configuration"], dict)
        ):
            raise ScreeningDefinitionError.for_code("SCREENING_QUESTION_CONFIGURATION_INVALID")

        for field, value in updates.items():
            if value is not None:
                setattr(question, field, value)

        await self._outbox.enqueue(
            ScreeningDefinitionEvent.DEFINITION_CHANGED,
            {"versionId": str(version.id), "questionId": str(question.id)},
            aggregate_id=version.template_id,
        )
        return question

    async def reorder_questions(
        self, section_id: uuid.UUID, *, ordered_question_ids: list[uuid.UUID]
    ) -> list[ScreeningQuestion]:
        section = await self._sections.get_by_id(section_id)
        if section is None:
            raise ScreeningDefinitionError.for_code("SCREENING_SECTION_NOT_FOUND")
        version = await self._get_editable_version(section.version_id)

        questions = await self._questions.list_for_section(section_id)
        by_id = {q.id: q for q in questions}
        if set(ordered_question_ids) != set(by_id):
            raise ScreeningDefinitionError.for_code(
                "SCREENING_TEMPLATE_INVALID",
                "The reorder list must include every question in the section exactly once.",
            )

        for question in questions:
            question.display_order += len(questions)
        await self._questions.flush()
        for index, question_id in enumerate(ordered_question_ids):
            by_id[question_id].display_order = index
        await self._outbox.enqueue(
            ScreeningDefinitionEvent.DEFINITION_CHANGED,
            {"versionId": str(version.id), "reordered": "questions"},
            aggregate_id=version.template_id,
        )
        return sorted(questions, key=lambda q: q.display_order)

    async def delete_question(self, question_id: uuid.UUID) -> None:
        question = await self.get_question(question_id)
        version = await self._get_editable_version(question.version_id)

        if await self._is_referenced_by_rules(version.id, question.code):
            raise ScreeningDefinitionError.for_code("SCREENING_QUESTION_REFERENCED_BY_RULE")

        await self._questions.delete(question)
        await self._outbox.enqueue(
            ScreeningDefinitionEvent.DEFINITION_CHANGED,
            {"versionId": str(version.id), "deletedQuestionId": str(question_id)},
            aggregate_id=version.template_id,
        )

    async def _is_referenced_by_rules(self, version_id: uuid.UUID, question_code: str) -> bool:
        for rule in await self._visibility.list_for_version(version_id):
            for leaf, _ in iter_leaves(rule.expression):
                if leaf.get("source_question_code") == question_code:
                    return True

        dimensions = await self._dimensions.list_for_version(version_id)
        scoring_rules = await self._scoring_rules.list_for_dimensions([d.id for d in dimensions])
        if any(r.question_code == question_code for r in scoring_rules):
            return True

        evaluation_rules = await self._evaluation.list_for_version(version_id)
        conditions = await self._conditions.list_for_rules([r.id for r in evaluation_rules])
        for condition in conditions:
            for leaf, _ in iter_leaves(condition.condition_expression):
                source_type = leaf.get("source_type") or ConditionSourceType.ANSWER.value
                if source_type == ConditionSourceType.ANSWER.value and leaf.get("source_code") == question_code:
                    return True
        return False

    async def add_option(
        self,
        question_id: uuid.UUID,
        *,
        value_code: str,
        label: dict,
        display_order: int,
        score_value: float | None,
        metadata: dict,
    ) -> ScreeningQuestionOption:
        question = await self.get_question(question_id)
        await self._get_editable_version(question.version_id)

        existing = await self._options.list_for_question(question_id)
        if any(o.value_code == value_code for o in existing):
            raise ScreeningDefinitionError.for_code(
                "SCREENING_OPTION_INVALID", f"Option code '{value_code}' already exists on this question."
            )
        if any(o.display_order == display_order for o in existing):
            raise ScreeningDefinitionError.for_code(
                "SCREENING_OPTION_INVALID", "Another option already uses this display order."
            )
        if question.question_type not in CHOICE_QUESTION_TYPES:
            raise ScreeningDefinitionError.for_code(
                "SCREENING_OPTION_INVALID", "Options may only be added to choice-based questions."
            )

        option = ScreeningQuestionOption(
            question_id=question_id,
            value_code=value_code,
            label=label,
            display_order=display_order,
            score_value=score_value,
            metadata_=metadata,
            active=True,
        )
        await self._options.add(option)
        return option
