"""Screening Definition module port (Agent 2 spec sections 4, 14, 20.3) and
an in-memory mock adapter standing in for it.

Agent 1 (screening template authoring/publishing — see
`agent-specs/agent-1-screening-definition-authoring.md`) doesn't exist as a
real module yet. This mirrors exactly how `app.shared.documents` and
`app.shared.payments` stand in for modules that don't exist for real: a
narrow interface the real Agent 1 module will satisfy later, with a mock
behind it now so Agent 2 (screening runtime — this module) can be built
and tested end-to-end today.

**What's genuinely different about this mock compared to Payments/
Documents:** those are thin behavioural stand-ins (a payment either
succeeds or fails). A "published screening definition" is *structural*
data — sections, questions, options, visibility rules — that Agent 2's
own runtime logic (visibility evaluation, answer validation, progress
calculation) must operate over to be meaningfully testable. So this mock
is a small in-memory store of fully-formed `PublishedDefinition` values
that tests/dev-seeding register directly, rather than a service that
computes anything itself — exactly the boundary spec section 4 draws:
"[visibility evaluation] must use the published definition supplied by
Agent 1," i.e. Agent 1 supplies data, Agent 2 supplies the evaluation
engine (see `app.modules.screening_runtime.domain.navigation`).

Localised text fields (`prompt`, `title`, `help_text`) are kept as
`dict[locale, text]`, matching Agent 1 spec section 15.3/15.4's `JSONB`
`title`/`prompt` columns exactly, so Agent 2's own locale-resolution logic
(spec section 9.3: "the response should contain ... structure appropriate
to the patient's answers **and locale**") has real shape to resolve
against instead of a single hard-coded string.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Protocol


@dataclass(slots=True)
class PublishedOption:
    value_code: str
    label: dict[str, str]
    display_order: int = 0
    score_value: float | None = None
    active: bool = True


@dataclass(slots=True)
class PublishedQuestion:
    id: uuid.UUID
    code: str
    question_type: str
    section_code: str
    prompt: dict[str, str]
    help_text: dict[str, str] | None = None
    required: bool = False
    display_order: int = 0
    clinical_data_code: str | None = None
    options: list[PublishedOption] = field(default_factory=list)
    # Free-form per-type configuration the answer validator reads from —
    # e.g. {"minValue": 30, "maxValue": 45, "warningMin": 35, "warningMax":
    # 39, "unit": "CELSIUS"} for a TEMPERATURE question, or {"maxSelections":
    # 3} for a MULTIPLE_CHOICE question. Mirrors Agent 1 spec 15.4's
    # `answer_configuration JSONB` column exactly.
    answer_configuration: dict = field(default_factory=dict)
    active: bool = True


@dataclass(slots=True)
class PublishedSection:
    code: str
    title: dict[str, str]
    display_order: int = 0
    optional: bool = False


@dataclass(slots=True)
class VisibilityCondition:
    source_question_code: str
    comparison: str
    value: object = None


@dataclass(slots=True)
class VisibilityRule:
    target_type: str  # SECTION | QUESTION
    target_code: str
    operator: str = "AND"  # AND | OR
    conditions: list[VisibilityCondition] = field(default_factory=list)


@dataclass(slots=True)
class PublishedDefinition:
    template_id: uuid.UUID
    version_id: uuid.UUID
    version_number: int
    template_code: str
    name: str
    default_language: str
    checksum: str
    sections: list[PublishedSection] = field(default_factory=list)
    questions: list[PublishedQuestion] = field(default_factory=list)
    visibility_rules: list[VisibilityRule] = field(default_factory=list)
    emergency_disclaimer: dict[str, str] | None = None
    published: bool = True
    retired: bool = False

    def question_by_code(self, code: str) -> PublishedQuestion | None:
        return next((q for q in self.questions if q.code == code), None)

    def section_by_code(self, code: str) -> PublishedSection | None:
        return next((s for s in self.sections if s.code == code), None)

    def resolve_text(self, localised: dict[str, str] | None, locale: str) -> str | None:
        if not localised:
            return None
        return localised.get(locale) or localised.get(self.default_language) or next(iter(localised.values()), None)


class ScreeningDefinitionPort(Protocol):
    async def get_published_version(self, version_id: uuid.UUID) -> PublishedDefinition | None: ...
    async def get_current_published_version(self, template_code: str) -> PublishedDefinition | None: ...
    async def is_version_published(self, version_id: uuid.UUID) -> bool: ...
    async def get_definition_checksum(self, version_id: uuid.UUID) -> str | None: ...
    async def validate_applicability(
        self, version_id: uuid.UUID, provider_id: uuid.UUID | None, service_id: uuid.UUID | None
    ) -> bool: ...


class MockScreeningDefinitionAdapter:
    """In-memory stand-in for Agent 1. Process-lifetime only (not
    persisted) — fine for local development and tests since Agent 2 never
    needs to survive a restart with the same definitions loaded; see
    `app.modules.screening_runtime.infrastructure.sample_definitions` for
    what registers a couple of ready-to-use definitions at app startup so
    the `.http` collection has real `versionId`s to book against.
    """

    def __init__(self) -> None:
        self._definitions: dict[uuid.UUID, PublishedDefinition] = {}

    def register_definition(self, definition: PublishedDefinition) -> None:
        self._definitions[definition.version_id] = definition

    async def get_published_version(self, version_id: uuid.UUID) -> PublishedDefinition | None:
        return self._definitions.get(version_id)

    async def get_current_published_version(self, template_code: str) -> PublishedDefinition | None:
        candidates = [
            d
            for d in self._definitions.values()
            if d.template_code == template_code and d.published and not d.retired
        ]
        if not candidates:
            return None
        return max(candidates, key=lambda d: d.version_number)

    async def is_version_published(self, version_id: uuid.UUID) -> bool:
        definition = self._definitions.get(version_id)
        return definition is not None and definition.published and not definition.retired

    async def get_definition_checksum(self, version_id: uuid.UUID) -> str | None:
        definition = self._definitions.get(version_id)
        return definition.checksum if definition else None

    async def validate_applicability(
        self, version_id: uuid.UUID, provider_id: uuid.UUID | None, service_id: uuid.UUID | None
    ) -> bool:
        # No real applicability targeting (applicable_provider_types /
        # applicable_speciality_ids, Agent 1 spec 7.1) exists to check
        # against yet — every published version is treated as universally
        # applicable, same "permissive until the real module exists"
        # posture `app.shared.screening`'s eligibility mock already takes.
        return await self.is_version_published(version_id)


_adapter: MockScreeningDefinitionAdapter | None = None


def get_screening_definition_adapter() -> MockScreeningDefinitionAdapter:
    global _adapter
    if _adapter is None:
        _adapter = MockScreeningDefinitionAdapter()
    return _adapter
