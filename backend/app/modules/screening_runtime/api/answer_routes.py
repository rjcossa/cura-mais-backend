"""Answer capture endpoints (spec section 10)."""

from __future__ import annotations

import datetime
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
    get_answer_service,
    get_session_service,
)
from app.modules.screening_runtime.application.answer_service import AnswerSaveResult, AnswerService
from app.modules.screening_runtime.application.schemas import (
    AnswerWarningOut,
    NextQuestionOut,
    SaveAnswerBatchRequest,
    SaveAnswerOut,
    SaveAnswerRequest,
)
from app.modules.screening_runtime.application.session_service import SessionService
from app.modules.screening_runtime.domain.models import ScreeningSession

router = APIRouter(
    prefix="/screenings/sessions",
    tags=["Screening — Answers"],
    responses={401: {"model": ErrorEnvelope}, 403: {"model": ErrorEnvelope}},
)


def _require(auth: CurrentAuth, code: str) -> None:
    if code not in auth.claims.permissions:
        raise PermissionDeniedError()


def _require_session_owner(auth: CurrentAuth, session: ScreeningSession) -> None:
    if session.respondent_user_id != auth.user.id:
        raise PermissionDeniedError()


def _out(result: AnswerSaveResult, session: ScreeningSession) -> dict:
    out = SaveAnswerOut(
        saved=True,
        warnings=[AnswerWarningOut(**w) for w in result.warnings],
        progress_percentage=result.progress.progress_percentage,
        next_question=NextQuestionOut(question_code=result.next_question_code, section_code=result.next_section_code)
        if result.next_question_code
        else None,
        session_version=session.version,
    )
    return success(out.model_dump(by_alias=True, mode="json"))


@router.put("/{session_id}/answers/{question_code}", summary="Save a single answer")
async def save_answer(
    session_id: uuid.UUID,
    question_code: str,
    body: SaveAnswerRequest,
    auth: CurrentAuth,
    db: DbSession,
    sessions: Annotated[SessionService, Depends(get_session_service)],
    answers: Annotated[AnswerService, Depends(get_answer_service)],
):
    _require(auth, PermissionCode.SCREENING_ANSWER_WRITE_SELF.value)
    session = await sessions.get_session(session_id)
    _require_session_owner(auth, session)

    result = await answers.save_answer(
        session,
        question_code=question_code,
        raw_value=body.answer,
        expected_version=body.session_version,
        user_id=auth.user.id,
        now=datetime.datetime.now(datetime.UTC),
    )
    await flush_and_refresh(db, session)
    return _out(result, session)


@router.put("/{session_id}/answers", summary="Save a batch of answers")
async def save_answer_batch(
    session_id: uuid.UUID,
    body: SaveAnswerBatchRequest,
    auth: CurrentAuth,
    db: DbSession,
    sessions: Annotated[SessionService, Depends(get_session_service)],
    answers: Annotated[AnswerService, Depends(get_answer_service)],
):
    _require(auth, PermissionCode.SCREENING_ANSWER_WRITE_SELF.value)
    session = await sessions.get_session(session_id)
    _require_session_owner(auth, session)

    items = [(item.question_code, item.answer) for item in body.answers]
    result = await answers.save_answer_batch(
        session,
        items=items,
        expected_version=body.session_version,
        user_id=auth.user.id,
        now=datetime.datetime.now(datetime.UTC),
    )
    await flush_and_refresh(db, session)
    return _out(result, session)


@router.delete("/{session_id}/answers/{question_code}", summary="Delete a draft answer")
async def delete_answer(
    session_id: uuid.UUID,
    question_code: str,
    auth: CurrentAuth,
    db: DbSession,
    sessions: Annotated[SessionService, Depends(get_session_service)],
    answers: Annotated[AnswerService, Depends(get_answer_service)],
    session_version: int = Query(alias="sessionVersion"),
):
    _require(auth, PermissionCode.SCREENING_ANSWER_WRITE_SELF.value)
    session = await sessions.get_session(session_id)
    _require_session_owner(auth, session)

    result = await answers.delete_draft_answer(
        session, question_code=question_code, expected_version=session_version, now=datetime.datetime.now(datetime.UTC)
    )
    await flush_and_refresh(db, session)
    return _out(result, session)
