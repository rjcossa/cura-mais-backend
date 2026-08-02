"""Response submission endpoint (spec section 13)."""

from __future__ import annotations

import datetime
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends

from app.core.envelope import ErrorEnvelope, success
from app.core.exceptions import PermissionDeniedError
from app.modules.identity.domain.enums import PermissionCode
from app.modules.screening_runtime.api.deps import (
    CurrentAuth,
    DbSession,
    flush_and_refresh,
    get_session_service,
    get_submission_service,
)
from app.modules.screening_runtime.application.schemas import SubmitSessionOut, SubmitSessionRequest
from app.modules.screening_runtime.application.session_service import SessionService
from app.modules.screening_runtime.application.submission_service import SubmissionService
from app.modules.screening_runtime.domain.models import ScreeningSession

router = APIRouter(
    prefix="/screenings/sessions",
    tags=["Screening — Submission"],
    responses={401: {"model": ErrorEnvelope}, 403: {"model": ErrorEnvelope}},
)


def _require(auth: CurrentAuth, code: str) -> None:
    if code not in auth.claims.permissions:
        raise PermissionDeniedError()


def _require_session_owner(auth: CurrentAuth, session: ScreeningSession) -> None:
    if session.respondent_user_id != auth.user.id:
        raise PermissionDeniedError()


@router.post("/{session_id}/submit", summary="Submit a screening session")
async def submit_session(
    session_id: uuid.UUID,
    body: SubmitSessionRequest,
    auth: CurrentAuth,
    db: DbSession,
    sessions: Annotated[SessionService, Depends(get_session_service)],
    submissions: Annotated[SubmissionService, Depends(get_submission_service)],
):
    _require(auth, PermissionCode.SCREENING_SESSION_SUBMIT_SELF.value)
    session = await sessions.get_session(session_id)
    _require_session_owner(auth, session)
    assignment = await sessions.get_assignment_for_session(session)

    snapshot = await submissions.submit_session(
        session,
        assignment,
        confirm_accuracy=body.confirm_accuracy,
        confirm_no_emergency_reliance=body.confirm_no_emergency_reliance,
        expected_version=body.session_version,
        now=datetime.datetime.now(datetime.UTC),
    )
    await flush_and_refresh(db, session, assignment)
    out = SubmitSessionOut(
        session_id=session.id, response_snapshot_id=snapshot.id, status=session.status, evaluation_status="PENDING"
    )
    return success(out.model_dump(by_alias=True, mode="json"))
