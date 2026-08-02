"""Real adapter into the Screening Definitions module, satisfying
`app.shared.screening_definitions.port.ScreeningDefinitionPort` for real —
constructed fresh per call site, bound to the caller's `AsyncSession`, the
same idiom every other cross-module adapter in this codebase uses (see
`app.modules.appointments.infrastructure.providers_adapter` for the
precedent this follows). `MockScreeningDefinitionAdapter` and
`get_screening_definition_adapter()` are left exactly as they were —
still the default behind `DefinitionAdapter()`'s no-arg construction, and
still what every existing Screening Runtime test registers fixtures into
(see that module's own docstring). Production call sites now construct
`DefinitionAdapter(port=ScreeningDefinitionsAdapter(db))` explicitly
instead, the same "inject the real port at the call site, leave the mock
singleton as the untouched default" pattern
`app.modules.providers.infrastructure.provider_port_adapter.ProviderPortAdapter`
already established for `app.shared.provider.port`.

**Visibility-rule shape mismatch (deliberate, scoped interim decision):**
Screening Definitions' real `expression` is a fully recursive AND/OR/NOT
tree (`domain/rule.py`'s `RuleConditionNode`, arbitrary depth), but the
mock contract this module was built against — and its own
`domain/navigation.py` evaluator — only understands one flat level
(`operator` + a plain list of leaf conditions). Extending `navigation.py`
to walk a real tree would be a second, riskier change to an
already-tested pure evaluator; instead this adapter *flattens* the common
case (a single top-level AND/OR of plain leaves, or a single bare leaf)
and *drops* any rule whose tree is deeper than that (nested groups, a NOT
group), logging a warning. `compute_visibility` already defaults an
unlisted target to visible (`rule_outcomes.get(code, True)`), so a
dropped rule fails open exactly the same way an unevaluable rule already
does — consistent with this module's own documented "hiding a question a
patient needs is worse than showing one extra" policy. Revisit if/when
deeply-nested visibility rules are actually authored in practice.
"""

from __future__ import annotations

import logging
import uuid

from sqlalchemy.ext.asyncio import AsyncSession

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
from app.shared.screening_definitions.port import (
    PublishedDefinition,
    PublishedOption,
    PublishedQuestion,
    PublishedSection,
    VisibilityCondition,
    VisibilityRule,
)

logger = logging.getLogger(__name__)


def _leaf_condition(node: dict) -> VisibilityCondition | None:
    source = node.get("source_question_code") or node.get("source_code")
    comparison = node.get("comparison")
    if not source or not comparison:
        return None
    return VisibilityCondition(source_question_code=source, comparison=comparison, value=node.get("value"))


def _flatten_expression(node: dict) -> tuple[str, list[VisibilityCondition]] | None:
    """Returns `(operator, [VisibilityCondition, ...])` for a tree this
    module's flat mock shape can represent, or `None` if the tree is too
    deep (nested groups, NOT, or malformed) — see module docstring.
    """
    if not isinstance(node, dict):
        return None
    operator = node.get("operator")
    conditions = node.get("conditions")
    if operator is None and conditions is None:
        leaf = _leaf_condition(node)
        return ("AND", [leaf]) if leaf is not None else None
    if operator not in ("AND", "OR") or not isinstance(conditions, list) or not conditions:
        return None
    leaves: list[VisibilityCondition] = []
    for child in conditions:
        if not isinstance(child, dict) or child.get("operator") is not None or child.get("conditions") is not None:
            return None  # A nested group is too deep to flatten.
        leaf = _leaf_condition(child)
        if leaf is None:
            return None
        leaves.append(leaf)
    return operator, leaves


def _resolve_target_code(
    target_type: str, target_id: uuid.UUID, sections_by_id: dict, questions_by_id: dict
) -> str | None:
    if target_type == "QUESTION":
        question = questions_by_id.get(target_id)
        return question["code"] if question else None
    section = sections_by_id.get(target_id)
    return section["code"] if section else None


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

    async def get_published_version(self, version_id: uuid.UUID) -> PublishedDefinition | None:
        if not await self._query.is_version_published(version_id):
            return None
        return await self._translate(version_id)

    async def get_current_published_version(self, template_code: str) -> PublishedDefinition | None:
        version = await self._query.get_published_version_by_code(template_code)
        if version is None:
            return None
        return await self._translate(version.id)

    async def is_version_published(self, version_id: uuid.UUID) -> bool:
        return await self._query.is_version_published(version_id)

    async def get_definition_checksum(self, version_id: uuid.UUID) -> str | None:
        return await self._query.get_definition_checksum(version_id)

    async def validate_applicability(
        self, version_id: uuid.UUID, provider_id: uuid.UUID | None, service_id: uuid.UUID | None
    ) -> bool:
        return await self._query.validate_applicability(version_id, provider_id, service_id)

    async def _translate(self, version_id: uuid.UUID) -> PublishedDefinition | None:
        definition = await self._query.get_complete_definition(version_id)
        if definition is None:
            return None
        template = await self._query.get_template(definition["template_id"])
        if template is None:
            return None
        checksum = await self._query.get_definition_checksum(version_id)

        sections_by_id = {s["id"]: s for s in definition["sections"]}
        questions_by_id = {q["id"]: q for s in definition["sections"] for q in s["questions"]}

        sections = [
            PublishedSection(
                code=s["code"], title=s["title"] or {}, display_order=s["display_order"], optional=s["optional"]
            )
            for s in definition["sections"]
        ]
        questions = [
            PublishedQuestion(
                id=q["id"],
                code=q["code"],
                question_type=q["question_type"],
                section_code=s["code"],
                prompt=q["prompt"] or {},
                help_text=q["help_text"],
                required=q["required"],
                display_order=q["display_order"],
                clinical_data_code=q["clinical_data_code"],
                options=[
                    PublishedOption(
                        value_code=o["value_code"],
                        label=o["label"] or {},
                        display_order=o["display_order"],
                        score_value=o["score_value"],
                        active=o["active"],
                    )
                    for o in q["options"]
                ],
                answer_configuration=q["answer_configuration"] or {},
                active=q["active"],
            )
            for s in definition["sections"]
            for q in s["questions"]
        ]

        visibility_rules: list[VisibilityRule] = []
        for rule in definition["visibility_rules"]:
            target_code = _resolve_target_code(rule["target_type"], rule["target_id"], sections_by_id, questions_by_id)
            if target_code is None:
                logger.warning(
                    "Screening Definitions visibility rule %s in version %s references an unknown target; skipping",
                    rule["id"],
                    version_id,
                )
                continue
            flattened = _flatten_expression(rule["expression"])
            if flattened is None:
                logger.warning(
                    "Screening Definitions visibility rule %s in version %s has a condition tree too deep for "
                    "Screening Runtime's flat navigation engine (nested groups/NOT); skipping — target '%s' "
                    "will default to visible",
                    rule["id"],
                    version_id,
                    target_code,
                )
                continue
            operator, conditions = flattened
            visibility_rules.append(
                VisibilityRule(
                    target_type=rule["target_type"], target_code=target_code, operator=operator, conditions=conditions
                )
            )

        return PublishedDefinition(
            template_id=template.id,
            version_id=version_id,
            version_number=definition["version_number"],
            template_code=template.code,
            name=template.name,
            default_language=template.default_language,
            checksum=checksum or "",
            sections=sections,
            questions=questions,
            visibility_rules=visibility_rules,
            emergency_disclaimer=definition["emergency_disclaimer_content"],
            published=True,
            retired=False,
        )
