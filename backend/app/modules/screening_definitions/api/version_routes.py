"""Version listing, the complete-definition read model, cloning,
validation, review submission, approval/rejection and
publication/retirement (spec section 8).
"""

from __future__ import annotations

import datetime
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends

from app.core.envelope import ErrorEnvelope, success
from app.modules.screening_definitions.api.access import (
    require_approve_permission,
    require_publish_permission,
    require_retire_permission,
    require_template_read_access,
    require_template_submit_access,
    require_template_write_access,
)
from app.modules.screening_definitions.api.deps import (
    CurrentAuth,
    DbSession,
    flush_and_refresh,
    get_template_service,
    get_version_service,
)
from app.modules.screening_definitions.application.schemas import (
    ApproveVersionRequest,
    CloneVersionRequest,
    PublishVersionRequest,
    RejectVersionRequest,
    SubmitReviewRequest,
    UpdateVersionContentRequest,
    ValidationResultOut,
    VersionDetailOut,
    VersionSummaryOut,
)
from app.modules.screening_definitions.application.template_service import TemplateService
from app.modules.screening_definitions.application.version_service import VersionService

router = APIRouter(
    prefix="/screening-definitions",
    tags=["Screening Definitions — Versions"],
    responses={401: {"model": ErrorEnvelope}, 403: {"model": ErrorEnvelope}},
)


def _summary_out(version) -> dict:
    return VersionSummaryOut.model_validate(version, from_attributes=True).model_dump(by_alias=True, mode="json")


async def _load(version_service: VersionService, template_service: TemplateService, version_id: uuid.UUID):
    version = await version_service.get_version(version_id)
    template = await template_service.get_template(version.template_id)
    return version, template


@router.get("/templates/{template_id}/versions", summary="List versions of a template")
async def list_versions(
    template_id: uuid.UUID,
    auth: CurrentAuth,
    db: DbSession,
    template_service: Annotated[TemplateService, Depends(get_template_service)],
    version_service: Annotated[VersionService, Depends(get_version_service)],
):
    template = await template_service.get_template(template_id)
    await require_template_read_access(auth, db, template)
    versions = await version_service.list_versions(template_id)
    return success([_summary_out(v) for v in versions])


@router.get("/versions/{version_id}", summary="Get the complete definition of a version")
async def get_version(
    version_id: uuid.UUID,
    auth: CurrentAuth,
    db: DbSession,
    template_service: Annotated[TemplateService, Depends(get_template_service)],
    version_service: Annotated[VersionService, Depends(get_version_service)],
):
    version, template = await _load(version_service, template_service, version_id)
    await require_template_read_access(auth, db, template)
    definition = await version_service.get_complete_definition(version)
    return success(VersionDetailOut.model_validate(definition).model_dump(by_alias=True, mode="json"))


@router.patch(
    "/versions/{version_id}",
    summary="Update a draft version's own content (introduction/completion/emergency-disclaimer text, estimated "
    "duration)",
)
async def update_version_content(
    version_id: uuid.UUID,
    body: UpdateVersionContentRequest,
    auth: CurrentAuth,
    db: DbSession,
    template_service: Annotated[TemplateService, Depends(get_template_service)],
    version_service: Annotated[VersionService, Depends(get_version_service)],
):
    version, template = await _load(version_service, template_service, version_id)
    await require_template_write_access(auth, db, template)
    updates = body.model_dump(exclude={"version"}, exclude_unset=True)
    version = await version_service.update_content(version, updates=updates, expected_version=body.version)
    await flush_and_refresh(db, version)
    return success(_summary_out(version))


@router.post("/versions/{version_id}/clone", summary="Clone a version into a new draft")
async def clone_version(
    version_id: uuid.UUID,
    body: CloneVersionRequest,
    auth: CurrentAuth,
    db: DbSession,
    template_service: Annotated[TemplateService, Depends(get_template_service)],
    version_service: Annotated[VersionService, Depends(get_version_service)],
):
    version, template = await _load(version_service, template_service, version_id)
    await require_template_write_access(auth, db, template)
    new_version = await version_service.clone_version(
        version, actor_id=auth.user.id, change_summary=body.change_summary
    )
    await flush_and_refresh(db, new_version)
    return success(_summary_out(new_version))


@router.post("/versions/{version_id}/validate", summary="Validate a version without submitting")
async def validate_version(
    version_id: uuid.UUID,
    auth: CurrentAuth,
    db: DbSession,
    template_service: Annotated[TemplateService, Depends(get_template_service)],
    version_service: Annotated[VersionService, Depends(get_version_service)],
):
    version, template = await _load(version_service, template_service, version_id)
    await require_template_read_access(auth, db, template)
    result = await version_service.validate_version(version)
    return success(ValidationResultOut.model_validate(result).model_dump(by_alias=True, mode="json"))


@router.post("/versions/{version_id}/submit-review", summary="Submit a version for review")
async def submit_for_review(
    version_id: uuid.UUID,
    body: SubmitReviewRequest,
    auth: CurrentAuth,
    db: DbSession,
    template_service: Annotated[TemplateService, Depends(get_template_service)],
    version_service: Annotated[VersionService, Depends(get_version_service)],
):
    version, template = await _load(version_service, template_service, version_id)
    await require_template_submit_access(auth, db, template)
    now = datetime.datetime.now(datetime.UTC)
    version, validation = await version_service.submit_for_review(
        version,
        actor_id=auth.user.id,
        change_summary=body.change_summary,
        clinical_rationale=body.clinical_rationale,
        now=now,
    )
    await flush_and_refresh(db, version)
    return success(
        {
            **_summary_out(version),
            "validationStatus": ValidationResultOut.model_validate(validation).model_dump(by_alias=True, mode="json"),
        }
    )


@router.post("/versions/{version_id}/approve", summary="Approve a version in review")
async def approve_version(
    version_id: uuid.UUID,
    body: ApproveVersionRequest,
    auth: CurrentAuth,
    db: DbSession,
    template_service: Annotated[TemplateService, Depends(get_template_service)],
    version_service: Annotated[VersionService, Depends(get_version_service)],
):
    require_approve_permission(auth)
    version, _template = await _load(version_service, template_service, version_id)
    now = datetime.datetime.now(datetime.UTC)
    version = await version_service.approve_version(version, actor_id=auth.user.id, comments=body.comments, now=now)
    await flush_and_refresh(db, version)
    return success(_summary_out(version))


@router.post("/versions/{version_id}/reject", summary="Reject a version in review")
async def reject_version(
    version_id: uuid.UUID,
    body: RejectVersionRequest,
    auth: CurrentAuth,
    db: DbSession,
    template_service: Annotated[TemplateService, Depends(get_template_service)],
    version_service: Annotated[VersionService, Depends(get_version_service)],
):
    require_approve_permission(auth)
    version, _template = await _load(version_service, template_service, version_id)
    now = datetime.datetime.now(datetime.UTC)
    version = await version_service.reject_version(
        version, actor_id=auth.user.id, reason_code=body.reason_code, comments=body.comments, now=now
    )
    await flush_and_refresh(db, version)
    return success(_summary_out(version))


@router.post("/versions/{version_id}/publish", summary="Publish an approved version")
async def publish_version(
    version_id: uuid.UUID,
    body: PublishVersionRequest,
    auth: CurrentAuth,
    db: DbSession,
    template_service: Annotated[TemplateService, Depends(get_template_service)],
    version_service: Annotated[VersionService, Depends(get_version_service)],
):
    require_publish_permission(auth)
    version, _template = await _load(version_service, template_service, version_id)
    now = datetime.datetime.now(datetime.UTC)
    version = await version_service.publish_version(
        version,
        actor_id=auth.user.id,
        effective_from=body.effective_from,
        effective_until=body.effective_until,
        now=now,
    )
    await flush_and_refresh(db, version)
    return success(_summary_out(version))


@router.post("/versions/{version_id}/retire", summary="Retire a published version")
async def retire_version(
    version_id: uuid.UUID,
    auth: CurrentAuth,
    db: DbSession,
    template_service: Annotated[TemplateService, Depends(get_template_service)],
    version_service: Annotated[VersionService, Depends(get_version_service)],
):
    require_retire_permission(auth)
    version, _template = await _load(version_service, template_service, version_id)
    now = datetime.datetime.now(datetime.UTC)
    version = await version_service.retire_version(version, actor_id=auth.user.id, now=now)
    await flush_and_refresh(db, version)
    return success(_summary_out(version))
