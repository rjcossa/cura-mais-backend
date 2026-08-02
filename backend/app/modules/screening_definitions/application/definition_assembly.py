"""Assembles the "complete definition" nested structure (spec 8.2's `GET
version` response, and section 16.1's `getCompleteDefinition`) from the
flat, no-`relationship()` repositories every other module already uses.

Shared by `version_service.py` (route-facing, adds `validation_status`)
and `definition_ports.py` (internal query surface for Agent 2/3, which
doesn't need `validation_status` since only immutable published versions
are ever queried there) so the nested-assembly logic exists exactly once.
"""

from __future__ import annotations

from collections import defaultdict

from app.modules.screening_definitions.domain.models import ScreeningTemplateVersion
from app.modules.screening_definitions.domain.repositories import (
    EvaluationRuleRepository,
    OptionRepository,
    QuestionRepository,
    RuleActionRepository,
    RuleConditionRepository,
    ScoringDimensionRepository,
    ScoringRuleRepository,
    SectionRepository,
    VisibilityRuleRepository,
)


async def load_definition_graph(
    version: ScreeningTemplateVersion,
    *,
    sections_repo: SectionRepository,
    questions_repo: QuestionRepository,
    options_repo: OptionRepository,
    visibility_repo: VisibilityRuleRepository,
    dimensions_repo: ScoringDimensionRepository,
    scoring_rules_repo: ScoringRuleRepository,
    evaluation_repo: EvaluationRuleRepository,
    conditions_repo: RuleConditionRepository,
    actions_repo: RuleActionRepository,
) -> dict:
    """Returns every child row for `version`, grouped by parent — the raw
    material both `assemble_definition_dict` (below) and a future Agent
    2/3 adapter can shape into whatever their own consumer-facing type
    needs.
    """
    sections = await sections_repo.list_for_version(version.id)
    questions = await questions_repo.list_for_version(version.id)
    options = await options_repo.list_for_questions([q.id for q in questions])
    visibility_rules = await visibility_repo.list_for_version(version.id)
    dimensions = await dimensions_repo.list_for_version(version.id)
    scoring_rules = await scoring_rules_repo.list_for_dimensions([d.id for d in dimensions])
    evaluation_rules = await evaluation_repo.list_for_version(version.id)
    rule_ids = [r.id for r in evaluation_rules]
    conditions = await conditions_repo.list_for_rules(rule_ids)
    actions = await actions_repo.list_for_rules(rule_ids)

    return {
        "sections": sections,
        "questions": questions,
        "options": options,
        "visibility_rules": visibility_rules,
        "scoring_dimensions": dimensions,
        "scoring_rules": scoring_rules,
        "evaluation_rules": evaluation_rules,
        "rule_conditions": conditions,
        "rule_actions": actions,
    }


def assemble_definition_dict(version: ScreeningTemplateVersion, graph: dict) -> dict:
    """Shapes `load_definition_graph`'s flat lists into the nested dict
    matching `application.schemas.VersionDetailOut` (minus
    `validation_status`, which the caller merges in separately).
    """
    options_by_question: dict = defaultdict(list)
    for option in graph["options"]:
        options_by_question[option.question_id].append(_option_dict(option))

    questions_by_section: dict = defaultdict(list)
    for question in sorted(graph["questions"], key=lambda q: q.display_order):
        questions_by_section[question.section_id].append(_question_dict(question, options_by_question[question.id]))

    scoring_rules_by_dimension: dict = defaultdict(list)
    for rule in graph["scoring_rules"]:
        scoring_rules_by_dimension[rule.dimension_id].append(_scoring_rule_dict(rule))

    conditions_by_rule = {c.rule_id: c for c in graph["rule_conditions"]}
    actions_by_rule: dict = defaultdict(list)
    for action in sorted(graph["rule_actions"], key=lambda a: a.display_order):
        actions_by_rule[action.rule_id].append(_action_dict(action))

    sections = [
        _section_dict(section, questions_by_section[section.id])
        for section in sorted(graph["sections"], key=lambda s: s.display_order)
    ]
    scoring_dimensions = [
        _dimension_dict(dimension, scoring_rules_by_dimension[dimension.id])
        for dimension in graph["scoring_dimensions"]
    ]
    evaluation_rules = [
        _evaluation_rule_dict(rule, conditions_by_rule.get(rule.id), actions_by_rule[rule.id])
        for rule in sorted(graph["evaluation_rules"], key=lambda r: -r.priority)
    ]

    return {
        "id": version.id,
        "template_id": version.template_id,
        "version_number": version.version_number,
        "status": version.status,
        "change_summary": version.change_summary,
        "clinical_rationale": version.clinical_rationale,
        "introduction_content": version.introduction_content,
        "completion_content": version.completion_content,
        "emergency_disclaimer_content": version.emergency_disclaimer_content,
        "estimated_completion_minutes": version.estimated_completion_minutes,
        "effective_from": version.effective_from,
        "effective_until": version.effective_until,
        "immutable": version.immutable,
        "created_by": version.created_by,
        "created_at": version.created_at,
        "updated_at": version.updated_at,
        "version": version.version,
        "sections": sections,
        "visibility_rules": [_visibility_rule_dict(r) for r in graph["visibility_rules"]],
        "scoring_dimensions": scoring_dimensions,
        "evaluation_rules": evaluation_rules,
    }


def _option_dict(option) -> dict:
    return {
        "id": option.id,
        "value_code": option.value_code,
        "label": option.label,
        "display_order": option.display_order,
        "score_value": float(option.score_value) if option.score_value is not None else None,
        "metadata": option.metadata_,
        "active": option.active,
    }


def _question_dict(question, options: list[dict]) -> dict:
    return {
        "id": question.id,
        "section_id": question.section_id,
        "code": question.code,
        "question_type": question.question_type,
        "prompt": question.prompt,
        "help_text": question.help_text,
        "required": question.required,
        "display_order": question.display_order,
        "clinical_data_code": question.clinical_data_code,
        "answer_configuration": question.answer_configuration,
        "active": question.active,
        "version": question.version,
        "options": options,
    }


def _section_dict(section, questions: list[dict]) -> dict:
    return {
        "id": section.id,
        "code": section.code,
        "title": section.title,
        "description": section.description,
        "display_order": section.display_order,
        "optional": section.optional,
        "version": section.version,
        "questions": questions,
    }


def _visibility_rule_dict(rule) -> dict:
    return {"id": rule.id, "target_type": rule.target_type, "target_id": rule.target_id, "expression": rule.expression}


def _scoring_rule_dict(rule) -> dict:
    return {
        "id": rule.id,
        "question_code": rule.question_code,
        "answer_matcher": rule.answer_matcher,
        "score": float(rule.score),
    }


def _dimension_dict(dimension, rules: list[dict]) -> dict:
    return {
        "id": dimension.id,
        "code": dimension.code,
        "name": dimension.name,
        "description": dimension.description,
        "minimum_score": float(dimension.minimum_score) if dimension.minimum_score is not None else None,
        "maximum_score": float(dimension.maximum_score) if dimension.maximum_score is not None else None,
        "aggregation_method": dimension.aggregation_method,
        "rules": rules,
    }


def _action_dict(action) -> dict:
    return {
        "id": action.id,
        "action_type": action.action_type,
        "configuration": action.configuration,
        "display_order": action.display_order,
    }


def _evaluation_rule_dict(rule, condition, actions: list[dict]) -> dict:
    return {
        "id": rule.id,
        "code": rule.code,
        "name": rule.name,
        "priority": rule.priority,
        "rule_category": rule.rule_category,
        "stop_processing_on_match": rule.stop_processing_on_match,
        "enabled": rule.enabled,
        "conditions": condition.condition_expression if condition else {},
        "actions": actions,
    }
