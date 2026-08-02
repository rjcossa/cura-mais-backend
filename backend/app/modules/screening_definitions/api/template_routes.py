"""Template creation, listing, metadata updates and deactivation (spec
section 7).
"""

from __future__ import annotations

import math
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.core.envelope import ErrorEnvelope, success
from app.core.exceptions import PermissionDeniedError
from app.modules.identity.domain.enums import PermissionCode
from app.modules.screening_definitions.api.access import (
    require_template_read_access,
    require_template_write_access,
)
from app.modules.screening_definitions.api.deps import (
    CurrentAuth,
    DbSession,
    flush_and_refresh,
    get_providers_adapter,
    get_template_service,
)
from app.modules.screening_definitions.application.schemas import (
    CreateTemplateRequest,
    CreateTemplateResultOut,
    PagedTemplatesOut,
    TemplateOut,
    UpdateTemplateRequest,
)
from app.modules.screening_definitions.application.template_service import TemplateService
from app.modules.screening_definitions.domain.enums import OwnerType

router = APIRouter(
    prefix="/screening-definitions/templates",
    tags=["Screening Definitions — Templates"],
    responses={401: {"model": ErrorEnvelope}, 403: {"model": ErrorEnvelope}},
)


def _out(template) -> dict:
    return TemplateOut.model_validate(template, from_attributes=True).model_dump(by_alias=True, mode="json")


@router.post("", summary="Create a screening template")
async def create_template(
    body: CreateTemplateRequest,
    auth: CurrentAuth,
    db: DbSession,
    service: Annotated[TemplateService, Depends(get_template_service)],
):
    can_platform = PermissionCode.SCREENING_TEMPLATE_CREATE_PLATFORM.value in auth.claims.permissions
    can_self = PermissionCode.SCREENING_TEMPLATE_CREATE_SELF.value in auth.claims.permissions
    if not can_platform and not can_self:
        raise PermissionDeniedError()

    owner_type = body.owner_type
    owner_provider_id = body.owner_provider_id
    owner_institution_id = body.owner_institution_id

    if not can_platform:
        # A SELF-only caller may only author on behalf of their own
        # provider profile — never trust the client-supplied owner
        # fields for this, always derive from the authenticated user.
        provider = await get_providers_adapter(db).get_provider_by_user_id(auth.user.id)
        if provider is None:
            raise PermissionDeniedError()
        owner_type = OwnerType.PROVIDER.value
        owner_provider_id = provider.id
        owner_institution_id = None

    template, version = await service.create_template(
        actor_id=auth.user.id,
        code=body.code,
        name=body.name,
        description=body.description,
        template_type=body.template_type,
        owner_type=owner_type,
        owner_provider_id=owner_provider_id,
        owner_institution_id=owner_institution_id,
        applicable_provider_types=body.applicable_provider_types,
        applicable_speciality_ids=body.applicable_speciality_ids,
        default_language=body.default_language,
        supported_languages=body.supported_languages,
        requires_clinical_approval=body.requires_clinical_approval,
    )
    await flush_and_refresh(db, template, version)
    result = CreateTemplateResultOut(
        template_id=template.id, version_id=version.id, version_number=version.version_number, status=version.status
    )
    return success(result.model_dump(by_alias=True, mode="json"))


@router.get("", summary="List screening templates")
async def list_templates(
    auth: CurrentAuth,
    service: Annotated[TemplateService, Depends(get_template_service)],
    owner_type: Annotated[str | None, Query(alias="ownerType")] = None,
    owner_provider_id: Annotated[uuid.UUID | None, Query(alias="ownerProviderId")] = None,
    template_type: Annotated[str | None, Query(alias="templateType")] = None,
    status: Annotated[str | None, Query()] = None,
    published: Annotated[bool | None, Query()] = None,
    applicable_provider_type: Annotated[str | None, Query(alias="applicableProviderType")] = None,
    page: Annotated[int, Query(ge=0)] = 0,
    size: Annotated[int, Query(ge=1, le=100)] = 20,
    sort: Annotated[str | None, Query()] = None,
):
    can_platform = (
        PermissionCode.SCREENING_TEMPLATE_REVIEW.value in auth.claims.permissions
        or PermissionCode.SCREENING_TEMPLATE_CREATE_PLATFORM.value in auth.claims.permissions
    )
    can_self = PermissionCode.SCREENING_TEMPLATE_READ_SELF.value in auth.claims.permissions
    if not can_platform and not can_self:
        raise PermissionDeniedError()

    if not can_platform:
        # SELF-only callers only ever see their own provider's templates,
        # regardless of what ownerProviderId/ownerType they pass.
        owner_type = OwnerType.PROVIDER.value

    active = {"ACTIVE": True, "INACTIVE": False}.get(status) if status else None
    rows, total = await service.search_templates(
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
    content = [TemplateOut.model_validate(t, from_attributes=True) for t in rows]
    out = PagedTemplatesOut(
        content=content,
        page=page,
        size=size,
        total_elements=total,
        total_pages=max(1, math.ceil(total / size)) if total else 0,
    )
    return success(out.model_dump(by_alias=True, mode="json"))


@router.get("/{template_id}", summary="Get a screening template")
async def get_template(
    template_id: uuid.UUID,
    auth: CurrentAuth,
    db: DbSession,
    service: Annotated[TemplateService, Depends(get_template_service)],
):
    template = await service.get_template(template_id)
    await require_template_read_access(auth, db, template)
    return success(_out(template))


@router.patch("/{template_id}", summary="Update template metadata")
async def update_template(
    template_id: uuid.UUID,
    body: UpdateTemplateRequest,
    auth: CurrentAuth,
    db: DbSession,
    service: Annotated[TemplateService, Depends(get_template_service)],
):
    template = await service.get_template(template_id)
    await require_template_write_access(auth, db, template)
    updates = body.model_dump(exclude={"version"}, exclude_unset=True)
    template = await service.update_template_metadata(template, updates=updates, expected_version=body.version)
    await flush_and_refresh(db, template)
    return success(_out(template))


@router.post("/{template_id}/deactivate", summary="Deactivate a screening template")
async def deactivate_template(
    template_id: uuid.UUID,
    auth: CurrentAuth,
    db: DbSession,
    service: Annotated[TemplateService, Depends(get_template_service)],
):
    template = await service.get_template(template_id)
    await require_template_write_access(auth, db, template)
    template = await service.deactivate_template(template)
    await flush_and_refresh(db, template)
    return success(_out(template))
