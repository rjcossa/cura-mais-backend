"""Review assignment and checklist tracking (spec section 14)."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends

from app.core.envelope import ErrorEnvelope, success
from app.modules.screening_definitions.api.access import (
    require_review_permission,
    require_template_read_access,
)
from app.modules.screening_definitions.api.deps import (
    CurrentAuth,
    DbSession,
    flush_and_refresh,
    get_approval_service,
    get_template_service,
    get_version_service,
)
from app.modules.screening_definitions.application.approval_service import ApprovalService
from app.modules.screening_definitions.application.schemas import (
    ApprovalOut,
    ApprovalStatusOut,
    AssignReviewerRequest,
    ChecklistUpdateRequest,
)
from app.modules.screening_definitions.application.template_service import TemplateService
from app.modules.screening_definitions.application.version_service import VersionService

router = APIRouter(
    prefix="/screening-definitions/versions",
    tags=["Screening Definitions — Approval"],
    responses={401: {"model": ErrorEnvelope}, 403: {"model": ErrorEnvelope}},
)


def _status_out(status: dict) -> dict:
    return ApprovalStatusOut(
        version_id=status["version_id"],
        latest=ApprovalOut.model_validate(status["latest"], from_attributes=True) if status["latest"] else None,
        history=[ApprovalOut.model_validate(a, from_attributes=True) for a in status["history"]],
    ).model_dump(by_alias=True, mode="json")


@router.get("/{version_id}/approval", summary="Get approval status for a version")
async def get_approval_status(
    version_id: uuid.UUID,
    auth: CurrentAuth,
    db: DbSession,
    template_service: Annotated[TemplateService, Depends(get_template_service)],
    version_service: Annotated[VersionService, Depends(get_version_service)],
    service: Annotated[ApprovalService, Depends(get_approval_service)],
):
    version = await version_service.get_version(version_id)
    template = await template_service.get_template(version.template_id)
    await require_template_read_access(auth, db, template)
    status = await service.get_status(version_id)
    return success(_status_out(status))


@router.post("/{version_id}/approval/assign", summary="Assign a reviewer to a version")
async def assign_reviewer(
    version_id: uuid.UUID,
    body: AssignReviewerRequest,
    auth: CurrentAuth,
    db: DbSession,
    service: Annotated[ApprovalService, Depends(get_approval_service)],
):
    require_review_permission(auth)
    approval = await service.assign_reviewer(version_id, reviewer_id=body.reviewer_id)
    await flush_and_refresh(db, approval)
    return success(ApprovalOut.model_validate(approval, from_attributes=True).model_dump(by_alias=True, mode="json"))


@router.put("/{version_id}/approval/checklist", summary="Record the review checklist for a version")
async def record_checklist(
    version_id: uuid.UUID,
    body: ChecklistUpdateRequest,
    auth: CurrentAuth,
    db: DbSession,
    service: Annotated[ApprovalService, Depends(get_approval_service)],
):
    require_review_permission(auth)
    approval = await service.record_checklist(
        version_id, actor_id=auth.user.id, checklist_results=body.checklist_results, comments=body.comments
    )
    await flush_and_refresh(db, approval)
    return success(ApprovalOut.model_validate(approval, from_attributes=True).model_dump(by_alias=True, mode="json"))
