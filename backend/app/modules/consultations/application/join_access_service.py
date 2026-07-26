"""Participant join-access issuance (spec section 12) and the lightweight
connection-check endpoint (spec 13.4).

Join tokens use the same opaque-token-plus-HMAC-hash pattern already used
for appointment slot holds
(`appointments/application/slot_hold_service.py::_hash_token`) — the raw
token is handed to the caller and never persisted, only
`hmac(pepper, token)` is stored (`consultation_access_grants
.token_jti_hash`).
"""

from __future__ import annotations

import datetime
import hashlib
import hmac
import secrets
import uuid
from dataclasses import dataclass

from app.core.config import Settings
from app.modules.consultations.domain.enums import VIRTUAL_DELIVERY_MODES, ConsentState
from app.modules.consultations.domain.exceptions import ConsultationError
from app.modules.consultations.domain.models import ConsultationAccessGrant
from app.modules.consultations.domain.repositories import (
    AccessGrantRepository,
    CommunicationSessionRepository,
    ConsultationRepository,
    ParticipantRepository,
)
from app.modules.consultations.infrastructure.realtime_adapter import RealtimePort

_TERMINAL_STATUSES = frozenset({"CANCELLED", "FAILED", "COMPLETED", "PATIENT_NO_SHOW", "PROVIDER_NO_SHOW"})


def _hash_token(token: str, pepper: str) -> str:
    return hmac.new(pepper.encode(), token.encode(), hashlib.sha256).hexdigest()


@dataclass(slots=True)
class JoinAccessResult:
    access_grant_id: uuid.UUID
    join_token: str
    expires_at: datetime.datetime
    capabilities: list[str]
    waiting_room: bool
    region: str | None


class JoinAccessService:
    def __init__(
        self,
        consultation_repo: ConsultationRepository,
        participant_repo: ParticipantRepository,
        communication_session_repo: CommunicationSessionRepository,
        access_grant_repo: AccessGrantRepository,
        realtime: RealtimePort,
        settings: Settings,
    ) -> None:
        self._consultations = consultation_repo
        self._participants = participant_repo
        self._sessions = communication_session_repo
        self._access_grants = access_grant_repo
        self._realtime = realtime
        self._settings = settings

    async def issue(
        self,
        consultation_id: uuid.UUID,
        *,
        identity_user_id: uuid.UUID,
        requested_capabilities: list[str],
        device_id: str | None,
        identity_session_id: uuid.UUID | None,
        now: datetime.datetime,
    ) -> JoinAccessResult:
        consultation = await self._consultations.get_by_id(consultation_id)
        if consultation is None:
            raise ConsultationError.for_code("CONSULTATION_NOT_FOUND")
        if consultation.delivery_mode not in VIRTUAL_DELIVERY_MODES:
            raise ConsultationError.for_code(
                "CONSULTATION_STATE_INVALID", "Join access is not applicable to in-person consultations."
            )
        if consultation.status in _TERMINAL_STATUSES:
            raise ConsultationError.for_code("CONSULTATION_STATE_INVALID")

        participant = await self._participants.get_for_user(consultation_id, identity_user_id)
        if participant is None or participant.revoked_at is not None:
            raise ConsultationError.for_code("CONSULTATION_PARTICIPANT_NOT_AUTHORISED")
        if participant.invitation_status not in {"NOT_REQUIRED", "ACCEPTED"}:
            raise ConsultationError.for_code("CONSULTATION_PARTICIPANT_INVITATION_INVALID")

        if participant.join_eligible_from is not None and now < participant.join_eligible_from:
            raise ConsultationError.for_code("CONSULTATION_JOIN_WINDOW_NOT_OPEN")
        if participant.join_eligible_until is not None and now > participant.join_eligible_until:
            raise ConsultationError.for_code("CONSULTATION_JOIN_WINDOW_CLOSED")

        if consultation.consent_state != ConsentState.SATISFIED.value:
            raise ConsultationError.for_code("CONSULTATION_CONSENT_REQUIRED")

        session_row = await self._sessions.get_active_for_consultation(consultation_id)
        if session_row is None or session_row.status not in {"READY", "ACTIVE"}:
            raise ConsultationError.for_code("CONSULTATION_COMMUNICATION_SESSION_NOT_READY")

        capabilities = [c for c in requested_capabilities if c in (participant.allowed_capabilities or [])]

        provider_token = await self._realtime.issue_participant_token(
            session_row.external_session_id,
            participant_role=participant.participant_type,
            capabilities=capabilities,
            expiry_minutes=self._settings.consultation_join_token_expire_minutes,
        )
        token_jti = secrets.token_urlsafe(16)
        expires_at = now + datetime.timedelta(minutes=self._settings.consultation_join_token_expire_minutes)

        grant = ConsultationAccessGrant(
            consultation_id=consultation_id,
            participant_id=participant.id,
            communication_session_id=session_row.id,
            token_jti_hash=_hash_token(token_jti, self._settings.token_hash_pepper),
            capabilities=capabilities,
            device_id_hash=_hash_token(device_id, self._settings.token_hash_pepper) if device_id else None,
            identity_session_id=identity_session_id,
            issued_at=now,
            expires_at=expires_at,
        )
        await self._access_grants.add(grant)

        return JoinAccessResult(
            access_grant_id=grant.id,
            join_token=provider_token.token,
            expires_at=expires_at,
            capabilities=capabilities,
            waiting_room=True,
            region=session_row.region_code,
        )


class ConnectionCheckService:
    def __init__(self, consultation_repo: ConsultationRepository, participant_repo: ParticipantRepository) -> None:
        self._consultations = consultation_repo
        self._participants = participant_repo

    async def run_check(
        self,
        consultation_id: uuid.UUID,
        *,
        identity_user_id: uuid.UUID,
        microphone_ok: bool | None,
        camera_ok: bool | None,
        network_reachable: bool | None,
    ) -> str:
        consultation = await self._consultations.get_by_id(consultation_id)
        if consultation is None:
            raise ConsultationError.for_code("CONSULTATION_NOT_FOUND")
        participant = await self._participants.get_for_user(consultation_id, identity_user_id)
        if participant is None or participant.revoked_at is not None:
            raise ConsultationError.for_code("CONSULTATION_PARTICIPANT_NOT_AUTHORISED")

        if network_reachable is False:
            return "FAIL"
        if microphone_ok is False or camera_ok is False:
            return "WARN"
        return "PASS"
