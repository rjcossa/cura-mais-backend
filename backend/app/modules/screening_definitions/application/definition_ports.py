"""The Screening Definitions module's public contract for **other**
backend modules (agent-1 spec section 16.1), mirroring
`app.modules.providers.application.provider_ports.ProviderQueryService`
exactly. Built now with no real caller — Agent 2 (`screening_runtime`)
and Agent 3 (`screening`), the two intended consumers, are separate,
not-yet-integrated sessions of the same overall Screening backend — so a
future integration session can wrap this in its own adapter the same way
`app.modules.appointments.infrastructure.providers_adapter` wraps
`ProviderQueryService`, without touching this file.

`get_definition_checksum` is not literally in spec 16.1's method list, but
both of the sibling agents' own specs assume Agent 1 exposes one (agent-2
spec 20.3 `getDefinitionChecksum`, agent-3 spec 18.3 `getDefinitionChecksum`)
— confirmed directly against the mock ports they've each already built
(`app.shared.screening_definitions.port.ScreeningDefinitionPort` and
`app.modules.screening.infrastructure.definitions_adapter.DefinitionPort`).
Computed on demand from the immutable published content (SHA-256 over a
canonical JSON serialisation, excluding volatile/audit fields) rather than
stored as a column, since a published version never changes and therefore
never needs an invalidation path.
"""

from __future__ import annotations

import hashlib
import json
import uuid

from app.modules.screening_definitions.application.definition_assembly import (
    assemble_definition_dict,
    load_definition_graph,
)
from app.modules.screening_definitions.domain.enums import VersionStatus
from app.modules.screening_definitions.domain.models import ScreeningTemplate, ScreeningTemplateVersion
from app.modules.screening_definitions.domain.repositories import (
    EvaluationRuleRepository,
    OptionRepository,
    QuestionRepository,
    RuleActionRepository,
    RuleConditionRepository,
    ScoringDimensionRepository,
    ScoringRuleRepository,
    SectionRepository,
    TemplateRepository,
    VersionRepository,
    VisibilityRuleRepository,
)
from app.modules.screening_definitions.infrastructure.providers_adapter import ProvidersAdapter

_EXCLUDED_CHECKSUM_FIELDS = frozenset({"created_at", "updated_at", "validation_status"})


def _compute_checksum(definition: dict) -> str:
    content = {k: v for k, v in definition.items() if k not in _EXCLUDED_CHECKSUM_FIELDS}
    canonical = json.dumps(content, sort_keys=True, default=str)
    return hashlib.sha256(canonical.encode()).hexdigest()


class DefinitionQueryService:
    def __init__(
        self,
        template_repo: TemplateRepository,
        version_repo: VersionRepository,
        section_repo: SectionRepository,
        question_repo: QuestionRepository,
        option_repo: OptionRepository,
        visibility_repo: VisibilityRuleRepository,
        dimension_repo: ScoringDimensionRepository,
        scoring_rule_repo: ScoringRuleRepository,
        evaluation_repo: EvaluationRuleRepository,
        condition_repo: RuleConditionRepository,
        action_repo: RuleActionRepository,
        providers: ProvidersAdapter,
    ) -> None:
        self._templates = template_repo
        self._versions = version_repo
        self._sections = section_repo
        self._questions = question_repo
        self._options = option_repo
        self._visibility = visibility_repo
        self._dimensions = dimension_repo
        self._scoring_rules = scoring_rule_repo
        self._evaluation = evaluation_repo
        self._conditions = condition_repo
        self._actions = action_repo
        self._providers = providers

    async def get_template(self, template_id: uuid.UUID) -> ScreeningTemplate | None:
        return await self._templates.get_by_id(template_id)

    async def get_version(self, version_id: uuid.UUID) -> ScreeningTemplateVersion | None:
        return await self._versions.get_by_id(version_id)

    async def get_current_published_version(
        self, template_id: uuid.UUID, at_timestamp=None
    ) -> ScreeningTemplateVersion | None:
        version = await self._versions.get_current_published(template_id)
        if version is None:
            return None
        if at_timestamp is not None and version.effective_from is not None and version.effective_from > at_timestamp:
            return None  # scheduled but not yet effective at the requested instant
        return version

    async def get_published_version_by_code(
        self, template_code: str, at_timestamp=None
    ) -> ScreeningTemplateVersion | None:
        template = await self._templates.get_by_code(template_code)
        if template is None:
            return None
        return await self.get_current_published_version(template.id, at_timestamp)

    async def _load_graph(self, version: ScreeningTemplateVersion) -> dict:
        return await load_definition_graph(
            version,
            sections_repo=self._sections,
            questions_repo=self._questions,
            options_repo=self._options,
            visibility_repo=self._visibility,
            dimensions_repo=self._dimensions,
            scoring_rules_repo=self._scoring_rules,
            evaluation_repo=self._evaluation,
            conditions_repo=self._conditions,
            actions_repo=self._actions,
        )

    async def get_complete_definition(self, version_id: uuid.UUID) -> dict | None:
        version = await self._versions.get_by_id(version_id)
        if version is None:
            return None
        graph = await self._load_graph(version)
        return assemble_definition_dict(version, graph)

    async def get_definition_checksum(self, version_id: uuid.UUID) -> str | None:
        definition = await self.get_complete_definition(version_id)
        if definition is None:
            return None
        return _compute_checksum(definition)

    async def is_version_published(self, version_id: uuid.UUID) -> bool:
        version = await self._versions.get_by_id(version_id)
        return version is not None and version.status == VersionStatus.PUBLISHED.value

    async def validate_applicability(
        self, version_id: uuid.UUID, provider_id: uuid.UUID | None, service_id: uuid.UUID | None
    ) -> bool:
        # `service_id` is accepted for interface fidelity with spec 16.1
        # but not yet checked against anything — no per-service targeting
        # field exists on `screening_templates` (only provider-type and
        # speciality), matching section 16.4's separate, still-unbuilt
        # `validateTemplateForService`.
        del service_id
        version = await self._versions.get_by_id(version_id)
        if version is None or version.status != VersionStatus.PUBLISHED.value:
            return False
        if provider_id is None:
            return True
        template = await self._templates.get_by_id(version.template_id)
        if template is None:
            return False
        if not template.applicable_provider_types:
            return True
        provider = await self._providers.get_provider(provider_id)
        return provider is not None and provider.provider_type in template.applicable_provider_types
