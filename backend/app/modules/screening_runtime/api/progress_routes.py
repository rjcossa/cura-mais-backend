"""Progress and completion-validation endpoints (spec section 12)."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends

from app.core.envelope import ErrorEnvelope, success
from app.core.exceptions import PermissionDeniedError
from app.modules.identity.domain.enums import PermissionCode
from app.modules.screening_runtime.api.deps import CurrentAuth, get_progress_service, get_session_service
from app.modules.screening_runtime.application.progress_service import ProgressService
from app.modules.screening_runtime.application.schemas import (
    ProgressOut,
    ValidateCompletionOut,
    ValidationIssueOut,
)
from app.modules.screening_runtime.application.session_service import SessionService
from app.modules.screening_runtime.domain.models import ScreeningSession

router = APIRouter(
    prefix="/screenings/sessions",
    tags=["Screening — Progress"],
    responses={401: {"model": ErrorEnvelope}, 403: {"model": ErrorEnvelope}},
)


def _require(auth: CurrentAuth, code: str) -> None:
    if code not in auth.claims.permissions:
        raise PermissionDeniedError()


def _require_session_owner(auth: CurrentAuth, session: ScreeningSession) -> None:
    if session.respondent_user_id != auth.user.id:
        raise PermissionDeniedError()


@router.get("/{session_id}/progress", summary="Get session progress")
async def get_progress(
    session_id: uuid.UUID,
    auth: CurrentAuth,
    sessions: Annotated[SessionService, Depends(get_session_service)],
    progress_service: Annotated[ProgressService, Depends(get_progress_service)],
):
    _require(auth, PermissionCode.SCREENING_SESSION_READ_SELF.value)
    session = await sessions.get_session(session_id)
    _require_session_owner(auth, session)

    progress = await progress_service.get_progress(session)
    out = ProgressOut(
        status=session.status,
        progress_percentage=progress.progress_percentage,
        visible_question_count=progress.visible_question_count,
        answered_visible_question_count=progress.answered_visible_question_count,
        required_visible_question_count=progress.required_visible_question_count,
        answered_required_question_count=progress.answered_required_question_count,
        missing_required_question_codes=progress.missing_required_question_codes,
        ready_to_submit=progress.ready_to_submit,
    )
    return success(out.model_dump(by_alias=True, mode="json"))


@router.post("/{session_id}/validate", summary="Validate completion without submitting")
async def validate_completion(
    session_id: uuid.UUID,
    auth: CurrentAuth,
    sessions: Annotated[SessionService, Depends(get_session_service)],
    progress_service: Annotated[ProgressService, Depends(get_progress_service)],
):
    _require(auth, PermissionCode.SCREENING_SESSION_READ_SELF.value)
    session = await sessions.get_session(session_id)
    _require_session_owner(auth, session)

    errors, warnings, ready = await progress_service.validate_completion(session)
    out = ValidateCompletionOut(
        errors=[ValidationIssueOut(**e) for e in errors],
        warnings=[ValidationIssueOut(**w) for w in warnings],
        ready_to_submit=ready,
    )
    return success(out.model_dump(by_alias=True, mode="json"))
