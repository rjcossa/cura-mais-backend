"""Screening assignment lifecycle (spec sections 8, 14)."""

from __future__ import annotations

import datetime
import math
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.core.envelope import ErrorEnvelope, success
from app.core.exceptions import PermissionDeniedError
from app.modules.identity.domain.enums import PermissionCode
from app.modules.screening_runtime.api.deps import (
    CurrentAuth,
    DbSession,
    flush_and_refresh,
    get_assignment_service,
)
from app.modules.screening_runtime.application.assignment_service import AssignmentService
from app.modules.screening_runtime.application.schemas import (
    AssignmentCreatedOut,
    AssignmentDetailOut,
    AssignmentSummaryOut,
    CancelAssignmentRequest,
    CreateAssignmentRequest,
    CurrentSessionSummaryOut,
    PagedAssignmentsOut,
    ReplaceAssignmentRequest,
)
from app.modules.screening_runtime.domain.exceptions import ScreeningRuntimeError
from app.modules.screening_runtime.domain.models import ScreeningAssignment
from app.modules.screening_runtime.infrastructure.definition_adapter import DefinitionAdapter
from app.modules.screening_runtime.infrastructure.repositories import SqlAlchemySessionRepository

internal_router = APIRouter(
    prefix="/internal/screenings/assignments",
    tags=["Screening — Internal Assignments"],
    responses={401: {"model": ErrorEnvelope}, 403: {"model": ErrorEnvelope}},
)

router = APIRouter(
    prefix="/screenings",
    tags=["Screening — Assignments"],
    responses={401: {"model": ErrorEnvelope}, 403: {"model": ErrorEnvelope}},
)


def _require(auth: CurrentAuth, code: str) -> None:
    if code not in auth.claims.permissions:
        raise PermissionDeniedError()


def _require_owner_or_internal(auth: CurrentAuth, assignment: ScreeningAssignment) -> None:
    is_owner = "SCREENING_ASSIGNMENT_READ_SELF" in auth.claims.permissions and assignment.patient_id == auth.user.id
    is_internal = PermissionCode.SCREENING_ASSIGNMENT_CREATE.value in auth.claims.permissions
    if not (is_owner or is_internal):
        raise PermissionDeniedError()


@internal_router.post("", summary="Create a screening assignment")
async def create_assignment(
    body: CreateAssignmentRequest,
    auth: CurrentAuth,
    db: DbSession,
    service: Annotated[AssignmentService, Depends(get_assignment_service)],
):
    _require(auth, PermissionCode.SCREENING_ASSIGNMENT_CREATE.value)
    assignment = await service.create_assignment(
        template_version_id=body.template_version_id,
        patient_id=body.patient_id,
        dependant_id=body.dependant_id,
        source_type=body.source_type,
        source_reference_id=body.source_reference_id,
        provider_id=body.provider_id,
        service_id=body.service_id,
        institution_id=body.institution_id,
        required=body.required,
        due_at=body.due_at,
        maximum_attempts=body.maximum_attempts,
        completion_policy=body.completion_policy,
        created_by=auth.user.id,
        now=datetime.datetime.now(datetime.UTC),
    )
    await flush_and_refresh(db, assignment)
    out = AssignmentCreatedOut(assignment_id=assignment.id, status=assignment.status, due_at=assignment.due_at)
    return success(out.model_dump(by_alias=True, mode="json"))


@internal_router.post("/{assignment_id}/cancel", summary="Cancel a screening assignment")
async def cancel_assignment(
    assignment_id: uuid.UUID,
    body: CancelAssignmentRequest,
    auth: CurrentAuth,
    db: DbSession,
    service: Annotated[AssignmentService, Depends(get_assignment_service)],
):
    _require(auth, PermissionCode.SCREENING_ASSIGNMENT_CANCEL.value)
    assignment = await service.get_assignment(assignment_id)
    assignment = await service.cancel_assignment(
        assignment,
        reason_code=body.reason_code,
        comments=body.comments,
        cancelled_by=auth.user.id,
        now=datetime.datetime.now(datetime.UTC),
    )
    await flush_and_refresh(db, assignment)
    return success({"id": str(assignment.id), "status": assignment.status})


@internal_router.post("/{assignment_id}/replace", summary="Replace a screening assignment with a new version")
async def replace_assignment(
    assignment_id: uuid.UUID,
    body: ReplaceAssignmentRequest,
    auth: CurrentAuth,
    db: DbSession,
    service: Annotated[AssignmentService, Depends(get_assignment_service)],
):
    _require(auth, PermissionCode.SCREENING_ASSIGNMENT_CREATE.value)
    assignment = await service.get_assignment(assignment_id)
    new_assignment = await service.replace_assignment(
        assignment,
        new_template_version_id=body.new_template_version_id,
        replaced_by=auth.user.id,
        now=datetime.datetime.now(datetime.UTC),
    )
    await flush_and_refresh(db, new_assignment)
    return success({"assignmentId": str(new_assignment.id), "status": new_assignment.status})


@router.get("/me/assignments", summary="List the current patient's screening assignments")
async def list_my_assignments(
    auth: CurrentAuth,
    service: Annotated[AssignmentService, Depends(get_assignment_service)],
    status: str | None = None,
    source_type: str | None = Query(default=None, alias="sourceType"),
    due_before: datetime.datetime | None = Query(default=None, alias="dueBefore"),
    page: int = Query(default=0, ge=0),
    size: int = Query(default=20, ge=1, le=100),
):
    _require(auth, PermissionCode.SCREENING_ASSIGNMENT_READ_SELF.value)
    statuses = status.split(",") if status else None
    assignments, total = await service.list_for_patient(
        auth.user.id, status=statuses, source_type=source_type, due_before=due_before, page=page, size=size
    )
    content = [
        AssignmentSummaryOut(
            id=a.id,
            template_version_id=a.template_version_id,
            status=a.status,
            source_type=a.source_type,
            required=a.required,
            due_at=a.due_at,
            provider_id=a.provider_id,
            service_id=a.service_id,
            created_at=a.created_at,
        ).model_dump(by_alias=True, mode="json")
        for a in assignments
    ]
    out = PagedAssignmentsOut(
        content=content, page=page, size=size, total_elements=total, total_pages=math.ceil(total / size) if size else 0
    )
    return success(out.model_dump(by_alias=True, mode="json"))


@router.get("/assignments/{assignment_id}", summary="Get a screening assignment")
async def get_assignment(
    assignment_id: uuid.UUID,
    auth: CurrentAuth,
    db: DbSession,
    service: Annotated[AssignmentService, Depends(get_assignment_service)],
):
    assignment = await service.get_assignment(assignment_id)
    _require_owner_or_internal(auth, assignment)

    definition = await DefinitionAdapter().get_published_version(assignment.template_version_id)
    if definition is None:
        raise ScreeningRuntimeError.for_code("SCREENING_ASSIGNMENT_VERSION_NOT_PUBLISHED")

    current_session = await SqlAlchemySessionRepository(db).get_active_for_assignment(assignment.id)

    out = AssignmentDetailOut(
        id=assignment.id,
        template_version_id=assignment.template_version_id,
        template_code=definition.template_code,
        name=definition.name,
        required=assignment.required,
        status=assignment.status,
        due_at=assignment.due_at,
        attempts_started=assignment.attempts_started,
        maximum_attempts=assignment.maximum_attempts,
        provider_id=assignment.provider_id,
        service_id=assignment.service_id,
        appointment_id=assignment.source_reference_id if assignment.source_type == "APPOINTMENT" else None,
        current_session=CurrentSessionSummaryOut(
            session_id=current_session.id,
            status=current_session.status,
            progress_percentage=current_session.progress_percentage,
        )
        if current_session
        else None,
        emergency_disclaimer=definition.resolve_text(definition.emergency_disclaimer, definition.default_language),
    )
    return success(out.model_dump(by_alias=True, mode="json"))
