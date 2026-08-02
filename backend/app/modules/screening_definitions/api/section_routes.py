"""Section authoring within a version (spec section 9)."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends

from app.core.envelope import ErrorEnvelope, success
from app.modules.screening_definitions.api.access import require_template_write_access
from app.modules.screening_definitions.api.deps import (
    CurrentAuth,
    DbSession,
    flush_and_refresh,
    get_section_service,
    get_template_service,
    get_version_service,
)
from app.modules.screening_definitions.application.schemas import (
    CreateSectionRequest,
    ReorderSectionsRequest,
    SectionOut,
    UpdateSectionRequest,
)
from app.modules.screening_definitions.application.section_service import SectionService
from app.modules.screening_definitions.application.template_service import TemplateService
from app.modules.screening_definitions.application.version_service import VersionService

router = APIRouter(
    prefix="/screening-definitions",
    tags=["Screening Definitions — Sections"],
    responses={401: {"model": ErrorEnvelope}, 403: {"model": ErrorEnvelope}},
)


def _out(section) -> dict:
    return SectionOut.model_validate(section, from_attributes=True).model_dump(by_alias=True, mode="json")


async def _require_write_for_version(
    auth: CurrentAuth,
    db: DbSession,
    template_service: TemplateService,
    version_service: VersionService,
    version_id: uuid.UUID,
) -> None:
    version = await version_service.get_version(version_id)
    template = await template_service.get_template(version.template_id)
    await require_template_write_access(auth, db, template)


@router.post("/versions/{version_id}/sections", summary="Add a section to a version")
async def add_section(
    version_id: uuid.UUID,
    body: CreateSectionRequest,
    auth: CurrentAuth,
    db: DbSession,
    template_service: Annotated[TemplateService, Depends(get_template_service)],
    version_service: Annotated[VersionService, Depends(get_version_service)],
    service: Annotated[SectionService, Depends(get_section_service)],
):
    await _require_write_for_version(auth, db, template_service, version_service, version_id)
    section = await service.add_section(
        version_id,
        code=body.code,
        title=body.title,
        description=body.description,
        display_order=body.display_order,
        optional=body.optional,
    )
    await flush_and_refresh(db, section)
    return success(_out(section))


@router.patch("/sections/{section_id}", summary="Update a section")
async def update_section(
    section_id: uuid.UUID,
    body: UpdateSectionRequest,
    auth: CurrentAuth,
    db: DbSession,
    template_service: Annotated[TemplateService, Depends(get_template_service)],
    version_service: Annotated[VersionService, Depends(get_version_service)],
    service: Annotated[SectionService, Depends(get_section_service)],
):
    section = await service.get_section(section_id)
    await _require_write_for_version(auth, db, template_service, version_service, section.version_id)
    updates = body.model_dump(exclude={"version"}, exclude_unset=True)
    section = await service.update_section(section_id, updates=updates, expected_version=body.version)
    await flush_and_refresh(db, section)
    return success(_out(section))


@router.put("/versions/{version_id}/sections/order", summary="Reorder sections within a version")
async def reorder_sections(
    version_id: uuid.UUID,
    body: ReorderSectionsRequest,
    auth: CurrentAuth,
    db: DbSession,
    template_service: Annotated[TemplateService, Depends(get_template_service)],
    version_service: Annotated[VersionService, Depends(get_version_service)],
    service: Annotated[SectionService, Depends(get_section_service)],
):
    await _require_write_for_version(auth, db, template_service, version_service, version_id)
    sections = await service.reorder_sections(version_id, ordered_section_ids=body.ordered_section_ids)
    await flush_and_refresh(db, *sections)
    return success([_out(s) for s in sections])


@router.delete("/sections/{section_id}", summary="Delete a section")
async def delete_section(
    section_id: uuid.UUID,
    auth: CurrentAuth,
    db: DbSession,
    template_service: Annotated[TemplateService, Depends(get_template_service)],
    version_service: Annotated[VersionService, Depends(get_version_service)],
    service: Annotated[SectionService, Depends(get_section_service)],
):
    section = await service.get_section(section_id)
    await _require_write_for_version(auth, db, template_service, version_service, section.version_id)
    await service.delete_section(section_id)
    return success({"deleted": True})
