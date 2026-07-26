"""Agent 1 (screening definition/authoring) integration (spec section
20.3). Thin wrapper around the shared mock port
(`app.shared.screening_definitions.port`), constructed fresh per call
site like every other cross-module adapter in this codebase — even though
the mock itself has no database dependency, wrapping it keeps the
application layer depending on a narrow, module-owned interface rather
than importing the shared port directly, so swapping in a real Agent 1
client later only touches this one file.
"""

from __future__ import annotations

import uuid

from app.shared.screening_definitions.port import (
    PublishedDefinition,
    ScreeningDefinitionPort,
    get_screening_definition_adapter,
)


class DefinitionAdapter:
    def __init__(self, port: ScreeningDefinitionPort | None = None) -> None:
        self._port = port or get_screening_definition_adapter()

    async def get_published_version(self, version_id: uuid.UUID) -> PublishedDefinition | None:
        return await self._port.get_published_version(version_id)

    async def get_current_published_version(self, template_code: str) -> PublishedDefinition | None:
        return await self._port.get_current_published_version(template_code)

    async def is_version_published(self, version_id: uuid.UUID) -> bool:
        return await self._port.is_version_published(version_id)

    async def get_definition_checksum(self, version_id: uuid.UUID) -> str | None:
        return await self._port.get_definition_checksum(version_id)

    async def validate_applicability(
        self, version_id: uuid.UUID, provider_id: uuid.UUID | None, service_id: uuid.UUID | None
    ) -> bool:
        return await self._port.validate_applicability(version_id, provider_id, service_id)
