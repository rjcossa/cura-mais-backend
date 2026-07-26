"""Answer capture (spec sections 10, 24.3). `FILE_UPLOAD`/`IMAGE_UPLOAD`
questions never flow through here — `file_service.py` owns writing their
`screening_answers` row itself once Documents confirms the file
`AVAILABLE`, so this service's `validate_answer` call would otherwise
never have a matching branch to accept a file reference through the
generic answer-save path.
"""

from __future__ import annotations

import datetime
import uuid

from app.core.exceptions import NotFoundError
from app.modules.screening_runtime.application.answer_validator import validate_answer
from app.modules.screening_runtime.application.runtime_support import (
    build_answers_map,
    load_definition,
    require_checksum,
    require_editable,
    require_session_version,
    sync_visibility_and_progress,
)
from app.modules.screening_runtime.domain.enums import FILE_QUESTION_TYPES
from app.modules.screening_runtime.domain.events import ScreeningRuntimeEvent
from app.modules.screening_runtime.domain.exceptions import ScreeningRuntimeError
from app.modules.screening_runtime.domain.models import ScreeningAnswer, ScreeningSession
from app.modules.screening_runtime.domain.navigation import compute_visibility, determine_next_question
from app.modules.screening_runtime.domain.repositories import (
    AnswerRepository,
    AssignmentRepository,
    OutboxRepository,
    SessionSectionRepository,
)
from app.modules.screening_runtime.infrastructure.definition_adapter import DefinitionAdapter
from app.shared.screening_definitions.port import PublishedDefinition


class AnswerSaveResult:
    __slots__ = ("warnings", "progress", "next_question_code", "next_section_code")

    def __init__(self, warnings, progress, next_question_code, next_section_code) -> None:
        self.warnings = warnings
        self.progress = progress
        self.next_question_code = next_question_code
        self.next_section_code = next_section_code


class AnswerService:
    def __init__(
        self,
        assignment_repo: AssignmentRepository,
        answer_repo: AnswerRepository,
        section_repo: SessionSectionRepository,
        outbox_repo: OutboxRepository,
        definitions: DefinitionAdapter,
    ) -> None:
        self._assignments = assignment_repo
        self._answers = answer_repo
        self._sections = section_repo
        self._outbox = outbox_repo
        self._definitions = definitions

    async def _load_definition_for_session(self, session: ScreeningSession) -> PublishedDefinition:
        assignment = await self._assignments.get_by_id(session.assignment_id)
        definition = await load_definition(self._definitions, assignment.template_version_id)
        require_checksum(session, definition)
        return definition

    async def _finish(self, session: ScreeningSession, definition, now: datetime.datetime) -> AnswerSaveResult:
        progress = await sync_visibility_and_progress(
            session=session, definition=definition, answer_repo=self._answers, section_repo=self._sections, now=now
        )
        answers_map = await build_answers_map(self._answers, session.id)
        visibility = compute_visibility(definition, answers_map)
        next_question = determine_next_question(definition, visibility, set(answers_map.keys()))
        await self._outbox.enqueue(
            ScreeningRuntimeEvent.PROGRESS_CHANGED,
            {"sessionId": str(session.id), "progressPercentage": progress.progress_percentage},
            aggregate_id=session.id,
            aggregate_type="ScreeningSession",
        )
        return AnswerSaveResult(
            warnings=[],
            progress=progress,
            next_question_code=next_question.code if next_question else None,
            next_section_code=next_question.section_code if next_question else None,
        )

    def _validate_answerable_question(self, definition: PublishedDefinition, question_code: str, visibility) -> None:
        question = definition.question_by_code(question_code)
        if question is None:
            raise ScreeningRuntimeError.for_code("SCREENING_QUESTION_NOT_FOUND")
        if question.question_type in FILE_QUESTION_TYPES:
            raise ScreeningRuntimeError.for_code(
                "SCREENING_ANSWER_INVALID", "File answers must be submitted through the upload endpoints."
            )
        if not visibility.question_visible.get(question_code, False):
            raise ScreeningRuntimeError.for_code("SCREENING_QUESTION_NOT_VISIBLE")

    async def save_answer(
        self,
        session: ScreeningSession,
        *,
        question_code: str,
        raw_value,
        expected_version: int,
        user_id: uuid.UUID,
        now: datetime.datetime,
    ) -> AnswerSaveResult:
        require_editable(session)
        require_session_version(session, expected_version)
        definition = await self._load_definition_for_session(session)

        answers_map = await build_answers_map(self._answers, session.id)
        visibility = compute_visibility(definition, answers_map)
        self._validate_answerable_question(definition, question_code, visibility)

        question = definition.question_by_code(question_code)
        result = validate_answer(question, raw_value)

        await self._answers.upsert(
            ScreeningAnswer(
                session_id=session.id,
                question_code=question_code,
                question_type=question.question_type,
                answer_value=result.value,
                answered_by_user_id=user_id,
                validation_warnings=result.warnings,
            )
        )
        await self._outbox.enqueue(
            ScreeningRuntimeEvent.ANSWER_SAVED,
            {"sessionId": str(session.id), "questionCode": question_code},
            aggregate_id=session.id,
            aggregate_type="ScreeningSession",
        )

        outcome = await self._finish(session, definition, now)
        outcome.warnings = result.warnings
        return outcome

    async def save_answer_batch(
        self,
        session: ScreeningSession,
        *,
        items: list[tuple[str, object]],
        expected_version: int,
        user_id: uuid.UUID,
        now: datetime.datetime,
    ) -> AnswerSaveResult:
        require_editable(session)
        require_session_version(session, expected_version)
        definition = await self._load_definition_for_session(session)

        answers_map = await build_answers_map(self._answers, session.id)
        visibility = compute_visibility(definition, answers_map)

        # Validate every item up front — "if one answer is invalid, no
        # answer in the batch is changed" (spec 25.3) — before persisting
        # any of them.
        prepared: list[tuple[str, str, object, list[dict]]] = []
        for question_code, raw_value in items:
            self._validate_answerable_question(definition, question_code, visibility)
            question = definition.question_by_code(question_code)
            result = validate_answer(question, raw_value)
            prepared.append((question_code, question.question_type, result.value, result.warnings))

        all_warnings: list[dict] = []
        for question_code, question_type, value, warnings in prepared:
            await self._answers.upsert(
                ScreeningAnswer(
                    session_id=session.id,
                    question_code=question_code,
                    question_type=question_type,
                    answer_value=value,
                    answered_by_user_id=user_id,
                    validation_warnings=warnings,
                )
            )
            all_warnings.extend(warnings)

        await self._outbox.enqueue(
            ScreeningRuntimeEvent.ANSWER_SAVED,
            {"sessionId": str(session.id), "questionCodes": [q for q, _, _, _ in prepared]},
            aggregate_id=session.id,
            aggregate_type="ScreeningSession",
        )

        outcome = await self._finish(session, definition, now)
        outcome.warnings = all_warnings
        return outcome

    async def delete_draft_answer(
        self, session: ScreeningSession, *, question_code: str, expected_version: int, now: datetime.datetime
    ) -> AnswerSaveResult:
        require_editable(session)
        require_session_version(session, expected_version)
        definition = await self._load_definition_for_session(session)

        answer = await self._answers.get(session.id, question_code)
        if answer is None:
            raise NotFoundError("No draft answer exists for this question.")
        await self._answers.delete(answer)

        return await self._finish(session, definition, now)
