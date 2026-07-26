"""Mock implementation of the Agent 1 Definition Interface (spec section
18.3). Agent 1 (screening template/rule authoring — see
`agent-specs/agent-1-screening-definition-authoring.md`) is a separate,
not-yet-built part of the Screening backend module; spec section 3.3
explicitly excludes "Template authoring" from what this agent implements.

Same "narrow interface today, in-memory mock behind it now" approach
`app.shared.payments.port` / `app.shared.consultation.port` already
established for Appointments' own missing dependencies — a real Agent 1
module will satisfy `DefinitionPort` later; nothing in
`application/evaluation_service.py` depends on this being a mock.

`register_definition(...)` is what tests (and the back-office
"simulate-response-submitted" endpoint used for manual REST-client
testing — `api/backoffice_routes.py`) use to seed a published definition
for a given `template_version_id`, standing in for "Agent 1 has published
version X with checksum Y."
"""

from __future__ import annotations

import uuid
from typing import Protocol

from app.modules.screening.domain.definitions import EvaluationDefinition


class DefinitionPort(Protocol):
    async def get_evaluation_definition(self, version_id: uuid.UUID) -> EvaluationDefinition | None: ...
    async def get_definition_checksum(self, version_id: uuid.UUID) -> str | None: ...


class MockDefinitionAdapter:
    def __init__(self) -> None:
        self._definitions: dict[uuid.UUID, EvaluationDefinition] = {}

    def register_definition(self, definition: EvaluationDefinition) -> None:
        self._definitions[definition.version_id] = definition

    async def get_evaluation_definition(self, version_id: uuid.UUID) -> EvaluationDefinition | None:
        return self._definitions.get(version_id)

    async def get_definition_checksum(self, version_id: uuid.UUID) -> str | None:
        definition = self._definitions.get(version_id)
        return definition.checksum if definition else None


_adapter: MockDefinitionAdapter | None = None


def get_definitions_adapter() -> MockDefinitionAdapter:
    global _adapter
    if _adapter is None:
        _adapter = MockDefinitionAdapter()
    return _adapter
