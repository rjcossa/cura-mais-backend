"""Shared helpers used by every session/answer/file/progress/submission
service — the repeated "load the definition, re-evaluate visibility,
recompute progress, sync section rows" cycle spec sections 9-13 all
describe. Kept out of `domain/` because it touches repositories (IO);
`domain.navigation`/`domain.rules` stay pure.
"""

from __future__ import annotations

import datetime
from typing import Any

from app.modules.screening_runtime.domain.enums import SESSION_EDITABLE_STATUSES, SessionStatus
from app.modules.screening_runtime.domain.exceptions import ScreeningRuntimeError
from app.modules.screening_runtime.domain.models import ScreeningSession, ScreeningSessionSection
from app.modules.screening_runtime.domain.navigation import compute_visibility, determine_current_section
from app.modules.screening_runtime.domain.repositories import AnswerRepository, SessionSectionRepository
from app.modules.screening_runtime.domain.rules import ProgressSnapshot, compute_progress
from app.modules.screening_runtime.infrastructure.definition_adapter import DefinitionAdapter
from app.shared.screening_definitions.port import PublishedDefinition


async def load_definition(definition_adapter: DefinitionAdapter, version_id) -> PublishedDefinition:
    definition = await definition_adapter.get_published_version(version_id)
    if definition is None:
        raise ScreeningRuntimeError.for_code("SCREENING_ASSIGNMENT_VERSION_NOT_PUBLISHED")
    return definition


async def build_answers_map(answer_repo: AnswerRepository, session_id) -> dict[str, Any]:
    rows = await answer_repo.list_for_session(session_id)
    return {row.question_code: row.answer_value for row in rows}


def require_editable(session: ScreeningSession) -> None:
    if session.status == SessionStatus.SUBMITTED.value:
        raise ScreeningRuntimeError.for_code("SCREENING_SESSION_ALREADY_SUBMITTED")
    if session.status not in SESSION_EDITABLE_STATUSES:
        raise ScreeningRuntimeError.for_code("SCREENING_SESSION_NOT_EDITABLE")


def require_session_version(session: ScreeningSession, expected_version: int) -> None:
    if session.version != expected_version:
        raise ScreeningRuntimeError.for_code("SCREENING_SESSION_VERSION_CONFLICT")


def require_checksum(session: ScreeningSession, definition: PublishedDefinition) -> None:
    if session.definition_checksum != definition.checksum:
        raise ScreeningRuntimeError.for_code("SCREENING_DEFINITION_CHECKSUM_MISMATCH")


async def sync_visibility_and_progress(
    *,
    session: ScreeningSession,
    definition: PublishedDefinition,
    answer_repo: AnswerRepository,
    section_repo: SessionSectionRepository,
    now: datetime.datetime,
) -> ProgressSnapshot:
    """Re-evaluates visibility against the session's current answers (spec
    10.5), syncs `screening_session_sections` and each answer's
    `visible_at_last_evaluation`/`excluded_from_submission` flags, then
    recomputes progress and advances `current_section_code`/`status`
    accordingly. Called after every answer mutation and again at
    submission time (spec 24.3/24.4).
    """
    answers = await answer_repo.list_for_session(session.id)
    answers_map = {row.question_code: row.answer_value for row in answers}

    visibility = compute_visibility(definition, answers_map)

    for row in answers:
        visible = visibility.question_visible.get(row.question_code, True)
        row.visible_at_last_evaluation = visible
        row.excluded_from_submission = not visible
    await answer_repo.flush()

    existing_sections = {s.section_code: s for s in await section_repo.list_for_session(session.id)}
    for section in definition.sections:
        visible = visibility.section_visible.get(section.code, True)
        row = existing_sections.get(section.code)
        if row is None:
            await section_repo.add(
                ScreeningSessionSection(
                    session_id=session.id,
                    section_code=section.code,
                    visible=visible,
                    first_viewed_at=now if visible else None,
                )
            )
        else:
            if visible and row.first_viewed_at is None:
                row.first_viewed_at = now
            row.visible = visible
    await section_repo.flush()

    answered_codes = {row.question_code for row in answers}
    progress = compute_progress(definition, visibility.question_visible, answered_codes)

    current_section = determine_current_section(definition, visibility, answered_codes)
    session.current_section_code = current_section.code if current_section else None
    session.progress_percentage = progress.progress_percentage
    if progress.ready_to_submit and session.status == SessionStatus.IN_PROGRESS.value:
        session.status = SessionStatus.READY_TO_SUBMIT.value
        session.ready_at = now
    elif not progress.ready_to_submit and session.status == SessionStatus.READY_TO_SUBMIT.value:
        session.status = SessionStatus.IN_PROGRESS.value
    session.last_activity_at = now

    return progress
