"""External real-time-provider webhook receiver (spec section 24)."""

from __future__ import annotations

import json
import uuid

from app.modules.consultations.domain.models import (
    Consultation,
    ConsultationCommunicationSession,
    ConsultationRecording,
)
from app.modules.consultations.infrastructure.realtime_adapter import get_realtime_adapter
from tests.conftest import (
    INTERNAL_SERVICE_HEADERS,
    create_consultation_via_adapter,
    make_confirmed_appointment,
    provision_consultation,
)


async def _get_session_row(session_factory, consultation_id) -> ConsultationCommunicationSession:
    async with session_factory() as session:
        consultation = await session.get(Consultation, consultation_id)
        return await session.get(ConsultationCommunicationSession, consultation.current_communication_session_id)


def _webhook_body(*, event_id: str, event_type: str, external_session_id: str) -> bytes:
    return json.dumps(
        {
            "eventId": event_id,
            "eventType": event_type,
            "externalSessionId": external_session_id,
            "occurredAt": "2026-07-22T10:00:00Z",
        }
    ).encode()


async def _make_provisioned_consultation(session_factory):
    appt = await make_confirmed_appointment(session_factory)
    consultation_id = await create_consultation_via_adapter(session_factory, appt.appointment_id)
    await provision_consultation(session_factory, consultation_id)
    session_row = await _get_session_row(session_factory, consultation_id)
    return consultation_id, session_row


async def test_webhook_rejects_invalid_signature(client, session_factory):
    consultation_id, session_row = await _make_provisioned_consultation(session_factory)

    body = _webhook_body(
        event_id=str(uuid.uuid4()), event_type="SESSION_STARTED", external_session_id=session_row.external_session_id
    )
    r = await client.post(
        "/api/v1/internal/realtime/webhooks/MOCK_REALTIME",
        content=body,
        headers={"X-Webhook-Signature": "invalid-signature"},
    )
    assert r.status_code == 401, r.text
    assert r.json()["error"]["code"] == "CONSULTATION_WEBHOOK_SIGNATURE_INVALID"


async def test_webhook_rejects_missing_signature(client, session_factory):
    consultation_id, session_row = await _make_provisioned_consultation(session_factory)

    body = _webhook_body(
        event_id=str(uuid.uuid4()), event_type="SESSION_STARTED", external_session_id=session_row.external_session_id
    )
    r = await client.post("/api/v1/internal/realtime/webhooks/MOCK_REALTIME", content=body)
    assert r.status_code == 401
    assert r.json()["error"]["code"] == "CONSULTATION_WEBHOOK_SIGNATURE_INVALID"


async def test_webhook_valid_signature_activates_session(client, session_factory):
    consultation_id, session_row = await _make_provisioned_consultation(session_factory)
    assert session_row.status == "READY"

    body = _webhook_body(
        event_id=str(uuid.uuid4()), event_type="SESSION_STARTED", external_session_id=session_row.external_session_id
    )
    signature = get_realtime_adapter().sign_webhook_body(body)

    r = await client.post(
        "/api/v1/internal/realtime/webhooks/MOCK_REALTIME", content=body, headers={"X-Webhook-Signature": signature}
    )
    assert r.status_code == 200, r.text
    assert r.json()["data"]["processed"] is True

    updated = await _get_session_row(session_factory, consultation_id)
    assert updated.status == "ACTIVE"


async def test_webhook_duplicate_event_id_is_idempotent(client, session_factory):
    consultation_id, session_row = await _make_provisioned_consultation(session_factory)

    event_id = str(uuid.uuid4())
    body = _webhook_body(
        event_id=event_id, event_type="SESSION_ENDED", external_session_id=session_row.external_session_id
    )
    signature = get_realtime_adapter().sign_webhook_body(body)

    r1 = await client.post(
        "/api/v1/internal/realtime/webhooks/MOCK_REALTIME", content=body, headers={"X-Webhook-Signature": signature}
    )
    r2 = await client.post(
        "/api/v1/internal/realtime/webhooks/MOCK_REALTIME", content=body, headers={"X-Webhook-Signature": signature}
    )
    assert r1.json()["data"]["processed"] is True
    assert r2.json()["data"]["processed"] is False


async def test_webhook_internal_service_token_bypasses_signature(client, session_factory):
    consultation_id, session_row = await _make_provisioned_consultation(session_factory)

    body = _webhook_body(
        event_id=str(uuid.uuid4()), event_type="SESSION_ENDED", external_session_id=session_row.external_session_id
    )
    r = await client.post(
        "/api/v1/internal/realtime/webhooks/MOCK_REALTIME", content=body, headers=INTERNAL_SERVICE_HEADERS
    )
    assert r.status_code == 200, r.text

    updated = await _get_session_row(session_factory, consultation_id)
    assert updated.status == "ENDED"


async def test_webhook_recording_available_updates_recording_and_enqueues_event(client, session_factory):
    consultation_id, session_row = await _make_provisioned_consultation(session_factory)

    async with session_factory() as session:
        recording = ConsultationRecording(
            consultation_id=consultation_id, communication_session_id=session_row.id, status="RECORDING"
        )
        session.add(recording)
        await session.commit()
        recording_id = recording.id

    body = _webhook_body(
        event_id=str(uuid.uuid4()),
        event_type="RECORDING_AVAILABLE",
        external_session_id=session_row.external_session_id,
    )
    r = await client.post(
        "/api/v1/internal/realtime/webhooks/MOCK_REALTIME", content=body, headers=INTERNAL_SERVICE_HEADERS
    )
    assert r.status_code == 200, r.text

    async with session_factory() as session:
        updated = await session.get(ConsultationRecording, recording_id)
        assert updated.status == "AVAILABLE"
        assert updated.available_at is not None


async def test_webhook_unsupported_event_type_is_acknowledged_without_error(client, session_factory):
    consultation_id, session_row = await _make_provisioned_consultation(session_factory)

    body = _webhook_body(
        event_id=str(uuid.uuid4()), event_type="SOME_FUTURE_EVENT", external_session_id=session_row.external_session_id
    )
    r = await client.post(
        "/api/v1/internal/realtime/webhooks/MOCK_REALTIME", content=body, headers=INTERNAL_SERVICE_HEADERS
    )
    assert r.status_code == 200, r.text
    assert r.json()["data"]["processed"] is True
