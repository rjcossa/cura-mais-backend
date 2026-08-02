"""Screening session lifecycle (spec sections 4.2, 9, 24.2). Session
start is patient/guardian/authorised-caregiver self-service only in this
module's current scope — `PROVIDER_ASSISTED`/`BACK_OFFICE_ASSISTED`
respondent types exist in the domain model (spec 4.5, needed by Agent 3's
snapshot contract) but spec section 22 defines no dedicated permission for
*starting* an assisted session, only for creating/cancelling assignments
and reading the clinical snapshot — so wiring an actual assisted-session
entry point is left for when that permission gap is resolved, same
"documented, deliberately deferred" posture this codebase already takes
for gaps like Appointments' dependant/guardian booking.
"""

from __future__ import annotations

import datetime
import uuid

from app.core.config import Settings
from app.modules.screening_runtime.application.runtime_support import (
    build_answers_map,
    load_definition,
    require_editable,
    sync_visibility_and_progress,
)
from app.modules.screening_runtime.domain.enums import AssignmentStatus, RespondentType, SessionStatus
from app.modules.screening_runtime.domain.events import ScreeningRuntimeEvent
from app.modules.screening_runtime.domain.exceptions import ScreeningRuntimeError
from app.modules.screening_runtime.domain.models import (
    ScreeningAssignment,
    ScreeningRuntimeStatusHistory,
    ScreeningSession,
)
from app.modules.screening_runtime.domain.navigation import (
    compute_visibility,
    determine_current_section,
    determine_next_question,
)
from app.modules.screening_runtime.domain.repositories import (
    AnswerRepository,
    AssignmentRepository,
    OutboxRepository,
    SessionRepository,
    SessionSectionRepository,
    StatusHistoryRepository,
)
from app.modules.screening_runtime.domain.rules import compute_progress
from app.modules.screening_runtime.infrastructure.definition_adapter import DefinitionAdapter
from app.modules.screening_runtime.infrastructure.patients_adapter import PatientsAdapter

_SELF_SERVICE_RESPONDENT_TYPES = frozenset(
    {RespondentType.PATIENT.value, RespondentType.GUARDIAN.value, RespondentType.AUTHORISED_CAREGIVER.value}
)


class SessionService:
    def __init__(
        self,
        session_repo: SessionRepository,
        assignment_repo: AssignmentRepository,
        section_repo: SessionSectionRepository,
        answer_repo: AnswerRepository,
        status_history_repo: StatusHistoryRepository,
        outbox_repo: OutboxRepository,
        definitions: DefinitionAdapter,
        patients: PatientsAdapter,
        settings: Settings,
    ) -> None:
        self._sessions = session_repo
        self._assignments = assignment_repo
        self._sections = section_repo
        self._answers = answer_repo
        self._status_history = status_history_repo
        self._outbox = outbox_repo
        self._definitions = definitions
        self._patients = patients
        self._settings = settings

    async def _authorise_respondent(
        self, assignment: ScreeningAssignment, *, user_id: uuid.UUID, respondent_type: str
    ) -> None:
        if respondent_type not in _SELF_SERVICE_RESPONDENT_TYPES:
            raise ScreeningRuntimeError.for_code("SCREENING_RESPONDENT_NOT_AUTHORISED")

        if respondent_type == RespondentType.PATIENT.value:
            if assignment.dependant_id is not None or not await self._patients.can_user_respond_for_patient(
                user_id, assignment.patient_id
            ):
                raise ScreeningRuntimeError.for_code("SCREENING_RESPONDENT_NOT_AUTHORISED")
            return

        # GUARDIAN / AUTHORISED_CAREGIVER only makes sense against a
        # dependant assignment.
        if assignment.dependant_id is None or not await self._patients.can_user_respond_for_dependant(
            user_id, assignment.dependant_id
        ):
            raise ScreeningRuntimeError.for_code("SCREENING_RESPONDENT_NOT_AUTHORISED")

    async def start_session(
        self,
        assignment: ScreeningAssignment,
        *,
        user_id: uuid.UUID,
        respondent_type: str,
        locale: str,
        accept_emergency_disclaimer: bool,
        now: datetime.datetime,
    ) -> ScreeningSession:
        if assignment.status in {
            AssignmentStatus.CANCELLED.value,
            AssignmentStatus.COMPLETED.value,
            AssignmentStatus.REPLACED.value,
        }:
            raise ScreeningRuntimeError.for_code("SCREENING_ASSIGNMENT_NOT_ACTIVE")
        if assignment.due_at is not None and now > assignment.due_at:
            assignment.status = AssignmentStatus.EXPIRED.value
            raise ScreeningRuntimeError.for_code("SCREENING_ASSIGNMENT_EXPIRED")

        await self._authorise_respondent(assignment, user_id=user_id, respondent_type=respondent_type)
        if not accept_emergency_disclaimer:
            raise ScreeningRuntimeError.for_code(
                "SCREENING_CONFIRMATION_REQUIRED", "The emergency disclaimer must be accepted to start."
            )

        existing = await self._sessions.get_active_for_assignment(assignment.id)
        if existing is not None:
            return existing

        if assignment.attempts_started >= assignment.maximum_attempts:
            raise ScreeningRuntimeError.for_code("SCREENING_ASSIGNMENT_ATTEMPT_LIMIT_REACHED")

        definition = await load_definition(self._definitions, assignment.template_version_id)

        inactivity_expiry = now + datetime.timedelta(hours=self._settings.screening_session_inactivity_expiry_hours)
        expires_at = min(assignment.due_at, inactivity_expiry) if assignment.due_at else inactivity_expiry

        session = ScreeningSession(
            assignment_id=assignment.id,
            attempt_number=assignment.attempts_started + 1,
            respondent_user_id=user_id,
            respondent_type=respondent_type,
            locale=locale,
            status=SessionStatus.IN_PROGRESS.value,
            definition_checksum=definition.checksum,
            started_at=now,
            last_activity_at=now,
            expires_at=expires_at,
        )
        await self._sessions.add(session)

        previous_assignment_status = assignment.status
        assignment.attempts_started += 1
        if assignment.status == AssignmentStatus.PENDING.value:
            assignment.status = AssignmentStatus.IN_PROGRESS.value
            await self._status_history.add(
                ScreeningRuntimeStatusHistory(
                    entity_type="ASSIGNMENT",
                    entity_id=assignment.id,
                    previous_status=previous_assignment_status,
                    new_status=assignment.status,
                )
            )
            await self._outbox.enqueue(
                ScreeningRuntimeEvent.ASSIGNMENT_STARTED,
                {"assignmentId": str(assignment.id)},
                aggregate_id=assignment.id,
            )

        await sync_visibility_and_progress(
            session=session, definition=definition, answer_repo=self._answers, section_repo=self._sections, now=now
        )

        await self._outbox.enqueue(
            ScreeningRuntimeEvent.SESSION_STARTED,
            {"sessionId": str(session.id), "assignmentId": str(assignment.id)},
            aggregate_id=session.id,
            aggregate_type="ScreeningSession",
        )
        return session

    async def get_session(self, session_id: uuid.UUID) -> ScreeningSession:
        session = await self._sessions.get_by_id(session_id)
        if session is None:
            raise ScreeningRuntimeError.for_code("SCREENING_SESSION_NOT_FOUND")
        return session

    async def get_assignment_for_session(self, session: ScreeningSession) -> ScreeningAssignment:
        assignment = await self._assignments.get_by_id(session.assignment_id)
        if assignment is None:
            raise ScreeningRuntimeError.for_code("SCREENING_ASSIGNMENT_NOT_FOUND")
        return assignment

    async def get_navigation_state(self, session: ScreeningSession, assignment: ScreeningAssignment) -> dict:
        """Read-only next-question/current-section view for resume (spec
        9.2) — does not mutate the session.
        """
        definition = await load_definition(self._definitions, assignment.template_version_id)
        answers_map = await build_answers_map(self._answers, session.id)
        visibility = compute_visibility(definition, answers_map)
        answered_codes = set(answers_map.keys())
        current_section = determine_current_section(definition, visibility, answered_codes)
        next_question = determine_next_question(definition, visibility, answered_codes)
        return {
            "definition": definition,
            "current_section": current_section,
            "next_question": next_question,
        }

    async def get_runtime_form(self, session: ScreeningSession, assignment: ScreeningAssignment) -> dict:
        """The visible current runtime structure (spec 9.3) — must not
        expose rule actions, emergency thresholds, internal score values,
        or provider-only notes. None of those exist on `PublishedQuestion`/
        `PublishedOption` in the first place (visibility/evaluation rules
        are separate objects never rendered here), so the omission is
        structural, not a filtering step this code has to remember to do.
        """
        definition = await load_definition(self._definitions, assignment.template_version_id)
        answers_map = await build_answers_map(self._answers, session.id)
        visibility = compute_visibility(definition, answers_map)
        locale = session.locale

        sections_out = []
        for section in sorted(definition.sections, key=lambda s: s.display_order):
            if not visibility.section_visible.get(section.code, True):
                continue
            questions_out = []
            for question in sorted(
                (q for q in definition.questions if q.section_code == section.code), key=lambda q: q.display_order
            ):
                if not visibility.question_visible.get(question.code, False):
                    continue
                questions_out.append(
                    {
                        "code": question.code,
                        "question_type": question.question_type,
                        "prompt": definition.resolve_text(question.prompt, locale) or question.code,
                        "help_text": definition.resolve_text(question.help_text, locale),
                        "required": question.required,
                        "display_order": question.display_order,
                        "options": [
                            {
                                "value_code": option.value_code,
                                "label": definition.resolve_text(option.label, locale) or option.value_code,
                                "display_order": option.display_order,
                            }
                            for option in sorted(question.options, key=lambda o: o.display_order)
                            if option.active
                        ],
                        "answer_configuration": question.answer_configuration,
                        "current_answer": answers_map.get(question.code),
                    }
                )
            sections_out.append(
                {
                    "code": section.code,
                    "title": definition.resolve_text(section.title, locale) or section.code,
                    "display_order": section.display_order,
                    "optional": section.optional,
                    "questions": questions_out,
                }
            )

        progress = compute_progress(definition, visibility.question_visible, set(answers_map.keys()))
        return {
            "session_id": session.id,
            "locale": locale,
            "sections": sections_out,
            "progress_percentage": progress.progress_percentage,
        }

    async def abandon_session(self, session: ScreeningSession, *, now: datetime.datetime) -> ScreeningSession:
        require_editable(session)
        session.status = SessionStatus.ABANDONED.value
        session.abandoned_at = now
        await self._outbox.enqueue(
            ScreeningRuntimeEvent.SESSION_ABANDONED,
            {"sessionId": str(session.id), "assignmentId": str(session.assignment_id)},
            aggregate_id=session.id,
            aggregate_type="ScreeningSession",
        )
        return session

    async def expire_sessions(self, *, now: datetime.datetime) -> int:
        rows = await self._sessions.list_expiring(now=now)
        for session in rows:
            session.status = SessionStatus.EXPIRED.value
            await self._outbox.enqueue(
                "ScreeningSessionExpired",
                {"sessionId": str(session.id), "assignmentId": str(session.assignment_id)},
                aggregate_id=session.id,
                aggregate_type="ScreeningSession",
            )
        await self._sessions.flush()
        return len(rows)
