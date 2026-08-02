"""Response submission (spec sections 13, 19, 24.4) — builds the
immutable snapshot Agent 3 will later evaluate.

Every `completion_policy` value (spec 4.1) tells *Appointments* which
point in its own booking flow to gate on completion — it doesn't change
when Agent 2 itself considers an assignment complete. Submitting a valid
session always marks the assignment `COMPLETED` here; a caller that only
wants to allow booking once screening is done still enforces that
separately by checking `isRequiredScreeningCompleted` before it acts.
"""

from __future__ import annotations

import datetime

from app.modules.screening_runtime.application.runtime_support import (
    load_definition,
    require_checksum,
    require_session_version,
    sync_visibility_and_progress,
)
from app.modules.screening_runtime.domain.enums import (
    FILE_QUESTION_TYPES,
    AssignmentStatus,
    RespondentType,
    SessionStatus,
)
from app.modules.screening_runtime.domain.events import ScreeningRuntimeEvent
from app.modules.screening_runtime.domain.exceptions import ScreeningRuntimeError
from app.modules.screening_runtime.domain.models import (
    ScreeningAssignment,
    ScreeningResponseSnapshot,
    ScreeningRuntimeStatusHistory,
    ScreeningSession,
)
from app.modules.screening_runtime.domain.navigation import compute_visibility
from app.modules.screening_runtime.domain.repositories import (
    AnswerFileRepository,
    AnswerRepository,
    OutboxRepository,
    ResponseSnapshotRepository,
    SessionSectionRepository,
    StatusHistoryRepository,
)
from app.modules.screening_runtime.infrastructure.definition_adapter import DefinitionAdapter
from app.modules.screening_runtime.infrastructure.patients_adapter import PatientsAdapter
from app.shared.screening_definitions.port import PublishedDefinition


class SubmissionService:
    def __init__(
        self,
        answer_repo: AnswerRepository,
        answer_file_repo: AnswerFileRepository,
        section_repo: SessionSectionRepository,
        snapshot_repo: ResponseSnapshotRepository,
        status_history_repo: StatusHistoryRepository,
        outbox_repo: OutboxRepository,
        definitions: DefinitionAdapter,
        patients: PatientsAdapter,
    ) -> None:
        self._answers = answer_repo
        self._answer_files = answer_file_repo
        self._sections = section_repo
        self._snapshots = snapshot_repo
        self._status_history = status_history_repo
        self._outbox = outbox_repo
        self._definitions = definitions
        self._patients = patients

    def _build_snapshot_payload(
        self,
        *,
        definition: PublishedDefinition,
        assignment: ScreeningAssignment,
        session: ScreeningSession,
        answers,
        visibility,
        now: datetime.datetime,
    ) -> dict:
        appointment_id = (
            str(assignment.source_reference_id)
            if assignment.source_type == "APPOINTMENT" and assignment.source_reference_id
            else None
        )
        return {
            "template": {
                "templateId": str(definition.template_id),
                "versionId": str(definition.version_id),
                "versionNumber": definition.version_number,
                "templateCode": definition.template_code,
            },
            "subject": {
                "patientId": str(assignment.patient_id),
                "dependantId": str(assignment.dependant_id) if assignment.dependant_id else None,
            },
            "context": {
                "providerId": str(assignment.provider_id) if assignment.provider_id else None,
                "serviceId": str(assignment.service_id) if assignment.service_id else None,
                "appointmentId": appointment_id,
            },
            "respondent": {"userId": str(session.respondent_user_id), "type": session.respondent_type},
            "answers": [
                {
                    "questionCode": a.question_code,
                    "questionType": a.question_type,
                    "answer": a.answer_value,
                    "visible": visibility.question_visible.get(a.question_code, True),
                    "answeredAt": a.answered_at.isoformat(),
                }
                for a in answers
                # Excluded-hidden-answers-from-submission (spec 10.5 point
                # 4): no retention policy is defined for this MVP, so
                # hidden answers are dropped from the snapshot outright.
                if visibility.question_visible.get(a.question_code, True)
            ],
            "submittedAt": now.isoformat(),
        }

    async def submit_session(
        self,
        session: ScreeningSession,
        assignment: ScreeningAssignment,
        *,
        confirm_accuracy: bool,
        confirm_no_emergency_reliance: bool,
        expected_version: int,
        now: datetime.datetime,
    ) -> ScreeningResponseSnapshot:
        if session.status == SessionStatus.SUBMITTED.value:
            # Duplicate submit (spec 25.7): idempotent, no second snapshot.
            existing = await self._snapshots.get_for_session(session.id)
            if existing is not None:
                return existing
            raise ScreeningRuntimeError.for_code("SCREENING_SESSION_ALREADY_SUBMITTED")

        if session.status not in {
            SessionStatus.CREATED.value,
            SessionStatus.IN_PROGRESS.value,
            SessionStatus.READY_TO_SUBMIT.value,
        }:
            raise ScreeningRuntimeError.for_code("SCREENING_SESSION_NOT_EDITABLE")

        require_session_version(session, expected_version)

        if not (confirm_accuracy and confirm_no_emergency_reliance):
            raise ScreeningRuntimeError.for_code("SCREENING_CONFIRMATION_REQUIRED")

        definition = await load_definition(self._definitions, assignment.template_version_id)
        require_checksum(session, definition)

        if (
            session.respondent_type == RespondentType.PATIENT.value
            and not await self._patients.can_user_respond_for_patient(session.respondent_user_id, assignment.patient_id)
        ):
            raise ScreeningRuntimeError.for_code("SCREENING_RESPONDENT_NOT_AUTHORISED")

        progress = await sync_visibility_and_progress(
            session=session, definition=definition, answer_repo=self._answers, section_repo=self._sections, now=now
        )

        answers = await self._answers.list_for_session(session.id)
        answers_map = {a.question_code: a.answer_value for a in answers}
        visibility = compute_visibility(definition, answers_map)

        if progress.missing_required_question_codes:
            raise ScreeningRuntimeError.for_code(
                "SCREENING_REQUIRED_ANSWER_MISSING",
                details={"missingQuestionCodes": progress.missing_required_question_codes},
            )

        for question in definition.questions:
            if (
                question.question_type in FILE_QUESTION_TYPES
                and question.required
                and visibility.question_visible.get(question.code, False)
            ):
                files = await self._answer_files.list_current_for_question(session.id, question.code)
                if not any(f.processing_status == "AVAILABLE" for f in files):
                    raise ScreeningRuntimeError.for_code("SCREENING_FILE_NOT_AVAILABLE")

        if not progress.ready_to_submit:
            raise ScreeningRuntimeError.for_code("SCREENING_SUBMISSION_NOT_READY")

        payload = self._build_snapshot_payload(
            definition=definition,
            assignment=assignment,
            session=session,
            answers=answers,
            visibility=visibility,
            now=now,
        )
        snapshot = ScreeningResponseSnapshot(
            session_id=session.id,
            assignment_id=assignment.id,
            template_version_id=definition.version_id,
            patient_id=assignment.patient_id,
            dependant_id=assignment.dependant_id,
            provider_id=assignment.provider_id,
            service_id=assignment.service_id,
            appointment_id=assignment.source_reference_id if assignment.source_type == "APPOINTMENT" else None,
            respondent_user_id=session.respondent_user_id,
            respondent_type=session.respondent_type,
            locale=session.locale,
            definition_checksum=definition.checksum,
            snapshot_payload=payload,
            submitted_at=now,
        )
        await self._snapshots.add(snapshot)

        previous_session_status = session.status
        session.status = SessionStatus.SUBMITTED.value
        session.submitted_at = now
        await self._status_history.add(
            ScreeningRuntimeStatusHistory(
                entity_type="SESSION",
                entity_id=session.id,
                previous_status=previous_session_status,
                new_status=session.status,
            )
        )

        previous_assignment_status = assignment.status
        assignment.status = AssignmentStatus.COMPLETED.value
        assignment.completed_session_id = session.id
        await self._status_history.add(
            ScreeningRuntimeStatusHistory(
                entity_type="ASSIGNMENT",
                entity_id=assignment.id,
                previous_status=previous_assignment_status,
                new_status=assignment.status,
            )
        )

        await self._outbox.enqueue(
            ScreeningRuntimeEvent.RESPONSE_SUBMITTED,
            {
                "sessionId": str(session.id),
                "snapshotId": str(snapshot.id),
                "assignmentId": str(assignment.id),
                "patientId": str(assignment.patient_id),
                "dependantId": str(assignment.dependant_id) if assignment.dependant_id else None,
                "templateVersionId": str(definition.version_id),
                "providerId": str(assignment.provider_id) if assignment.provider_id else None,
                "serviceId": str(assignment.service_id) if assignment.service_id else None,
                "appointmentId": str(assignment.source_reference_id)
                if assignment.source_type == "APPOINTMENT" and assignment.source_reference_id
                else None,
            },
            aggregate_id=session.id,
            aggregate_type="ScreeningSession",
        )
        await self._outbox.enqueue(
            ScreeningRuntimeEvent.ASSIGNMENT_COMPLETED,
            {
                "assignmentId": str(assignment.id),
                "patientId": str(assignment.patient_id),
                "notificationCommand": "SCREENING_COMPLETED",
                "channel": "EMAIL",
                "recipientUserId": str(assignment.patient_id),
            },
            aggregate_id=assignment.id,
        )
        return snapshot
