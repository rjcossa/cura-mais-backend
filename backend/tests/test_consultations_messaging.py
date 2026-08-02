"""Secure consultation messaging (spec section 15)."""

from __future__ import annotations

import uuid

from tests.conftest import (
    CONSULTATION_PATIENT_PERMISSIONS,
    CONSULTATION_PROVIDER_PERMISSIONS,
    auth_header,
    create_consultation_via_adapter,
    make_confirmed_appointment,
    make_user_with_role,
    token_for,
)


async def _patient_headers(appt) -> dict:
    token = await token_for(appt.patient_user_id, ["PATIENT"], CONSULTATION_PATIENT_PERMISSIONS)
    return auth_header(token)


async def _provider_headers(appt) -> dict:
    token = await token_for(appt.provider_user_id, ["DOCTOR"], CONSULTATION_PROVIDER_PERMISSIONS)
    return auth_header(token)


async def test_send_and_list_round_trip_with_decrypted_text(client, session_factory):
    appt = await make_confirmed_appointment(session_factory)
    consultation_id = await create_consultation_via_adapter(session_factory, appt.appointment_id)

    r = await client.post(
        f"/api/v1/consultations/{consultation_id}/messages",
        json={"clientMessageId": str(uuid.uuid4()), "messageType": "TEXT", "text": "I can hear you now."},
        headers=await _patient_headers(appt),
    )
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    assert data["sequenceNumber"] == 1
    assert data["text"] == "I can hear you now."

    r2 = await client.get(f"/api/v1/consultations/{consultation_id}/messages", headers=await _provider_headers(appt))
    assert r2.status_code == 200, r2.text
    content = r2.json()["data"]["content"]
    assert len(content) == 1
    assert content[0]["text"] == "I can hear you now."


async def test_sequence_numbers_increment_across_senders(client, session_factory):
    appt = await make_confirmed_appointment(session_factory)
    consultation_id = await create_consultation_via_adapter(session_factory, appt.appointment_id)

    r1 = await client.post(
        f"/api/v1/consultations/{consultation_id}/messages",
        json={"clientMessageId": str(uuid.uuid4()), "text": "Hello from patient"},
        headers=await _patient_headers(appt),
    )
    r2 = await client.post(
        f"/api/v1/consultations/{consultation_id}/messages",
        json={"clientMessageId": str(uuid.uuid4()), "text": "Hello from provider"},
        headers=await _provider_headers(appt),
    )
    assert r1.json()["data"]["sequenceNumber"] == 1
    assert r2.json()["data"]["sequenceNumber"] == 2


async def test_send_message_idempotent_by_client_message_id(client, session_factory):
    appt = await make_confirmed_appointment(session_factory)
    consultation_id = await create_consultation_via_adapter(session_factory, appt.appointment_id)
    client_message_id = str(uuid.uuid4())
    headers = await _patient_headers(appt)

    r1 = await client.post(
        f"/api/v1/consultations/{consultation_id}/messages",
        json={"clientMessageId": client_message_id, "text": "Retry me"},
        headers=headers,
    )
    r2 = await client.post(
        f"/api/v1/consultations/{consultation_id}/messages",
        json={"clientMessageId": client_message_id, "text": "Retry me"},
        headers=headers,
    )
    assert r1.json()["data"]["messageId"] == r2.json()["data"]["messageId"]
    assert r1.json()["data"]["sequenceNumber"] == r2.json()["data"]["sequenceNumber"]


async def test_send_rejects_unauthorized_user(client, session_factory):
    appt = await make_confirmed_appointment(session_factory)
    consultation_id = await create_consultation_via_adapter(session_factory, appt.appointment_id)
    other = await make_user_with_role(session_factory, "PATIENT")
    token = await token_for(other, ["PATIENT"], CONSULTATION_PATIENT_PERMISSIONS)

    r = await client.post(
        f"/api/v1/consultations/{consultation_id}/messages",
        json={"clientMessageId": str(uuid.uuid4()), "text": "hi"},
        headers=auth_header(token),
    )
    assert r.status_code == 403
    assert r.json()["error"]["code"] == "CONSULTATION_PARTICIPANT_NOT_AUTHORISED"


async def test_send_rejects_system_message_type(client, session_factory):
    appt = await make_confirmed_appointment(session_factory)
    consultation_id = await create_consultation_via_adapter(session_factory, appt.appointment_id)

    r = await client.post(
        f"/api/v1/consultations/{consultation_id}/messages",
        json={"clientMessageId": str(uuid.uuid4()), "messageType": "SYSTEM", "text": "spoofed"},
        headers=await _patient_headers(appt),
    )
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "CONSULTATION_MESSAGE_TYPE_NOT_ALLOWED"


async def test_send_rejects_too_long_message(client, session_factory):
    appt = await make_confirmed_appointment(session_factory)
    consultation_id = await create_consultation_via_adapter(session_factory, appt.appointment_id)

    r = await client.post(
        f"/api/v1/consultations/{consultation_id}/messages",
        json={"clientMessageId": str(uuid.uuid4()), "text": "x" * 5000},
        headers=await _patient_headers(appt),
    )
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "CONSULTATION_MESSAGE_TOO_LARGE"


async def test_send_rejects_after_cancelled(client, session_factory):
    from app.modules.consultations.domain.models import Consultation

    appt = await make_confirmed_appointment(session_factory)
    consultation_id = await create_consultation_via_adapter(session_factory, appt.appointment_id)

    async with session_factory() as session:
        consultation = await session.get(Consultation, consultation_id)
        consultation.status = "CANCELLED"
        await session.commit()

    r = await client.post(
        f"/api/v1/consultations/{consultation_id}/messages",
        json={"clientMessageId": str(uuid.uuid4()), "text": "too late"},
        headers=await _patient_headers(appt),
    )
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "CONSULTATION_MESSAGE_WINDOW_CLOSED"


async def test_attachment_reference_requires_valid_attachment(client, session_factory):
    appt = await make_confirmed_appointment(session_factory)
    consultation_id = await create_consultation_via_adapter(session_factory, appt.appointment_id)

    r = await client.post(
        f"/api/v1/consultations/{consultation_id}/messages",
        json={
            "clientMessageId": str(uuid.uuid4()),
            "messageType": "ATTACHMENT_REFERENCE",
            "attachmentId": str(uuid.uuid4()),
        },
        headers=await _patient_headers(appt),
    )
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "CONSULTATION_MESSAGE_ATTACHMENT_INVALID"


async def test_list_messages_after_sequence_filters(client, session_factory):
    appt = await make_confirmed_appointment(session_factory)
    consultation_id = await create_consultation_via_adapter(session_factory, appt.appointment_id)
    headers = await _patient_headers(appt)

    for i in range(3):
        await client.post(
            f"/api/v1/consultations/{consultation_id}/messages",
            json={"clientMessageId": str(uuid.uuid4()), "text": f"message {i}"},
            headers=headers,
        )

    r = await client.get(f"/api/v1/consultations/{consultation_id}/messages?afterSequence=1", headers=headers)
    assert r.status_code == 200, r.text
    content = r.json()["data"]["content"]
    assert [m["sequenceNumber"] for m in content] == [2, 3]
