"""File answer upload endpoints (spec section 11)."""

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
    get_file_service,
    get_session_service,
)
from app.modules.screening_runtime.application.file_service import FileService
from app.modules.screening_runtime.application.schemas import (
    ConfirmUploadOut,
    ConfirmUploadRequest,
    CreateUploadRequestOut,
    CreateUploadRequestRequest,
)
from app.modules.screening_runtime.application.session_service import SessionService
from app.modules.screening_runtime.domain.models import ScreeningSession

router = APIRouter(
    prefix="/screenings/sessions",
    tags=["Screening — Files"],
    responses={401: {"model": ErrorEnvelope}, 403: {"model": ErrorEnvelope}},
)


def _require(auth: CurrentAuth, code: str) -> None:
    if code not in auth.claims.permissions:
        raise PermissionDeniedError()


def _require_session_owner(auth: CurrentAuth, session: ScreeningSession) -> None:
    if session.respondent_user_id != auth.user.id:
        raise PermissionDeniedError()


@router.post("/{session_id}/questions/{question_code}/files/upload-request", summary="Create a file upload request")
async def create_upload_request(
    session_id: uuid.UUID,
    question_code: str,
    body: CreateUploadRequestRequest,
    auth: CurrentAuth,
    sessions: Annotated[SessionService, Depends(get_session_service)],
    files: Annotated[FileService, Depends(get_file_service)],
):
    _require(auth, PermissionCode.SCREENING_FILE_UPLOAD_SELF.value)
    session = await sessions.get_session(session_id)
    _require_session_owner(auth, session)

    answer_file, upload = await files.request_upload(
        session,
        question_code=question_code,
        file_name=body.file_name,
        mime_type=body.mime_type,
        file_size=body.file_size,
    )
    out = CreateUploadRequestOut(
        answer_file_id=answer_file.id,
        document_id=upload.document_id,
        upload_url=upload.upload_url,
        expires_at=upload.expires_at,
    )
    return success(out.model_dump(by_alias=True, mode="json"))


@router.post("/{session_id}/files/{answer_file_id}/confirm", summary="Confirm a file upload")
async def confirm_upload(
    session_id: uuid.UUID,
    answer_file_id: uuid.UUID,
    body: ConfirmUploadRequest,
    auth: CurrentAuth,
    db: DbSession,
    sessions: Annotated[SessionService, Depends(get_session_service)],
    files: Annotated[FileService, Depends(get_file_service)],
):
    _require(auth, PermissionCode.SCREENING_FILE_UPLOAD_SELF.value)
    session = await sessions.get_session(session_id)
    _require_session_owner(auth, session)

    answer_file, progress_percentage = await files.confirm_upload(
        session,
        answer_file_id=answer_file_id,
        checksum=body.checksum,
        user_id=auth.user.id,
        now=datetime.datetime.now(datetime.UTC),
    )
    await flush_and_refresh(db, answer_file, session)
    out = ConfirmUploadOut(
        answer_file_id=answer_file.id,
        processing_status=answer_file.processing_status,
        progress_percentage=progress_percentage,
    )
    return success(out.model_dump(by_alias=True, mode="json"))
