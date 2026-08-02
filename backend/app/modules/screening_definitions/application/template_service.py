"""Template creation, listing, metadata updates and deactivation (spec
section 7). Creating a template also creates its version 1 (spec 5.1),
since a template with no version has nothing an author could ever edit.
"""

from __future__ import annotations

import uuid

from app.modules.screening_definitions.domain.enums import OwnerType, VersionStatus
from app.modules.screening_definitions.domain.events import ScreeningDefinitionEvent
from app.modules.screening_definitions.domain.exceptions import ScreeningDefinitionError
from app.modules.screening_definitions.domain.models import (
    ScreeningTemplate,
    ScreeningTemplateStatusHistory,
    ScreeningTemplateVersion,
)
from app.modules.screening_definitions.domain.repositories import (
    OutboxRepository,
    StatusHistoryRepository,
    TemplateRepository,
    VersionRepository,
)
from app.modules.screening_definitions.infrastructure.providers_adapter import ProvidersAdapter
from app.shared.institution.port import InstitutionPort


class TemplateService:
    def __init__(
        self,
        template_repo: TemplateRepository,
        version_repo: VersionRepository,
        status_history_repo: StatusHistoryRepository,
        outbox_repo: OutboxRepository,
        providers: ProvidersAdapter,
        institutions: InstitutionPort,
    ) -> None:
        self._templates = template_repo
        self._versions = version_repo
        self._status_history = status_history_repo
        self._outbox = outbox_repo
        self._providers = providers
        self._institutions = institutions

    async def create_template(
        self,
        *,
        actor_id: uuid.UUID,
        code: str,
        name: str,
        description: str | None,
        template_type: str,
        owner_type: str,
        owner_provider_id: uuid.UUID | None,
        owner_institution_id: uuid.UUID | None,
        applicable_provider_types: list[str],
        applicable_speciality_ids: list[uuid.UUID],
        default_language: str,
        supported_languages: list[str],
        requires_clinical_approval: bool,
    ) -> tuple[ScreeningTemplate, ScreeningTemplateVersion]:
        if default_language not in supported_languages:
            raise ScreeningDefinitionError.for_code(
                "SCREENING_TEMPLATE_INVALID", "The default language must be included in supported languages."
            )

        await self._validate_owner_reference(
            owner_type=owner_type, owner_provider_id=owner_provider_id, owner_institution_id=owner_institution_id
        )

        if applicable_speciality_ids:
            resolved = await self._providers.list_specialities(applicable_speciality_ids)
            if len(resolved) != len(set(applicable_speciality_ids)):
                raise ScreeningDefinitionError.for_code(
                    "SCREENING_TEMPLATE_INVALID", "One or more applicable specialities do not exist."
                )

        if await self._templates.get_by_code(code) is not None:
            raise ScreeningDefinitionError.for_code("SCREENING_TEMPLATE_CODE_ALREADY_EXISTS")

        template = ScreeningTemplate(
            code=code,
            name=name,
            description=description,
            template_type=template_type,
            owner_type=owner_type,
            owner_provider_id=owner_provider_id,
            owner_institution_id=owner_institution_id,
            applicable_provider_types=list(applicable_provider_types),
            applicable_speciality_ids=[str(sid) for sid in applicable_speciality_ids],
            default_language=default_language,
            supported_languages=list(supported_languages),
            requires_clinical_approval=requires_clinical_approval,
            active=True,
            created_by=actor_id,
        )
        await self._templates.add(template)

        version = ScreeningTemplateVersion(
            template_id=template.id,
            version_number=1,
            status=VersionStatus.DRAFT.value,
            created_by=actor_id,
        )
        await self._versions.add(version)

        await self._status_history.add(
            ScreeningTemplateStatusHistory(
                version_id=version.id, previous_status=None, new_status=VersionStatus.DRAFT.value, changed_by=actor_id
            )
        )

        await self._outbox.enqueue(
            ScreeningDefinitionEvent.TEMPLATE_CREATED,
            {"templateId": str(template.id), "code": template.code, "ownerType": template.owner_type},
            aggregate_id=template.id,
        )
        await self._outbox.enqueue(
            ScreeningDefinitionEvent.VERSION_CREATED,
            {"templateId": str(template.id), "versionId": str(version.id), "versionNumber": version.version_number},
            aggregate_id=template.id,
        )
        return template, version

    async def _validate_owner_reference(
        self, *, owner_type: str, owner_provider_id: uuid.UUID | None, owner_institution_id: uuid.UUID | None
    ) -> None:
        if owner_type == OwnerType.PLATFORM.value:
            if owner_provider_id is not None or owner_institution_id is not None:
                raise ScreeningDefinitionError.for_code("SCREENING_TEMPLATE_OWNER_INVALID")
        elif owner_type == OwnerType.PROVIDER.value:
            if owner_provider_id is None:
                raise ScreeningDefinitionError.for_code("SCREENING_TEMPLATE_OWNER_INVALID")
            provider = await self._providers.get_provider(owner_provider_id)
            if provider is None:
                raise ScreeningDefinitionError.for_code(
                    "SCREENING_TEMPLATE_OWNER_INVALID", "The owning provider was not found."
                )
        elif owner_type == OwnerType.INSTITUTION.value:
            if owner_institution_id is None:
                raise ScreeningDefinitionError.for_code("SCREENING_TEMPLATE_OWNER_INVALID")
            profile = await self._institutions.get_institution_profile(owner_institution_id)
            if not profile.exists:
                raise ScreeningDefinitionError.for_code(
                    "SCREENING_TEMPLATE_OWNER_INVALID", "The owning institution was not found."
                )
        else:
            raise ScreeningDefinitionError.for_code("SCREENING_TEMPLATE_OWNER_INVALID", "Unrecognised owner type.")

    async def search_templates(
        self,
        *,
        owner_type: str | None = None,
        owner_provider_id: uuid.UUID | None = None,
        template_type: str | None = None,
        active: bool | None = None,
        published: bool | None = None,
        applicable_provider_type: str | None = None,
        page: int = 0,
        size: int = 20,
        sort: str | None = None,
    ) -> tuple[list[ScreeningTemplate], int]:
        return await self._templates.search(
            owner_type=owner_type,
            owner_provider_id=owner_provider_id,
            template_type=template_type,
            active=active,
            published=published,
            applicable_provider_type=applicable_provider_type,
            page=page,
            size=size,
            sort=sort,
        )

    async def get_template(self, template_id: uuid.UUID) -> ScreeningTemplate:
        template = await self._templates.get_by_id(template_id)
        if template is None:
            raise ScreeningDefinitionError.for_code("SCREENING_TEMPLATE_NOT_FOUND")
        return template

    async def update_template_metadata(
        self, template: ScreeningTemplate, *, updates: dict, expected_version: int
    ) -> ScreeningTemplate:
        if template.version != expected_version:
            raise ScreeningDefinitionError.for_code("SCREENING_VERSION_CONFLICT")

        if "applicable_speciality_ids" in updates and updates["applicable_speciality_ids"] is not None:
            speciality_ids = updates["applicable_speciality_ids"]
            if speciality_ids:
                resolved = await self._providers.list_specialities(speciality_ids)
                if len(resolved) != len(set(speciality_ids)):
                    raise ScreeningDefinitionError.for_code(
                        "SCREENING_TEMPLATE_INVALID", "One or more applicable specialities do not exist."
                    )
            updates["applicable_speciality_ids"] = [str(sid) for sid in speciality_ids]

        supported_languages = updates.get("supported_languages", template.supported_languages)
        if updates.get("supported_languages") is not None and template.default_language not in supported_languages:
            raise ScreeningDefinitionError.for_code(
                "SCREENING_TEMPLATE_INVALID", "The default language must remain included in supported languages."
            )

        for field, value in updates.items():
            if value is not None:
                setattr(template, field, value)

        await self._outbox.enqueue(
            ScreeningDefinitionEvent.TEMPLATE_METADATA_UPDATED,
            {"templateId": str(template.id)},
            aggregate_id=template.id,
        )
        return template

    async def deactivate_template(self, template: ScreeningTemplate) -> ScreeningTemplate:
        template.active = False
        await self._outbox.enqueue(
            ScreeningDefinitionEvent.TEMPLATE_DEACTIVATED, {"templateId": str(template.id)}, aggregate_id=template.id
        )
        return template
