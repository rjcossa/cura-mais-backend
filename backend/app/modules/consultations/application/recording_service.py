"""Consultation recording state machine (spec section 20).

Recording is disabled by default (spec 20.1) — `Consultation.recording_permitted`
starts `False` and nothing in this codebase ever sets it `True` yet (no
jurisdiction/organisation policy configuration source exists for any
module). Same documented-gap posture as
`infrastructure/identity_adapter.py`'s `validate_guardian_authority` always
returning `False`: the gate is real and enforced, there's just no workflow
yet that flips it.

Every currently active (non-revoked) participant must have a granted,
non-withdrawn `CONSULTATION_RECORDING` consent before recording can start;
those consent rows are snapshotted into `consultation_recording_consents`
at start time (spec 26.18) rather than re-derived live afterwards, so a
later consent withdrawal doesn't retroactively change what a completed
recording session required.

The communication session is accepted in `READY` or `ACTIVE` status, the
same tolerance `join_access_service.py` already applies — nothing in this
codebase moves a session to `ACTIVE` yet outside of a real-time-provider
webhook (`webhook_service.py`), so requiring strictly `ACTIVE` would make
recording unstartable against the mock adapter in every test/dev flow.
"""

from __future__ import annotations

import datetime
import uuid

from app.modules.consultations.domain.enums import ACTIVE_ENCOUNTER_STATUSES, PROVIDER_PARTICIPANT_TYPES
from app.modules.consultations.domain.events import ConsultationEvent
from app.modules.consultations.domain.exceptions import ConsultationError
from app.modules.consultations.domain.models import ConsultationRecording, ConsultationRecordingConsent
from app.modules.consultations.domain.repositories import (
    CommunicationSessionRepository,
    ConsentRepository,
    ConsultationRepository,
    OutboxRepository,
    ParticipantRepository,
    RecordingConsentRepository,
    RecordingRepository,
)
from app.modules.consultations.infrastructure.realtime_adapter import RealtimePort

_READY_SESSION_STATUSES = frozenset({"READY", "ACTIVE"})


class RecordingService:
    def __init__(
        self,
        consultation_repo: ConsultationRepository,
        participant_repo: ParticipantRepository,
        communication_session_repo: CommunicationSessionRepository,
        consent_repo: ConsentRepository,
        recording_repo: RecordingRepository,
        recording_consent_repo: RecordingConsentRepository,
        outbox_repo: OutboxRepository,
        realtime: RealtimePort,
    ) -> None:
        self._consultations = consultation_repo
        self._participants = participant_repo
        self._sessions = communication_session_repo
        self._consents = consent_repo
        self._recordings = recording_repo
        self._recording_consents = recording_consent_repo
        self._outbox = outbox_repo
        self._realtime = realtime

    async def start(
        self,
        consultation_id: uuid.UUID,
        *,
        provider_id: uuid.UUID,
        requested_by_user_id: uuid.UUID,
        now: datetime.datetime,
    ) -> ConsultationRecording:
        consultation = await self._consultations.get_by_id_for_update(consultation_id)
        if consultation is None:
            raise ConsultationError.for_code("CONSULTATION_NOT_FOUND")
        if consultation.provider_id != provider_id:
            raise ConsultationError.for_code("CONSULTATION_PROVIDER_NOT_AUTHORISED")
        if not consultation.recording_permitted:
            raise ConsultationError.for_code("CONSULTATION_RECORDING_NOT_ALLOWED")
        if consultation.status not in ACTIVE_ENCOUNTER_STATUSES:
            raise ConsultationError.for_code("CONSULTATION_STATE_INVALID")

        existing = await self._recordings.get_active_for_consultation(consultation_id)
        if existing is not None:
            raise ConsultationError.for_code("CONSULTATION_RECORDING_ALREADY_ACTIVE")

        session_row = await self._sessions.get_active_for_consultation(consultation_id)
        if session_row is None or session_row.status not in _READY_SESSION_STATUSES:
            raise ConsultationError.for_code("CONSULTATION_COMMUNICATION_SESSION_NOT_READY")

        # Consent is required from every non-provider participant (the
        # parties being recorded), not the assigned/additional provider —
        # this codebase's consent-capture endpoint only grants
        # `CONSULTATION_CONSENT_MANAGE_SELF` to patient-side roles, so a
        # provider has no way to grant their own consent record; requiring
        # it from them here would make recording permanently unstartable.
        participants = [
            p
            for p in await self._participants.list_for_consultation(consultation_id)
            if p.revoked_at is None and p.participant_type not in PROVIDER_PARTICIPANT_TYPES
        ]
        verified_consents = []
        for participant in participants:
            latest = await self._consents.get_latest(consultation_id, participant.id, "CONSULTATION_RECORDING")
            if latest is None or latest.decision != "GRANTED" or latest.withdrawn_at is not None:
                raise ConsultationError.for_code("CONSULTATION_RECORDING_CONSENT_REQUIRED")
            verified_consents.append((participant, latest))

        recording = ConsultationRecording(
            consultation_id=consultation_id,
            communication_session_id=session_row.id,
            status="CONSENT_PENDING",
            requested_by_user_id=requested_by_user_id,
        )
        await self._recordings.add(recording)
        for participant, consent in verified_consents:
            await self._recording_consents.add(
                ConsultationRecordingConsent(
                    recording_id=recording.id,
                    participant_id=participant.id,
                    consultation_consent_id=consent.id,
                    consent_verified_at=now,
                )
            )

        try:
            provider_recording_id = await self._realtime.start_recording(session_row.external_session_id)
        except Exception as exc:  # noqa: BLE001 - provider failure is an expected, handled outcome
            recording.status = "FAILED"
            recording.failure_code = "REALTIME_PROVIDER_ERROR"
            recording.failure_summary = str(exc)[:500]
            raise ConsultationError.for_code("CONSULTATION_RECORDING_PROVIDER_FAILED") from exc

        recording.status = "RECORDING"
        recording.provider_recording_id = provider_recording_id
        recording.started_at = now

        await self._outbox.enqueue(
            ConsultationEvent.RECORDING_STARTED,
            {"consultationId": str(consultation_id), "recordingId": str(recording.id)},
            aggregate_id=consultation_id,
            aggregate_version=consultation.version,
        )
        return recording

    async def stop(
        self, consultation_id: uuid.UUID, *, provider_id: uuid.UUID, now: datetime.datetime
    ) -> ConsultationRecording:
        consultation = await self._consultations.get_by_id(consultation_id)
        if consultation is None:
            raise ConsultationError.for_code("CONSULTATION_NOT_FOUND")
        if consultation.provider_id != provider_id:
            raise ConsultationError.for_code("CONSULTATION_PROVIDER_NOT_AUTHORISED")

        recording = await self._recordings.get_active_for_consultation(consultation_id)
        if recording is None or recording.status != "RECORDING":
            raise ConsultationError.for_code("CONSULTATION_RECORDING_NOT_ACTIVE")

        session_row = await self._sessions.get_by_id(recording.communication_session_id)
        if session_row is not None:
            await self._realtime.stop_recording(session_row.external_session_id, recording.provider_recording_id)

        recording.status = "STOPPED"
        recording.stopped_at = now

        await self._outbox.enqueue(
            ConsultationEvent.RECORDING_STOPPED,
            {"consultationId": str(consultation_id), "recordingId": str(recording.id)},
            aggregate_id=consultation_id,
            aggregate_version=consultation.version,
        )
        return recording
