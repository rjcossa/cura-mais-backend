"""Participant invitation, acceptance, and revocation (spec section 10.3-
10.5). Clinical-scope enforcement for an interpreter/additional provider
(spec 10.3: "MUST not receive provider note-writing, diagnosis,
prescription, recording-control, or participant-administration
capabilities") is naturally satisfied by this codebase's RBAC rather than
anything on the participant row itself: `allowed_capabilities` here is
capped to media capabilities only (AUDIO/VIDEO/CHAT), and clinical write
actions are separately gated by the caller's own `CONSULTATION_*_ASSIGNED`
permission, which an interpreter's account was never granted.
"""

from __future__ import annotations

import datetime
import uuid

from app.modules.consultations.domain.enums import INVITABLE_PARTICIPANT_TYPES
from app.modules.consultations.domain.events import ConsultationEvent
from app.modules.consultations.domain.exceptions import ConsultationError
from app.modules.consultations.domain.models import ConsultationParticipant
from app.modules.consultations.domain.repositories import (
    AccessGrantRepository,
    ConsultationRepository,
    OutboxRepository,
    ParticipantRepository,
    PresenceSessionRepository,
)
from app.modules.consultations.infrastructure.identity_adapter import IdentityAdapter

_MEDIA_CAPABILITIES = frozenset({"AUDIO", "VIDEO", "CHAT"})
_TERMINAL_STATUSES = frozenset({"CANCELLED", "FAILED", "COMPLETED", "PATIENT_NO_SHOW", "PROVIDER_NO_SHOW"})


class ParticipantService:
    def __init__(
        self,
        consultation_repo: ConsultationRepository,
        participant_repo: ParticipantRepository,
        access_grant_repo: AccessGrantRepository,
        presence_repo: PresenceSessionRepository,
        outbox_repo: OutboxRepository,
        identity: IdentityAdapter,
    ) -> None:
        self._consultations = consultation_repo
        self._participants = participant_repo
        self._access_grants = access_grant_repo
        self._presence = presence_repo
        self._outbox = outbox_repo
        self._identity = identity

    async def invite(
        self,
        consultation_id: uuid.UUID,
        *,
        inviter_provider_id: uuid.UUID,
        participant_type: str,
        identity_user_id: uuid.UUID,
        subject_reference_id: uuid.UUID,
        allowed_capabilities: list[str],
        now: datetime.datetime,
    ) -> ConsultationParticipant:
        consultation = await self._consultations.get_by_id(consultation_id)
        if consultation is None:
            raise ConsultationError.for_code("CONSULTATION_NOT_FOUND")
        if consultation.provider_id != inviter_provider_id:
            raise ConsultationError.for_code("CONSULTATION_PROVIDER_NOT_AUTHORISED")
        if consultation.status in _TERMINAL_STATUSES:
            raise ConsultationError.for_code("CONSULTATION_STATE_INVALID")
        if participant_type not in INVITABLE_PARTICIPANT_TYPES:
            raise ConsultationError.for_code("CONSULTATION_PARTICIPANT_TYPE_NOT_ALLOWED")

        if not await self._identity.is_user_active(identity_user_id):
            raise ConsultationError.for_code(
                "CONSULTATION_PARTICIPANT_NOT_AUTHORISED", "The invited account is not active."
            )

        display_name = await self._identity.get_display_name(identity_user_id, fallback=participant_type.title())
        capabilities = [c for c in allowed_capabilities if c in _MEDIA_CAPABILITIES] or ["AUDIO", "VIDEO", "CHAT"]

        participant = ConsultationParticipant(
            consultation_id=consultation_id,
            participant_type=participant_type,
            subject_reference_id=subject_reference_id,
            identity_user_id=identity_user_id,
            display_name_snapshot=display_name,
            invitation_status="INVITED",
            attendance_status="EXPECTED",
            allowed_capabilities=capabilities,
            join_eligible_from=consultation.join_window_opens_at,
            join_eligible_until=consultation.join_window_closes_at,
            invited_at=now,
        )
        await self._participants.add(participant)
        await self._outbox.enqueue(
            ConsultationEvent.PARTICIPANT_INVITED,
            {
                "consultationId": str(consultation_id),
                "participantId": str(participant.id),
                "participantType": participant_type,
            },
            aggregate_id=consultation_id,
            aggregate_version=consultation.version,
        )
        return participant

    async def accept(
        self, consultation_id: uuid.UUID, participant_id: uuid.UUID, *, actor_user_id: uuid.UUID, now: datetime.datetime
    ) -> ConsultationParticipant:
        participant = await self._participants.get_by_id_for_update(participant_id)
        if participant is None or participant.consultation_id != consultation_id:
            raise ConsultationError.for_code("CONSULTATION_PARTICIPANT_NOT_FOUND")
        if participant.identity_user_id != actor_user_id:
            raise ConsultationError.for_code("CONSULTATION_PARTICIPANT_NOT_AUTHORISED")
        if participant.invitation_status != "INVITED":
            raise ConsultationError.for_code("CONSULTATION_PARTICIPANT_INVITATION_INVALID")
        if participant.join_eligible_until is not None and now > participant.join_eligible_until:
            raise ConsultationError.for_code("CONSULTATION_PARTICIPANT_INVITATION_EXPIRED")

        participant.invitation_status = "ACCEPTED"
        participant.accepted_at = now
        await self._outbox.enqueue(
            ConsultationEvent.PARTICIPANT_INVITATION_ACCEPTED,
            {"consultationId": str(consultation_id), "participantId": str(participant.id)},
            aggregate_id=consultation_id,
        )
        return participant

    async def revoke(
        self,
        consultation_id: uuid.UUID,
        participant_id: uuid.UUID,
        *,
        revoker_provider_id: uuid.UUID,
        reason: str,
        now: datetime.datetime,
    ) -> ConsultationParticipant:
        consultation = await self._consultations.get_by_id(consultation_id)
        if consultation is None:
            raise ConsultationError.for_code("CONSULTATION_NOT_FOUND")
        if consultation.provider_id != revoker_provider_id:
            raise ConsultationError.for_code("CONSULTATION_PROVIDER_NOT_AUTHORISED")

        participant = await self._participants.get_by_id_for_update(participant_id)
        if participant is None or participant.consultation_id != consultation_id:
            raise ConsultationError.for_code("CONSULTATION_PARTICIPANT_NOT_FOUND")
        if participant.participant_type not in INVITABLE_PARTICIPANT_TYPES:
            raise ConsultationError.for_code("CONSULTATION_PARTICIPANT_TYPE_NOT_ALLOWED")

        participant.revoked_at = now
        participant.revocation_reason = reason
        participant.invitation_status = "REVOKED"
        participant.attendance_status = "REMOVED"

        await self._access_grants.revoke_all_for_participant(participant.id, reason="PARTICIPANT_REVOKED", now=now)

        if consultation.current_communication_session_id is not None:
            open_presence = await self._presence.get_open_for_participant(
                consultation.current_communication_session_id, participant.id
            )
            if open_presence is not None:
                open_presence.left_at = now
                open_presence.termination_reason = "REVOKED"

        await self._outbox.enqueue(
            ConsultationEvent.PARTICIPANT_REVOKED,
            {"consultationId": str(consultation_id), "participantId": str(participant.id), "reason": reason},
            aggregate_id=consultation_id,
            aggregate_version=consultation.version,
        )
        return participant
