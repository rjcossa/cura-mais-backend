"""Encounter lifecycle: start, pause, resume, complete, forced termination
(spec section 14). Operational completion is deliberately separate from
clinical-note signing (spec section 1's core invariant) — `complete()`
only ever sets `documentation_status` to `SIGNATURE_REQUIRED` when a note
isn't already signed; it never touches note content, diagnoses, or
prescriptions/referrals beyond recording the caller's declared outcome
flags (spec 14.4: "MUST NOT fabricate diagnoses, prescriptions, referrals,
or note content from the outcome flags" — the real prescription/referral
commands are separate calls, built in a later iteration of this module).

Optimistic locking is enforced explicitly against the caller-supplied
`expected_version` *before* mutating (spec 28.1's own
`WHERE version = :expected_version` pattern) rather than relying solely on
SQLAlchemy's `version_id_col` exception at flush time, so a stale request
always fails with a clean, predictable `CONSULTATION_VERSION_CONFLICT`.
"""

from __future__ import annotations

import datetime
import uuid

from app.modules.consultations.domain.enums import (
    CARE_SUBJECT_PARTICIPANT_TYPES,
    FORCE_TERMINABLE_STATUSES,
    VIRTUAL_DELIVERY_MODES,
    ConsentState,
    ConsultationStatus,
    DocumentationStatus,
    is_transition_allowed,
)
from app.modules.consultations.domain.events import ConsultationEvent
from app.modules.consultations.domain.exceptions import ConsultationError
from app.modules.consultations.domain.models import (
    Consultation,
    ConsultationIncident,
    ConsultationOutcome,
    ConsultationStatusHistory,
)
from app.modules.consultations.domain.repositories import (
    CommunicationSessionRepository,
    ConsultationRepository,
    IncidentRepository,
    OutboxRepository,
    OutcomeRepository,
    ParticipantRepository,
    PresenceSessionRepository,
    StatusHistoryRepository,
)
from app.modules.consultations.infrastructure.appointments_adapter import AppointmentsAdapter
from app.modules.consultations.infrastructure.crypto import CONTENT_KEY_REFERENCE, ContentCipher

_UNSIGNED_DOCUMENTATION_STATUSES = frozenset({DocumentationStatus.NOT_STARTED.value, DocumentationStatus.DRAFT.value})


class LifecycleService:
    def __init__(
        self,
        consultation_repo: ConsultationRepository,
        participant_repo: ParticipantRepository,
        communication_session_repo: CommunicationSessionRepository,
        presence_repo: PresenceSessionRepository,
        outcome_repo: OutcomeRepository,
        incident_repo: IncidentRepository,
        status_history_repo: StatusHistoryRepository,
        outbox_repo: OutboxRepository,
        appointments: AppointmentsAdapter,
        cipher: ContentCipher,
    ) -> None:
        self._consultations = consultation_repo
        self._participants = participant_repo
        self._sessions = communication_session_repo
        self._presence = presence_repo
        self._outcomes = outcome_repo
        self._incidents = incident_repo
        self._status_history = status_history_repo
        self._outbox = outbox_repo
        self._appointments = appointments
        self._cipher = cipher

    async def _load_for_provider(self, consultation_id: uuid.UUID, provider_id: uuid.UUID) -> Consultation:
        consultation = await self._consultations.get_by_id_for_update(consultation_id)
        if consultation is None:
            raise ConsultationError.for_code("CONSULTATION_NOT_FOUND")
        if consultation.provider_id != provider_id:
            raise ConsultationError.for_code("CONSULTATION_PROVIDER_NOT_AUTHORISED")
        return consultation

    def _check_version(self, consultation: Consultation, expected_version: int) -> None:
        if consultation.version != expected_version:
            raise ConsultationError.for_code("CONSULTATION_VERSION_CONFLICT")

    async def start(
        self, consultation_id: uuid.UUID, *, provider_id: uuid.UUID, expected_version: int, now: datetime.datetime
    ) -> Consultation:
        consultation = await self._load_for_provider(consultation_id, provider_id)
        self._check_version(consultation, expected_version)

        if consultation.status not in {ConsultationStatus.READY.value, ConsultationStatus.WAITING_ROOM.value}:
            raise ConsultationError.for_code("CONSULTATION_STATE_INVALID")
        if now < consultation.join_window_opens_at or now > consultation.join_window_closes_at:
            raise ConsultationError.for_code("CONSULTATION_START_WINDOW_NOT_OPEN")
        if consultation.consent_state != ConsentState.SATISFIED.value:
            raise ConsultationError.for_code("CONSULTATION_CONSENT_REQUIRED")

        if consultation.delivery_mode in VIRTUAL_DELIVERY_MODES and consultation.delivery_mode != "SECURE_CHAT":
            care_subject = await self._participants.get_care_subject(consultation.id)
            if care_subject is None or care_subject.attendance_status not in {"PRESENT", "IN_WAITING_ROOM"}:
                raise ConsultationError.for_code("CONSULTATION_REQUIRED_PARTICIPANT_ABSENT")

        conflicting, _ = await self._consultations.list_for_provider(
            provider_id, status=[ConsultationStatus.IN_PROGRESS.value, ConsultationStatus.PAUSED.value], page=0, size=1
        )
        if any(c.id != consultation.id for c in conflicting):
            raise ConsultationError.for_code(
                "CONSULTATION_ACTIVE_SESSION_LIMIT_REACHED", "You already have another consultation in progress."
            )

        previous = consultation.status
        consultation.status = ConsultationStatus.IN_PROGRESS.value
        consultation.actual_start_at = now

        participants = await self._participants.list_for_consultation(consultation.id)
        for participant in participants:
            if participant.participant_type == "PRIMARY_PROVIDER" or (
                participant.participant_type in CARE_SUBJECT_PARTICIPANT_TYPES
                and participant.attendance_status in {"PRESENT", "IN_WAITING_ROOM"}
            ):
                participant.attendance_status = "PRESENT"

        await self._status_history.add(
            ConsultationStatusHistory(
                consultation_id=consultation.id,
                status_dimension="OPERATIONAL",
                previous_status=previous,
                new_status=consultation.status,
                actor_type="PROVIDER",
                changed_by_user_id=None,
            )
        )
        await self._outbox.enqueue(
            ConsultationEvent.STARTED,
            {"consultationId": str(consultation.id), "actualStartAt": now.isoformat()},
            aggregate_id=consultation.id,
            aggregate_version=consultation.version,
        )
        await self._appointments.notify_consultation_started(
            consultation.appointment_id, event_id=uuid.uuid4(), now=now
        )
        return consultation

    async def pause(
        self,
        consultation_id: uuid.UUID,
        *,
        provider_id: uuid.UUID,
        reason_code: str,
        comments: str | None,
        expected_version: int,
        now: datetime.datetime,
    ) -> Consultation:
        consultation = await self._load_for_provider(consultation_id, provider_id)
        self._check_version(consultation, expected_version)
        if consultation.status != ConsultationStatus.IN_PROGRESS.value:
            raise ConsultationError.for_code("CONSULTATION_STATE_INVALID")

        consultation.status = ConsultationStatus.PAUSED.value
        await self._status_history.add(
            ConsultationStatusHistory(
                consultation_id=consultation.id,
                status_dimension="OPERATIONAL",
                previous_status=ConsultationStatus.IN_PROGRESS.value,
                new_status=ConsultationStatus.PAUSED.value,
                actor_type="PROVIDER",
                reason_code=reason_code,
                comments=comments,
            )
        )
        await self._outbox.enqueue(
            ConsultationEvent.PAUSED,
            {"consultationId": str(consultation.id), "reasonCode": reason_code},
            aggregate_id=consultation.id,
            aggregate_version=consultation.version,
        )
        return consultation

    async def resume(
        self, consultation_id: uuid.UUID, *, provider_id: uuid.UUID, expected_version: int, now: datetime.datetime
    ) -> Consultation:
        consultation = await self._load_for_provider(consultation_id, provider_id)
        self._check_version(consultation, expected_version)
        if consultation.status != ConsultationStatus.PAUSED.value:
            raise ConsultationError.for_code("CONSULTATION_STATE_INVALID")

        consultation.status = ConsultationStatus.IN_PROGRESS.value
        await self._status_history.add(
            ConsultationStatusHistory(
                consultation_id=consultation.id,
                status_dimension="OPERATIONAL",
                previous_status=ConsultationStatus.PAUSED.value,
                new_status=ConsultationStatus.IN_PROGRESS.value,
                actor_type="PROVIDER",
            )
        )
        await self._outbox.enqueue(
            ConsultationEvent.RESUMED,
            {"consultationId": str(consultation.id)},
            aggregate_id=consultation.id,
            aggregate_version=consultation.version,
        )
        return consultation

    async def complete(
        self,
        consultation_id: uuid.UUID,
        *,
        provider_id: uuid.UUID,
        expected_version: int,
        disposition: str,
        follow_up_recommended: bool,
        follow_up_target_date: datetime.date | None,
        recommended_service_id: uuid.UUID | None,
        patient_instructions: str | None,
        prescription_requested: bool,
        referral_requested: bool,
        tests_requested: bool,
        emergency_escalation: bool,
        now: datetime.datetime,
    ) -> Consultation:
        consultation = await self._load_for_provider(consultation_id, provider_id)
        self._check_version(consultation, expected_version)
        if not is_transition_allowed(consultation.status, ConsultationStatus.COMPLETED.value):
            raise ConsultationError.for_code("CONSULTATION_STATE_INVALID")

        instructions_ciphertext = None
        instructions_key_ref = None
        if patient_instructions:
            instructions_ciphertext = self._cipher.encrypt(patient_instructions)
            instructions_key_ref = CONTENT_KEY_REFERENCE

        await self._outcomes.add(
            ConsultationOutcome(
                consultation_id=consultation.id,
                recorded_by_provider_id=provider_id,
                disposition=disposition,
                patient_instructions_ciphertext=instructions_ciphertext,
                patient_instructions_key_reference=instructions_key_ref,
                follow_up_recommended=follow_up_recommended,
                follow_up_target_date=follow_up_target_date,
                recommended_service_id=recommended_service_id,
                prescription_requested=prescription_requested,
                referral_requested=referral_requested,
                tests_requested=tests_requested,
                emergency_escalation=emergency_escalation,
            )
        )

        previous = consultation.status
        consultation.status = ConsultationStatus.COMPLETED.value
        consultation.actual_end_at = now
        consultation.completed_at = now
        if consultation.documentation_status in _UNSIGNED_DOCUMENTATION_STATUSES:
            consultation.documentation_status = DocumentationStatus.SIGNATURE_REQUIRED.value
        if emergency_escalation:
            consultation.emergency_escalation = True

        if consultation.current_communication_session_id is not None:
            for presence in await self._presence.list_open_for_session(consultation.current_communication_session_id):
                presence.left_at = now
                presence.termination_reason = "CONSULTATION_COMPLETED"

        await self._status_history.add(
            ConsultationStatusHistory(
                consultation_id=consultation.id,
                status_dimension="OPERATIONAL",
                previous_status=previous,
                new_status=consultation.status,
                actor_type="PROVIDER",
            )
        )
        await self._outbox.enqueue(
            ConsultationEvent.COMPLETED,
            {
                "consultationId": str(consultation.id),
                "disposition": disposition,
                "documentationStatus": consultation.documentation_status,
            },
            aggregate_id=consultation.id,
            aggregate_version=consultation.version,
        )
        if follow_up_recommended:
            await self._outbox.enqueue(
                ConsultationEvent.FOLLOW_UP_RECOMMENDED,
                {
                    "consultationId": str(consultation.id),
                    "targetDate": follow_up_target_date.isoformat() if follow_up_target_date else None,
                },
                aggregate_id=consultation.id,
                aggregate_version=consultation.version,
            )
        await self._appointments.notify_consultation_completed(
            consultation.appointment_id, event_id=uuid.uuid4(), now=now
        )
        return consultation

    async def force_terminate(
        self,
        consultation_id: uuid.UUID,
        *,
        actor_user_id: uuid.UUID,
        reason_code: str,
        comments: str | None,
        expected_version: int,
        now: datetime.datetime,
    ) -> Consultation:
        consultation = await self._consultations.get_by_id_for_update(consultation_id)
        if consultation is None:
            raise ConsultationError.for_code("CONSULTATION_NOT_FOUND")
        self._check_version(consultation, expected_version)
        if consultation.status not in FORCE_TERMINABLE_STATUSES:
            raise ConsultationError.for_code("CONSULTATION_STATE_INVALID")

        previous = consultation.status
        consultation.status = ConsultationStatus.CANCELLED.value
        consultation.cancelled_at = now
        consultation.cancellation_reason_code = reason_code

        if consultation.current_communication_session_id is not None:
            session_row = await self._sessions.get_by_id(consultation.current_communication_session_id)
            if session_row is not None:
                session_row.status = "ENDED"
                session_row.ended_at = now
            for presence in await self._presence.list_open_for_session(consultation.current_communication_session_id):
                presence.left_at = now
                presence.termination_reason = "FORCED_TERMINATION"

        details_ciphertext = self._cipher.encrypt(comments) if comments else None

        await self._incidents.add(
            ConsultationIncident(
                consultation_id=consultation.id,
                category="OTHER",
                severity="CRITICAL",
                summary=f"Consultation forcibly terminated: {reason_code}",
                details_ciphertext=details_ciphertext,
                details_key_reference=CONTENT_KEY_REFERENCE if details_ciphertext else None,
                raised_by_user_id=actor_user_id,
            )
        )
        await self._status_history.add(
            ConsultationStatusHistory(
                consultation_id=consultation.id,
                status_dimension="OPERATIONAL",
                previous_status=previous,
                new_status=consultation.status,
                actor_type="BACK_OFFICE",
                changed_by_user_id=actor_user_id,
                reason_code=reason_code,
                comments=comments,
            )
        )
        await self._outbox.enqueue(
            ConsultationEvent.CANCELLED,
            {"consultationId": str(consultation.id), "reasonCode": reason_code, "forced": True},
            aggregate_id=consultation.id,
            aggregate_version=consultation.version,
        )
        return consultation
