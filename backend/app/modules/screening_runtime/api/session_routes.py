"""Screening session start/resume/runtime-form/abandon (spec section 9)."""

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
    get_assignment_service,
    get_session_service,
)
from app.modules.screening_runtime.application.assignment_service import AssignmentService
from app.modules.screening_runtime.application.schemas import (
    NextQuestionOut,
    RuntimeFormOut,
    SectionRefOut,
    SessionOut,
    StartSessionOut,
    StartSessionRequest,
)
from app.modules.screening_runtime.application.session_service import SessionService
from app.modules.screening_runtime.domain.models import ScreeningSession

router = APIRouter(
    prefix="/screenings",
    tags=["Screening — Sessions"],
    responses={401: {"model": ErrorEnvelope}, 403: {"model": ErrorEnvelope}},
)


def _require(auth: CurrentAuth, code: str) -> None:
    if code not in auth.claims.permissions:
        raise PermissionDeniedError()


def _require_session_owner(auth: CurrentAuth, session: ScreeningSession) -> None:
    if session.respondent_user_id != auth.user.id:
        raise PermissionDeniedError()


@router.post("/assignments/{assignment_id}/sessions", summary="Start (or resume) a screening session")
async def start_session(
    assignment_id: uuid.UUID,
    body: StartSessionRequest,
    auth: CurrentAuth,
    db: DbSession,
    assignments: Annotated[AssignmentService, Depends(get_assignment_service)],
    sessions: Annotated[SessionService, Depends(get_session_service)],
):
    _require(auth, PermissionCode.SCREENING_SESSION_START_SELF.value)
    assignment = await assignments.get_assignment(assignment_id)
    session = await sessions.start_session(
        assignment,
        user_id=auth.user.id,
        respondent_type=body.respondent_type,
        locale=body.locale,
        accept_emergency_disclaimer=body.accept_emergency_disclaimer,
        now=datetime.datetime.now(datetime.UTC),
    )
    await flush_and_refresh(db, session, assignment)

    nav = await sessions.get_navigation_state(session, assignment)
    current_section = nav["current_section"]
    definition = nav["definition"]
    out = StartSessionOut(
        session_id=session.id,
        status=session.status,
        current_section=SectionRefOut(
            section_code=current_section.code,
            title=definition.resolve_text(current_section.title, session.locale) or current_section.code,
        )
        if current_section
        else None,
        progress_percentage=session.progress_percentage,
        expires_at=session.expires_at,
        version=session.version,
    )
    return success(out.model_dump(by_alias=True, mode="json"))


@router.get("/sessions/{session_id}", summary="Resume a screening session")
async def get_session(
    session_id: uuid.UUID,
    auth: CurrentAuth,
    sessions: Annotated[SessionService, Depends(get_session_service)],
):
    _require(auth, PermissionCode.SCREENING_SESSION_READ_SELF.value)
    session = await sessions.get_session(session_id)
    _require_session_owner(auth, session)
    assignment = await sessions.get_assignment_for_session(session)

    nav = await sessions.get_navigation_state(session, assignment)
    current_section = nav["current_section"]
    next_question = nav["next_question"]
    definition = nav["definition"]

    out = SessionOut(
        session_id=session.id,
        assignment_id=assignment.id,
        status=session.status,
        current_section=SectionRefOut(
            section_code=current_section.code,
            title=definition.resolve_text(current_section.title, session.locale) or current_section.code,
        )
        if current_section
        else None,
        next_question=NextQuestionOut(question_code=next_question.code, section_code=next_question.section_code)
        if next_question
        else None,
        progress_percentage=session.progress_percentage,
        locale=session.locale,
        expires_at=session.expires_at,
        version=session.version,
    )
    return success(out.model_dump(by_alias=True, mode="json"))


@router.get("/sessions/{session_id}/form", summary="Get the visible runtime questionnaire")
async def get_runtime_form(
    session_id: uuid.UUID,
    auth: CurrentAuth,
    sessions: Annotated[SessionService, Depends(get_session_service)],
):
    _require(auth, PermissionCode.SCREENING_SESSION_READ_SELF.value)
    session = await sessions.get_session(session_id)
    _require_session_owner(auth, session)
    assignment = await sessions.get_assignment_for_session(session)

    form = await sessions.get_runtime_form(session, assignment)
    out = RuntimeFormOut.model_validate(form)
    return success(out.model_dump(by_alias=True, mode="json"))


@router.post("/sessions/{session_id}/abandon", summary="Abandon a screening session")
async def abandon_session(
    session_id: uuid.UUID,
    auth: CurrentAuth,
    db: DbSession,
    sessions: Annotated[SessionService, Depends(get_session_service)],
):
    _require(auth, PermissionCode.SCREENING_SESSION_START_SELF.value)
    session = await sessions.get_session(session_id)
    _require_session_owner(auth, session)
    session = await sessions.abandon_session(session, now=datetime.datetime.now(datetime.UTC))
    await flush_and_refresh(db, session)
    return success({"sessionId": str(session.id), "status": session.status})
