"""Provider-neutral real-time communication adapter (spec sections 11.3,
24) and a mock implementation standing in for it.

Real video/audio/WebRTC/chat infrastructure (Twilio/Daily/Agora/Vonage/...)
is explicitly excluded from this module's ownership (spec section 2.4:
"Video, audio, WebRTC, TURN, or chat infrastructure implementation
supplied by a third party") — this Protocol is the seam a real vendor
adapter plugs into later, deliberately shaped so nothing above it
(`provisioning_service.py`, `join_access_service.py`, `recording_service.py`,
`webhook_service.py`) needs to change when that happens. The mock below is
this module's own equivalent of `app.shared.documents.port
.MockDocumentAdapter` — an in-memory, deterministic, fully-working stand-in,
kept module-local (rather than under `app/shared/`) since no other module
calls into real-time communication.
"""

from __future__ import annotations

import datetime
import hashlib
import hmac
import json
import secrets
import uuid
from dataclasses import dataclass
from typing import Protocol

SUPPORTED_WEBHOOK_EVENT_TYPES: frozenset[str] = frozenset(
    {
        "SESSION_CREATED",
        "SESSION_STARTED",
        "SESSION_ENDED",
        "PARTICIPANT_JOINED",
        "PARTICIPANT_LEFT",
        "RECORDING_STARTED",
        "RECORDING_STOPPED",
        "RECORDING_AVAILABLE",
        "RECORDING_FAILED",
        "SESSION_FAILED",
    }
)


@dataclass(slots=True)
class SessionCreateResult:
    external_session_id: str
    region_code: str | None
    recording_capable: bool


@dataclass(slots=True)
class ParticipantToken:
    token: str
    expires_at: datetime.datetime


@dataclass(slots=True)
class WebhookEvent:
    event_id: str
    event_type: str
    external_session_id: str | None
    external_participant_id: str | None
    occurred_at: datetime.datetime
    raw: dict


class RealtimePort(Protocol):
    provider_code: str

    async def create_session(
        self,
        *,
        idempotency_reference: str,
        delivery_mode: str,
        scheduled_start_at: datetime.datetime,
        scheduled_end_at: datetime.datetime,
    ) -> SessionCreateResult: ...

    async def end_session(self, external_session_id: str, *, reason: str) -> None: ...

    async def issue_participant_token(
        self, external_session_id: str, *, participant_role: str, capabilities: list[str], expiry_minutes: int
    ) -> ParticipantToken: ...

    async def start_recording(self, external_session_id: str) -> str:
        """Returns the provider-assigned recording identifier."""
        ...

    async def stop_recording(self, external_session_id: str, provider_recording_id: str) -> None: ...

    def validate_webhook(self, *, signature: str, body: bytes) -> bool: ...

    def parse_webhook(self, body: bytes) -> WebhookEvent: ...

    async def get_session_status(self, external_session_id: str) -> str | None: ...


class MockRealtimeAdapter:
    """Hands back an immediately-ready room and deterministic fake tokens —
    a real implementation would call out to a video/chat provider's API.
    Process-lifetime in-memory state only, same posture as every other
    mock adapter in this codebase.
    """

    provider_code = "MOCK_REALTIME"
    _webhook_secret = "mock-realtime-webhook-secret-dev-only"

    def __init__(self) -> None:
        self._sessions: dict[str, str] = {}
        self._sessions_by_reference: dict[str, str] = {}
        self._recordings: dict[str, str] = {}

    async def create_session(
        self,
        *,
        idempotency_reference: str,
        delivery_mode: str,
        scheduled_start_at: datetime.datetime,
        scheduled_end_at: datetime.datetime,
    ) -> SessionCreateResult:
        external_session_id = self._sessions_by_reference.get(idempotency_reference)
        if external_session_id is None:
            external_session_id = f"mock-room-{uuid.uuid4().hex[:16]}"
            self._sessions_by_reference[idempotency_reference] = external_session_id
            self._sessions[external_session_id] = "READY"
        return SessionCreateResult(
            external_session_id=external_session_id, region_code="af-south-mock", recording_capable=True
        )

    async def end_session(self, external_session_id: str, *, reason: str) -> None:
        if external_session_id in self._sessions:
            self._sessions[external_session_id] = "ENDED"

    async def issue_participant_token(
        self, external_session_id: str, *, participant_role: str, capabilities: list[str], expiry_minutes: int
    ) -> ParticipantToken:
        raw = secrets.token_urlsafe(24)
        expires_at = datetime.datetime.now(datetime.UTC) + datetime.timedelta(minutes=expiry_minutes)
        return ParticipantToken(token=f"mock.{external_session_id}.{participant_role}.{raw}", expires_at=expires_at)

    async def start_recording(self, external_session_id: str) -> str:
        provider_recording_id = f"mock-rec-{uuid.uuid4().hex[:16]}"
        self._recordings[provider_recording_id] = external_session_id
        return provider_recording_id

    async def stop_recording(self, external_session_id: str, provider_recording_id: str) -> None:
        return None

    def sign_webhook_body(self, body: bytes) -> str:
        """Mock-only helper (not part of `RealtimePort`) so tests/`.http`
        collections can construct validly-signed webhook requests without
        a real provider — the closest a mock can get to spec 24.2's
        "validate signature using provider-specific cryptography".
        """
        return hmac.new(self._webhook_secret.encode("utf-8"), body, hashlib.sha256).hexdigest()

    def validate_webhook(self, *, signature: str, body: bytes) -> bool:
        expected = self.sign_webhook_body(body)
        return hmac.compare_digest(expected, signature)

    def parse_webhook(self, body: bytes) -> WebhookEvent:
        payload = json.loads(body)
        occurred_at_raw = payload.get("occurredAt")
        occurred_at = (
            datetime.datetime.fromisoformat(occurred_at_raw.replace("Z", "+00:00"))
            if occurred_at_raw
            else datetime.datetime.now(datetime.UTC)
        )
        return WebhookEvent(
            event_id=payload["eventId"],
            event_type=payload["eventType"],
            external_session_id=payload.get("externalSessionId"),
            external_participant_id=payload.get("externalParticipantId"),
            occurred_at=occurred_at,
            raw=payload,
        )

    async def get_session_status(self, external_session_id: str) -> str | None:
        return self._sessions.get(external_session_id)


_adapter: MockRealtimeAdapter | None = None


def get_realtime_adapter() -> MockRealtimeAdapter:
    global _adapter
    if _adapter is None:
        _adapter = MockRealtimeAdapter()
    return _adapter
