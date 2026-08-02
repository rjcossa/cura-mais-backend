"""External real-time-provider webhook handling (spec section 24).

Signature validation and replay protection (via
`consultation_processed_events`, keyed on a namespaced UUID derived from
the provider's own event ID — that table's `event_id` column is a UUID,
while a real vendor's event ID is an arbitrary opaque string) happen here;
`api/webhook_routes.py` is a thin adapter that only extracts the raw body
and signature header. Payload-size limits and request-timestamp staleness
checks are not implemented — same acknowledged deferral as the handoff's
"Message/webhook rate limiting" item (no rate-limiting infra exists for
any module in this codebase yet).

Session lifecycle (`SESSION_STARTED/ENDED/FAILED`) and recording lifecycle
(`RECORDING_STARTED/STOPPED/AVAILABLE/FAILED`) events are applied directly
since both key off identifiers this module already owns and stores
(`external_session_id`, via `CommunicationSessionRepository
.get_by_provider_session`). `SESSION_CREATED` is a no-op here — this
module always creates the session row synchronously inside
`ProvisioningService.provision()` itself, not in reaction to this webhook.

`PARTICIPANT_JOINED`/`PARTICIPANT_LEFT` are acknowledged and marked
processed (satisfying spec 24.2's idempotency/replay requirement) but
deliberately do not mutate presence — this module has no stored mapping
from a vendor's opaque `externalParticipantId` back to our own
`participantId` (see `infrastructure/realtime_adapter.py`'s module
docstring). The *trusted* `/presence/joined`/`/presence/left` routes
already built in Task 3 are where a real deployment's gateway would
perform that translation before calling in with our own participant ID.
Fabricating a mapping here would violate spec 24.2's own "do not trust
participant identifiers supplied by the provider without mapping through
stored external references."
"""

from __future__ import annotations

import logging
import uuid

from app.modules.consultations.domain.events import ConsultationEvent
from app.modules.consultations.domain.exceptions import ConsultationError
from app.modules.consultations.domain.repositories import (
    CommunicationSessionRepository,
    ConsultationRepository,
    OutboxRepository,
    ProcessedEventRepository,
    RecordingRepository,
)
from app.modules.consultations.infrastructure.realtime_adapter import (
    SUPPORTED_WEBHOOK_EVENT_TYPES,
    RealtimePort,
    WebhookEvent,
)

logger = logging.getLogger(__name__)

_SESSION_EVENTS = frozenset({"SESSION_CREATED", "SESSION_STARTED", "SESSION_ENDED", "SESSION_FAILED"})
_RECORDING_EVENTS = frozenset({"RECORDING_STARTED", "RECORDING_STOPPED", "RECORDING_AVAILABLE", "RECORDING_FAILED"})


def _namespaced_event_id(provider: str, external_event_id: str) -> uuid.UUID:
    return uuid.uuid5(uuid.NAMESPACE_URL, f"consultations-webhook:{provider}:{external_event_id}")


class WebhookService:
    def __init__(
        self,
        consultation_repo: ConsultationRepository,
        session_repo: CommunicationSessionRepository,
        recording_repo: RecordingRepository,
        processed_event_repo: ProcessedEventRepository,
        outbox_repo: OutboxRepository,
        realtime: RealtimePort,
    ) -> None:
        self._consultations = consultation_repo
        self._sessions = session_repo
        self._recordings = recording_repo
        self._processed_events = processed_event_repo
        self._outbox = outbox_repo
        self._realtime = realtime

    async def handle(self, provider: str, *, signature: str | None, body: bytes, trust_internal: bool = False) -> bool:
        """Returns `True` if this call newly applied the event, `False` if
        it was a known duplicate — either way the route returns success
        (spec 24.2: "Return success for known duplicate events after
        verifying the signature"). `trust_internal=True` (a valid
        `X-Internal-Service-Token`, checked at the route layer) bypasses
        the provider-signature check — see `api/webhook_routes.py`'s
        docstring for why.
        """
        if not trust_internal and (
            not signature or not self._realtime.validate_webhook(signature=signature, body=body)
        ):
            raise ConsultationError.for_code("CONSULTATION_WEBHOOK_SIGNATURE_INVALID")

        event = self._realtime.parse_webhook(body)
        event_id = _namespaced_event_id(provider, event.event_id)
        if await self._processed_events.has_processed(event_id):
            return False

        if event.event_type not in SUPPORTED_WEBHOOK_EVENT_TYPES:
            logger.info("Ignoring unsupported realtime webhook event type %s from %s", event.event_type, provider)
        elif event.event_type in _SESSION_EVENTS:
            await self._apply_session_event(event)
        elif event.event_type in _RECORDING_EVENTS:
            await self._apply_recording_event(event)
        # else: PARTICIPANT_JOINED/PARTICIPANT_LEFT — acknowledged only, see module docstring.

        await self._processed_events.mark_processed(event_id, event.event_type, source_module=provider)
        return True

    async def _apply_session_event(self, event: WebhookEvent) -> None:
        if event.event_type == "SESSION_CREATED" or event.external_session_id is None:
            return
        session_row = await self._sessions.get_by_provider_session(
            self._realtime.provider_code, event.external_session_id
        )
        if session_row is None:
            return

        if event.event_type == "SESSION_STARTED":
            session_row.status = "ACTIVE"
            session_row.activated_at = event.occurred_at
        elif event.event_type == "SESSION_ENDED":
            session_row.status = "ENDED"
            session_row.ended_at = event.occurred_at
        elif event.event_type == "SESSION_FAILED":
            session_row.status = "FAILED"
            session_row.last_error_code = "REALTIME_PROVIDER_REPORTED_FAILURE"

    async def _apply_recording_event(self, event: WebhookEvent) -> None:
        if event.external_session_id is None:
            return
        session_row = await self._sessions.get_by_provider_session(
            self._realtime.provider_code, event.external_session_id
        )
        if session_row is None:
            return
        recording = await self._recordings.get_active_for_consultation(session_row.consultation_id)
        if recording is None:
            return

        if event.event_type == "RECORDING_STARTED":
            recording.status = "RECORDING"
            recording.started_at = event.occurred_at
        elif event.event_type == "RECORDING_STOPPED":
            recording.status = "STOPPED"
            recording.stopped_at = event.occurred_at
        elif event.event_type == "RECORDING_AVAILABLE":
            recording.status = "AVAILABLE"
            recording.available_at = event.occurred_at
            consultation = await self._consultations.get_by_id(session_row.consultation_id)
            await self._outbox.enqueue(
                ConsultationEvent.RECORDING_AVAILABLE,
                {"consultationId": str(session_row.consultation_id), "recordingId": str(recording.id)},
                aggregate_id=session_row.consultation_id,
                aggregate_version=consultation.version if consultation else None,
            )
        elif event.event_type == "RECORDING_FAILED":
            recording.status = "FAILED"
            recording.failure_code = "REALTIME_PROVIDER_REPORTED_FAILURE"
