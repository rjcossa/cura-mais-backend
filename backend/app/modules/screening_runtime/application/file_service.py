"""File answer capture (spec section 11). Delegates the actual storage/
malware-scanning lifecycle to the shared Documents mock port
(`app.shared.documents.port`) — same module Onboarding already stands in
on. Once a file reaches `AVAILABLE`, this service upserts a
`screening_answers` row referencing it (`{"answerFileId": ...}`) so
progress/completion/submission all read "is this question answered"
through the single `screening_answers` mechanism, rather than maintaining
two divergent notions of "answered."
"""

from __future__ import annotations

import datetime
import uuid

from app.core.exceptions import NotFoundError
from app.modules.screening_runtime.application.runtime_support import (
    build_answers_map,
    load_definition,
    require_checksum,
    require_editable,
    sync_visibility_and_progress,
)
from app.modules.screening_runtime.domain.enums import FILE_QUESTION_TYPES
from app.modules.screening_runtime.domain.events import ScreeningRuntimeEvent
from app.modules.screening_runtime.domain.exceptions import ScreeningRuntimeError
from app.modules.screening_runtime.domain.models import ScreeningAnswer, ScreeningAnswerFile, ScreeningSession
from app.modules.screening_runtime.domain.navigation import compute_visibility
from app.modules.screening_runtime.domain.repositories import (
    AnswerFileRepository,
    AnswerRepository,
    AssignmentRepository,
    OutboxRepository,
    SessionSectionRepository,
)
from app.modules.screening_runtime.infrastructure.definition_adapter import DefinitionAdapter
from app.shared.documents.port import DocumentPort, DocumentStatus, UploadRequestResult


class FileService:
    def __init__(
        self,
        assignment_repo: AssignmentRepository,
        answer_file_repo: AnswerFileRepository,
        answer_repo: AnswerRepository,
        section_repo: SessionSectionRepository,
        outbox_repo: OutboxRepository,
        definitions: DefinitionAdapter,
        documents: DocumentPort,
    ) -> None:
        self._assignments = assignment_repo
        self._answer_files = answer_file_repo
        self._answers = answer_repo
        self._sections = section_repo
        self._outbox = outbox_repo
        self._definitions = definitions
        self._documents = documents

    async def request_upload(
        self,
        session: ScreeningSession,
        *,
        question_code: str,
        file_name: str,
        mime_type: str,
        file_size: int,
    ) -> tuple[ScreeningAnswerFile, UploadRequestResult]:
        require_editable(session)
        assignment = await self._assignments.get_by_id(session.assignment_id)
        definition = await load_definition(self._definitions, assignment.template_version_id)
        require_checksum(session, definition)

        question = definition.question_by_code(question_code)
        if question is None:
            raise ScreeningRuntimeError.for_code("SCREENING_QUESTION_NOT_FOUND")
        if question.question_type not in FILE_QUESTION_TYPES:
            raise ScreeningRuntimeError.for_code(
                "SCREENING_ANSWER_INVALID", "This question does not accept file uploads."
            )

        answers_map = await build_answers_map(self._answers, session.id)
        visibility = compute_visibility(definition, answers_map)
        if not visibility.question_visible.get(question_code, False):
            raise ScreeningRuntimeError.for_code("SCREENING_QUESTION_NOT_VISIBLE")

        config = question.answer_configuration
        allowed_mimes = config.get("allowedMimeTypes")
        if allowed_mimes and mime_type not in allowed_mimes:
            raise ScreeningRuntimeError.for_code(
                "SCREENING_ANSWER_INVALID", f"'{mime_type}' is not an accepted file type."
            )
        max_size = config.get("maxFileSizeBytes")
        if max_size and file_size > max_size:
            raise ScreeningRuntimeError.for_code(
                "SCREENING_ANSWER_INVALID", "The file exceeds the maximum allowed size."
            )

        upload = await self._documents.create_upload_request(
            document_type="SCREENING_ANSWER", file_name=file_name, mime_type=mime_type, file_size=file_size
        )

        for existing in await self._answer_files.list_current_for_question(session.id, question_code):
            existing.current = False

        answer_file = ScreeningAnswerFile(
            session_id=session.id,
            question_code=question_code,
            document_id=upload.document_id,
            file_name=file_name,
            mime_type=mime_type,
            file_size=file_size,
            processing_status=DocumentStatus.PENDING_UPLOAD,
        )
        await self._answer_files.add(answer_file)
        return answer_file, upload

    async def confirm_upload(
        self,
        session: ScreeningSession,
        *,
        answer_file_id: uuid.UUID,
        checksum: str,
        user_id: uuid.UUID,
        now: datetime.datetime,
    ) -> tuple[ScreeningAnswerFile, int]:
        require_editable(session)
        answer_file = await self._answer_files.get_by_id(answer_file_id)
        if answer_file is None or answer_file.session_id != session.id:
            raise NotFoundError("The file answer was not found.")
        if not answer_file.current:
            raise ScreeningRuntimeError.for_code(
                "SCREENING_FILE_NOT_AVAILABLE", "This file upload has been superseded."
            )

        assignment = await self._assignments.get_by_id(session.assignment_id)
        definition = await load_definition(self._definitions, assignment.template_version_id)
        require_checksum(session, definition)

        status = await self._documents.confirm_upload(answer_file.document_id, checksum=checksum)
        answer_file.processing_status = status

        if status == DocumentStatus.AVAILABLE:
            question = definition.question_by_code(answer_file.question_code)
            await self._answers.upsert(
                ScreeningAnswer(
                    session_id=session.id,
                    question_code=answer_file.question_code,
                    question_type=question.question_type if question else "FILE_UPLOAD",
                    answer_value={"answerFileId": str(answer_file.id)},
                    answered_by_user_id=user_id,
                )
            )
            progress = await sync_visibility_and_progress(
                session=session, definition=definition, answer_repo=self._answers, section_repo=self._sections, now=now
            )
            await self._outbox.enqueue(
                ScreeningRuntimeEvent.FILE_UPLOADED,
                {
                    "sessionId": str(session.id),
                    "questionCode": answer_file.question_code,
                    "answerFileId": str(answer_file.id),
                },
                aggregate_id=session.id,
                aggregate_type="ScreeningSession",
            )
            return answer_file, progress.progress_percentage

        if status == DocumentStatus.REJECTED:
            await self._outbox.enqueue(
                ScreeningRuntimeEvent.FILE_REJECTED,
                {
                    "sessionId": str(session.id),
                    "questionCode": answer_file.question_code,
                    "answerFileId": str(answer_file.id),
                },
                aggregate_id=session.id,
                aggregate_type="ScreeningSession",
            )

        return answer_file, session.progress_percentage
