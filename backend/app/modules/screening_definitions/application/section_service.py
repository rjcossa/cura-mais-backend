"""Section authoring within a version (spec section 9)."""

from __future__ import annotations

import uuid

from app.modules.screening_definitions.application.guards import ensure_version_editable
from app.modules.screening_definitions.domain.events import ScreeningDefinitionEvent
from app.modules.screening_definitions.domain.exceptions import ScreeningDefinitionError
from app.modules.screening_definitions.domain.models import ScreeningSection, ScreeningTemplateVersion
from app.modules.screening_definitions.domain.repositories import (
    OutboxRepository,
    SectionRepository,
    VersionRepository,
)


class SectionService:
    def __init__(
        self, section_repo: SectionRepository, version_repo: VersionRepository, outbox_repo: OutboxRepository
    ) -> None:
        self._sections = section_repo
        self._versions = version_repo
        self._outbox = outbox_repo

    async def _get_editable_version(self, version_id: uuid.UUID) -> ScreeningTemplateVersion:
        version = await self._versions.get_by_id(version_id)
        if version is None:
            raise ScreeningDefinitionError.for_code("SCREENING_VERSION_NOT_FOUND")
        ensure_version_editable(version)
        return version

    async def get_section(self, section_id: uuid.UUID) -> ScreeningSection:
        section = await self._sections.get_by_id(section_id)
        if section is None:
            raise ScreeningDefinitionError.for_code("SCREENING_SECTION_NOT_FOUND")
        return section

    async def add_section(
        self,
        version_id: uuid.UUID,
        *,
        code: str,
        title: dict,
        description: dict | None,
        display_order: int,
        optional: bool,
    ) -> ScreeningSection:
        version = await self._get_editable_version(version_id)
        existing = await self._sections.list_for_version(version.id)
        if any(s.code == code for s in existing):
            raise ScreeningDefinitionError.for_code("SCREENING_SECTION_CODE_ALREADY_EXISTS")
        if any(s.display_order == display_order for s in existing):
            raise ScreeningDefinitionError.for_code("SCREENING_SECTION_ORDER_CONFLICT")

        section = ScreeningSection(
            version_id=version.id,
            code=code,
            title=title,
            description=description,
            display_order=display_order,
            optional=optional,
        )
        await self._sections.add(section)
        await self._outbox.enqueue(
            ScreeningDefinitionEvent.DEFINITION_CHANGED,
            {"versionId": str(version.id), "sectionId": str(section.id)},
            aggregate_id=version.template_id,
        )
        return section

    async def update_section(self, section_id: uuid.UUID, *, updates: dict, expected_version: int) -> ScreeningSection:
        section = await self.get_section(section_id)
        version = await self._get_editable_version(section.version_id)

        if section.version != expected_version:
            raise ScreeningDefinitionError.for_code("SCREENING_VERSION_CONFLICT")

        for field, value in updates.items():
            if value is not None:
                setattr(section, field, value)

        await self._outbox.enqueue(
            ScreeningDefinitionEvent.DEFINITION_CHANGED,
            {"versionId": str(version.id), "sectionId": str(section.id)},
            aggregate_id=version.template_id,
        )
        return section

    async def reorder_sections(
        self, version_id: uuid.UUID, *, ordered_section_ids: list[uuid.UUID]
    ) -> list[ScreeningSection]:
        version = await self._get_editable_version(version_id)
        sections = await self._sections.list_for_version(version.id)
        by_id = {s.id: s for s in sections}
        if set(ordered_section_ids) != set(by_id):
            raise ScreeningDefinitionError.for_code(
                "SCREENING_TEMPLATE_INVALID", "The reorder list must include every section in the version exactly once."
            )

        # Two-phase renumbering avoids transiently colliding with the
        # unique (version_id, display_order) constraint mid-loop.
        for section in sections:
            section.display_order += len(sections)
        await self._sections.flush()
        for index, section_id in enumerate(ordered_section_ids):
            by_id[section_id].display_order = index
        await self._outbox.enqueue(
            ScreeningDefinitionEvent.DEFINITION_CHANGED,
            {"versionId": str(version.id), "reordered": "sections"},
            aggregate_id=version.template_id,
        )
        return sorted(sections, key=lambda s: s.display_order)

    async def delete_section(self, section_id: uuid.UUID) -> None:
        section = await self.get_section(section_id)
        version = await self._get_editable_version(section.version_id)
        await self._sections.delete(section)
        await self._outbox.enqueue(
            ScreeningDefinitionEvent.DEFINITION_CHANGED,
            {"versionId": str(version.id), "deletedSectionId": str(section_id)},
            aggregate_id=version.template_id,
        )
