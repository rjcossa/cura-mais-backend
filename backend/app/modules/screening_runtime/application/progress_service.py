"""Progress and completion-validation reads (spec section 12) — read-only,
never mutates the session (unlike answer/file saves, which recompute
progress as a side effect of the write).
"""

from __future__ import annotations

from app.modules.screening_runtime.application.runtime_support import load_definition
from app.modules.screening_runtime.domain.enums import FILE_QUESTION_TYPES
from app.modules.screening_runtime.domain.models import ScreeningSession
from app.modules.screening_runtime.domain.navigation import compute_visibility
from app.modules.screening_runtime.domain.repositories import (
    AnswerFileRepository,
    AnswerRepository,
    AssignmentRepository,
)
from app.modules.screening_runtime.domain.rules import ProgressSnapshot, compute_progress
from app.modules.screening_runtime.infrastructure.definition_adapter import DefinitionAdapter


class ProgressService:
    def __init__(
        self,
        assignment_repo: AssignmentRepository,
        answer_repo: AnswerRepository,
        answer_file_repo: AnswerFileRepository,
        definitions: DefinitionAdapter,
    ) -> None:
        self._assignments = assignment_repo
        self._answers = answer_repo
        self._answer_files = answer_file_repo
        self._definitions = definitions

    async def _load_definition(self, session: ScreeningSession):
        assignment = await self._assignments.get_by_id(session.assignment_id)
        return await load_definition(self._definitions, assignment.template_version_id)

    async def get_progress(self, session: ScreeningSession) -> ProgressSnapshot:
        definition = await self._load_definition(session)
        answers = await self._answers.list_for_session(session.id)
        answers_map = {a.question_code: a.answer_value for a in answers}
        visibility = compute_visibility(definition, answers_map)
        return compute_progress(definition, visibility.question_visible, set(answers_map.keys()))

    async def validate_completion(self, session: ScreeningSession) -> tuple[list[dict], list[dict], bool]:
        definition = await self._load_definition(session)
        answers = await self._answers.list_for_session(session.id)
        answers_map = {a.question_code: a.answer_value for a in answers}
        visibility = compute_visibility(definition, answers_map)
        answered_codes = set(answers_map.keys())
        progress = compute_progress(definition, visibility.question_visible, answered_codes)

        errors: list[dict] = [
            {"code": "SCREENING_REQUIRED_ANSWER_MISSING", "message": "This question is required.", "questionCode": code}
            for code in progress.missing_required_question_codes
        ]

        for question in definition.questions:
            if (
                question.question_type in FILE_QUESTION_TYPES
                and question.required
                and visibility.question_visible.get(question.code, False)
            ):
                files = await self._answer_files.list_current_for_question(session.id, question.code)
                if not any(f.processing_status == "AVAILABLE" for f in files):
                    errors.append(
                        {
                            "code": "SCREENING_FILE_NOT_AVAILABLE",
                            "message": "A required file has not finished processing.",
                            "questionCode": question.code,
                        }
                    )

        warnings: list[dict] = []
        for answer in answers:
            if visibility.question_visible.get(answer.question_code, False):
                for warning in answer.validation_warnings or []:
                    warnings.append({**warning, "questionCode": answer.question_code})

        return errors, warnings, not errors
