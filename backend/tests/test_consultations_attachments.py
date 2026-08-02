"""Attachments (spec section 18)."""

from __future__ import annotations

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


async def _upload(client, consultation_id, headers, **overrides) -> dict:
    payload = {
        "attachmentType": "PATIENT_SHARED_IMAGE",
        "fileName": "rash-photo.jpg",
        "mimeType": "image/jpeg",
        "fileSize": 845201,
        "intendedVisibility": "PATIENT_AND_PROVIDER",
        **overrides,
    }
    r = await client.post(
        f"/api/v1/consultations/{consultation_id}/attachments/upload-request", json=payload, headers=headers
    )
    return r


async def test_upload_confirm_list_round_trip(client, session_factory):
    appt = await make_confirmed_appointment(session_factory)
    consultation_id = await create_consultation_via_adapter(session_factory, appt.appointment_id)
    patient_headers = await _patient_headers(appt)

    r = await _upload(client, consultation_id, patient_headers)
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    attachment_id = data["attachmentId"]
    assert data["documentId"]
    assert data["uploadUrl"]

    r2 = await client.post(
        f"/api/v1/consultations/{consultation_id}/attachments/{attachment_id}/confirm",
        json={"checksum": "sha256:deadbeef", "caption": "Taken this morning.", "includeInMedicalRecord": True},
        headers=patient_headers,
    )
    assert r2.status_code == 200, r2.text
    confirmed = r2.json()["data"]
    assert confirmed["processingStatus"] == "AVAILABLE"
    assert confirmed["caption"] == "Taken this morning."
    assert confirmed["includeInMedicalRecord"] is True

    r3 = await client.get(f"/api/v1/consultations/{consultation_id}/attachments", headers=patient_headers)
    assert r3.status_code == 200, r3.text
    listed = r3.json()["data"]
    assert len(listed) == 1
    assert listed[0]["id"] == attachment_id

    provider_headers = await _provider_headers(appt)
    r4 = await client.get(f"/api/v1/consultations/{consultation_id}/attachments", headers=provider_headers)
    assert r4.status_code == 200, r4.text
    assert len(r4.json()["data"]) == 1


async def test_screenshot_type_rejected_by_default(client, session_factory):
    appt = await make_confirmed_appointment(session_factory)
    consultation_id = await create_consultation_via_adapter(session_factory, appt.appointment_id)

    r = await _upload(client, consultation_id, await _patient_headers(appt), attachmentType="SCREENSHOT")
    assert r.status_code == 422, r.text
    assert r.json()["error"]["code"] == "CONSULTATION_ATTACHMENT_TYPE_NOT_ALLOWED"


async def test_file_too_large_rejected(client, session_factory):
    appt = await make_confirmed_appointment(session_factory)
    consultation_id = await create_consultation_via_adapter(session_factory, appt.appointment_id)

    r = await _upload(client, consultation_id, await _patient_headers(appt), fileSize=50 * 1024 * 1024)
    assert r.status_code == 422, r.text
    assert r.json()["error"]["code"] == "CONSULTATION_ATTACHMENT_FILE_TOO_LARGE"


async def test_disallowed_mime_type_rejected(client, session_factory):
    appt = await make_confirmed_appointment(session_factory)
    consultation_id = await create_consultation_via_adapter(session_factory, appt.appointment_id)

    r = await _upload(client, consultation_id, await _patient_headers(appt), mimeType="application/x-msdownload")
    assert r.status_code == 422, r.text
    assert r.json()["error"]["code"] == "CONSULTATION_ATTACHMENT_MIME_TYPE_NOT_ALLOWED"


async def test_upload_rejects_unauthorized_user(client, session_factory):
    appt = await make_confirmed_appointment(session_factory)
    consultation_id = await create_consultation_via_adapter(session_factory, appt.appointment_id)
    other = await make_user_with_role(session_factory, "PATIENT")
    token = await token_for(other, ["PATIENT"], CONSULTATION_PATIENT_PERMISSIONS)

    r = await _upload(client, consultation_id, auth_header(token))
    assert r.status_code == 403
    assert r.json()["error"]["code"] == "CONSULTATION_PARTICIPANT_NOT_AUTHORISED"


async def test_confirm_rejects_non_uploader(client, session_factory):
    appt = await make_confirmed_appointment(session_factory)
    consultation_id = await create_consultation_via_adapter(session_factory, appt.appointment_id)
    patient_headers = await _patient_headers(appt)

    r = await _upload(client, consultation_id, patient_headers)
    attachment_id = r.json()["data"]["attachmentId"]

    provider_headers = await _provider_headers(appt)
    r2 = await client.post(
        f"/api/v1/consultations/{consultation_id}/attachments/{attachment_id}/confirm",
        json={"checksum": "sha256:deadbeef"},
        headers=provider_headers,
    )
    assert r2.status_code == 403
    assert r2.json()["error"]["code"] == "CONSULTATION_PARTICIPANT_NOT_AUTHORISED"


async def test_provider_only_visibility_hidden_from_patient(client, session_factory):
    appt = await make_confirmed_appointment(session_factory)
    consultation_id = await create_consultation_via_adapter(session_factory, appt.appointment_id)
    provider_headers = await _provider_headers(appt)

    r = await _upload(
        client,
        consultation_id,
        provider_headers,
        attachmentType="PROVIDER_SHARED_DOCUMENT",
        intendedVisibility="PROVIDER_ONLY",
    )
    assert r.status_code == 200, r.text

    patient_headers = await _patient_headers(appt)
    r2 = await client.get(f"/api/v1/consultations/{consultation_id}/attachments", headers=patient_headers)
    assert r2.status_code == 200, r2.text
    assert r2.json()["data"] == []

    r3 = await client.get(f"/api/v1/consultations/{consultation_id}/attachments", headers=provider_headers)
    assert len(r3.json()["data"]) == 1


async def test_remove_by_uploader_soft_deletes(client, session_factory):
    appt = await make_confirmed_appointment(session_factory)
    consultation_id = await create_consultation_via_adapter(session_factory, appt.appointment_id)
    patient_headers = await _patient_headers(appt)

    r = await _upload(client, consultation_id, patient_headers)
    attachment_id = r.json()["data"]["attachmentId"]

    r2 = await client.delete(
        f"/api/v1/consultations/{consultation_id}/attachments/{attachment_id}", headers=patient_headers
    )
    assert r2.status_code == 200, r2.text
    assert r2.json()["data"]["processingStatus"] == "REMOVED"

    r3 = await client.get(f"/api/v1/consultations/{consultation_id}/attachments", headers=patient_headers)
    assert r3.json()["data"] == []


async def test_remove_rejects_non_uploader_non_provider(client, session_factory):
    appt = await make_confirmed_appointment(session_factory)
    consultation_id = await create_consultation_via_adapter(session_factory, appt.appointment_id)
    patient_headers = await _patient_headers(appt)

    r = await _upload(client, consultation_id, patient_headers)
    attachment_id = r.json()["data"]["attachmentId"]

    other = await make_user_with_role(session_factory, "PATIENT")
    other_token = await token_for(other, ["PATIENT"], CONSULTATION_PATIENT_PERMISSIONS)

    r2 = await client.delete(
        f"/api/v1/consultations/{consultation_id}/attachments/{attachment_id}", headers=auth_header(other_token)
    )
    assert r2.status_code == 403
    assert r2.json()["error"]["code"] == "CONSULTATION_PARTICIPANT_NOT_AUTHORISED"


async def test_remove_locked_attachment_rejected(client, session_factory):
    from app.modules.consultations.domain.models import ConsultationAttachment

    appt = await make_confirmed_appointment(session_factory)
    consultation_id = await create_consultation_via_adapter(session_factory, appt.appointment_id)
    patient_headers = await _patient_headers(appt)

    r = await _upload(client, consultation_id, patient_headers)
    attachment_id = r.json()["data"]["attachmentId"]

    async with session_factory() as session:
        attachment = await session.get(ConsultationAttachment, attachment_id)
        attachment.decision_locked = True
        await session.commit()

    r2 = await client.delete(
        f"/api/v1/consultations/{consultation_id}/attachments/{attachment_id}", headers=patient_headers
    )
    assert r2.status_code == 409
    assert r2.json()["error"]["code"] == "CONSULTATION_ATTACHMENT_LOCKED"


async def test_provider_can_remove_patient_uploaded_attachment(client, session_factory):
    appt = await make_confirmed_appointment(session_factory)
    consultation_id = await create_consultation_via_adapter(session_factory, appt.appointment_id)
    patient_headers = await _patient_headers(appt)

    r = await _upload(client, consultation_id, patient_headers)
    attachment_id = r.json()["data"]["attachmentId"]

    provider_headers = await _provider_headers(appt)
    r2 = await client.delete(
        f"/api/v1/consultations/{consultation_id}/attachments/{attachment_id}", headers=provider_headers
    )
    assert r2.status_code == 200, r2.text
