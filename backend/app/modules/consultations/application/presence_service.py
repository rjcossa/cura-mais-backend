"""Waiting-room and presence handling (spec section 13). Callers are
trusted (the in-app gateway or a validated real-time-provider webhook —
enforced at the route layer via the internal-service-token check, not
here) and identify the participant directly by our own `participantId`
(the mapping from a real vendor's opaque external-participant reference
back to our participant would live in the gateway/adapter layer this
module doesn't own — see `infrastructure/realtime_adapter.py`'s module
docstring).
"""

from __future__ import annotations

import datetime
import uuid

from app.modules.consultations.domain.enums import CARE_SUBJECT_PARTICIPANT_TYPES, ConsultationStatus
from app.modules.consultations.domain.exceptions import ConsultationError
from app.modules.consultations.domain.models import ConsultationPresenceSession
from app.modules.consultations.domain.repositories import (
    CommunicationSessionRepository,
    ConsultationRepository,
    ParticipantRepository,
    PresenceSessionRepository,
)


class PresenceService:
    def __init__(
        self,
        consultation_repo: ConsultationRepository,
        participant_repo: ParticipantRepository,
        communication_session_repo: CommunicationSessionRepository,
        presence_repo: PresenceSessionRepository,
    ) -> None:
        self._consultations = consultation_repo
        self._participants = participant_repo
        self._sessions = communication_session_repo
        self._presence = presence_repo

    async def _resolve(self, consultation_id: uuid.UUID, participant_id: uuid.UUID):
        consultation = await self._consultations.get_by_id_for_update(consultation_id)
        if consultation is None:
            raise ConsultationError.for_code("CONSULTATION_NOT_FOUND")
        participant = await self._participants.get_by_id(participant_id)
        if participant is None or participant.consultation_id != consultation_id:
            raise ConsultationError.for_code("CONSULTATION_PARTICIPANT_NOT_FOUND")
        session_row = await self._sessions.get_active_for_consultation(consultation_id)
        if session_row is None:
            raise ConsultationError.for_code("CONSULTATION_COMMUNICATION_SESSION_NOT_FOUND")
        return consultation, participant, session_row

    async def record_joined(
        self,
        consultation_id: uuid.UUID,
        *,
        participant_id: uuid.UUID,
        provider_join_event_id: str | None,
        occurred_at: datetime.datetime,
        device_class: str | None,
        connection_quality: str,
    ) -> None:
        consultation, participant, session_row = await self._resolve(consultation_id, participant_id)

        if provider_join_event_id is not None:
            duplicate = await self._presence.get_by_provider_join_event(session_row.id, provider_join_event_id)
            if duplicate is not None:
                return

        already_open = await self._presence.get_open_for_participant(session_row.id, participant_id)
        if already_open is not None:
            return

        await self._presence.add(
            ConsultationPresenceSession(
                consultation_id=consultation_id,
                participant_id=participant_id,
                communication_session_id=session_row.id,
                provider_join_event_id=provider_join_event_id,
                device_class=device_class,
                connection_quality=connection_quality,
                joined_at=occurred_at,
            )
        )

        if participant.participant_type in CARE_SUBJECT_PARTICIPANT_TYPES:
            participant.attendance_status = "IN_WAITING_ROOM"
            if consultation.status == ConsultationStatus.READY.value:
                consultation.status = ConsultationStatus.WAITING_ROOM.value
        else:
            participant.attendance_status = "PRESENT"

    async def record_left(
        self,
        consultation_id: uuid.UUID,
        *,
        participant_id: uuid.UUID,
        occurred_at: datetime.datetime,
        termination_reason: str | None,
    ) -> None:
        _, participant, session_row = await self._resolve(consultation_id, participant_id)

        open_presence = await self._presence.get_open_for_participant(session_row.id, participant_id)
        if open_presence is None:
            return

        open_presence.left_at = occurred_at
        open_presence.termination_reason = termination_reason
        if participant.attendance_status in {"PRESENT", "IN_WAITING_ROOM"}:
            participant.attendance_status = "LEFT"
