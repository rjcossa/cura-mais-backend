"""Clinical-note drafting, signing, amendment, and patient-visible summary
(spec section 16)."""

from __future__ import annotations

from tests.conftest import (
    CONSULTATION_PATIENT_PERMISSIONS,
    CONSULTATION_PROVIDER_PERMISSIONS,
    auth_header,
    create_consultation_via_adapter,
    get_consultation_version,
    make_confirmed_appointment,
    token_for,
)

_MINIMAL_CONTENT = {
    "chiefComplaint": "Persistent cough",
    "historyOfPresentIllness": "Cough for five days.",
    "assessment": "Likely uncomplicated upper respiratory infection.",
    "plan": "Supportive care and safety-net advice.",
    "followUp": "Review if symptoms persist for seven days.",
    "patientInstructions": "Seek urgent care for difficulty breathing.",
}


async def _provider_headers(appt, *, mfa=True) -> dict:
    token = await token_for(appt.provider_user_id, ["DOCTOR"], CONSULTATION_PROVIDER_PERMISSIONS, mfa_verified=mfa)
    return auth_header(token)


async def _patient_headers(appt) -> dict:
    token = await token_for(appt.patient_user_id, ["PATIENT"], CONSULTATION_PATIENT_PERMISSIONS)
    return auth_header(token)


async def _setup(session_factory):
    appt = await make_confirmed_appointment(session_factory)
    consultation_id = await create_consultation_via_adapter(session_factory, appt.appointment_id)
    return appt, consultation_id


async def _save_draft(client, consultation_id, headers, content=None):
    return await client.put(
        f"/api/v1/provider/consultations/{consultation_id}/note",
        json={"expectedNoteVersion": 0, "content": content or _MINIMAL_CONTENT},
        headers=headers,
    )


async def _sign(client, session_factory, consultation_id, headers, *, note_version: int = 1, **overrides):
    version = await get_consultation_version(session_factory, consultation_id)
    body = {
        "noteVersion": note_version,
        "attestation": "I confirm this note accurately represents the consultation.",
        "recentAuthenticationReference": "reauth-abc123",
        "expectedConsultationVersion": version,
        **overrides,
    }
    return await client.post(f"/api/v1/provider/consultations/{consultation_id}/note/sign", json=body, headers=headers)


async def test_save_draft_creates_note_and_version(client, session_factory):
    appt, consultation_id = await _setup(session_factory)
    headers = await _provider_headers(appt)

    r = await _save_draft(client, consultation_id, headers)
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    assert data["status"] == "DRAFT"
    assert data["currentVersionNumber"] == 1

    r2 = await client.get(f"/api/v1/provider/consultations/{consultation_id}/note", headers=headers)
    assert r2.status_code == 200, r2.text
    assert r2.json()["data"]["content"]["chiefComplaint"] == "Persistent cough"

    from app.modules.consultations.domain.models import Consultation

    async with session_factory() as session:
        consultation = await session.get(Consultation, consultation_id)
        assert consultation.documentation_status == "DRAFT"


async def test_save_draft_stale_version_conflict(client, session_factory):
    appt, consultation_id = await _setup(session_factory)
    headers = await _provider_headers(appt)
    await _save_draft(client, consultation_id, headers)

    r = await _save_draft(client, consultation_id, headers)
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "CONSULTATION_NOTE_VERSION_CONFLICT"


async def test_save_draft_second_version_preserves_first(client, session_factory):
    appt, consultation_id = await _setup(session_factory)
    headers = await _provider_headers(appt)
    await _save_draft(client, consultation_id, headers)
    updated_content = {**_MINIMAL_CONTENT, "plan": "Updated plan."}
    r = await client.put(
        f"/api/v1/provider/consultations/{consultation_id}/note",
        json={"expectedNoteVersion": 1, "content": updated_content},
        headers=headers,
    )
    assert r.status_code == 200, r.text
    assert r.json()["data"]["currentVersionNumber"] == 2

    r2 = await client.get(f"/api/v1/provider/consultations/{consultation_id}/note/versions/1", headers=headers)
    assert r2.status_code == 200, r2.text
    assert r2.json()["data"]["content"]["plan"] == "Supportive care and safety-net advice."


async def test_note_endpoints_denied_to_non_provider(client, session_factory):
    appt, consultation_id = await _setup(session_factory)
    r = await client.get(f"/api/v1/provider/consultations/{consultation_id}/note", headers=await _patient_headers(appt))
    assert r.status_code == 403


async def test_sign_note_success_sets_documentation_signed(client, session_factory):
    appt, consultation_id = await _setup(session_factory)
    headers = await _provider_headers(appt)
    await _save_draft(client, consultation_id, headers)

    r = await _sign(client, session_factory, consultation_id, headers)
    assert r.status_code == 200, r.text
    assert r.json()["data"]["contentHash"]

    from sqlalchemy import select

    from app.modules.consultations.domain.models import Consultation, ConsultationNote

    async with session_factory() as session:
        consultation = await session.get(Consultation, consultation_id)
        assert consultation.documentation_status == "SIGNED"

        note = (
            await session.execute(select(ConsultationNote).where(ConsultationNote.consultation_id == consultation_id))
        ).scalar_one()
        assert note.status == "SIGNED"
        assert note.latest_signed_version_id is not None


async def test_sign_note_incomplete_rejected(client, session_factory):
    appt, consultation_id = await _setup(session_factory)
    headers = await _provider_headers(appt)
    await _save_draft(client, consultation_id, headers, content={"chiefComplaint": "Cough"})

    r = await _sign(client, session_factory, consultation_id, headers)
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "CONSULTATION_NOTE_INCOMPLETE"


async def test_sign_note_requires_mfa(client, session_factory):
    appt, consultation_id = await _setup(session_factory)
    headers = await _provider_headers(appt)
    await _save_draft(client, consultation_id, headers)

    non_mfa_headers = await _provider_headers(appt, mfa=False)
    r = await _sign(client, session_factory, consultation_id, non_mfa_headers)
    assert r.status_code == 401


async def test_sign_note_twice_rejected(client, session_factory):
    appt, consultation_id = await _setup(session_factory)
    headers = await _provider_headers(appt)
    await _save_draft(client, consultation_id, headers)

    r1 = await _sign(client, session_factory, consultation_id, headers)
    assert r1.status_code == 200, r1.text
    r2 = await _sign(client, session_factory, consultation_id, headers)
    assert r2.status_code == 409
    assert r2.json()["error"]["code"] == "CONSULTATION_NOTE_ALREADY_SIGNED"


async def test_amend_signed_note(client, session_factory):
    appt, consultation_id = await _setup(session_factory)
    headers = await _provider_headers(appt)
    await _save_draft(client, consultation_id, headers)
    r_sign = await _sign(client, session_factory, consultation_id, headers)
    assert r_sign.status_code == 200, r_sign.text

    amended_content = {**_MINIMAL_CONTENT, "followUp": "Review within seven days if symptoms have not resolved."}
    r = await client.post(
        f"/api/v1/provider/consultations/{consultation_id}/note/amendments",
        json={
            "baseSignedVersion": 1,
            "amendmentReasonCode": "CLINICAL_CLARIFICATION",
            "amendmentReason": "Clarified the follow-up interval discussed with the patient.",
            "content": amended_content,
            "recentAuthenticationReference": "reauth-abc123",
        },
        headers=headers,
    )
    assert r.status_code == 200, r.text

    from sqlalchemy import select

    from app.modules.consultations.domain.models import Consultation, ConsultationNote

    async with session_factory() as session:
        consultation = await session.get(Consultation, consultation_id)
        assert consultation.documentation_status == "AMENDED"

        note = (
            await session.execute(select(ConsultationNote).where(ConsultationNote.consultation_id == consultation_id))
        ).scalar_one()
        assert note.status == "AMENDED"
        assert note.current_version_number == 2


async def test_amend_without_reason_rejected(client, session_factory):
    appt, consultation_id = await _setup(session_factory)
    headers = await _provider_headers(appt)
    await _save_draft(client, consultation_id, headers)
    r_sign = await _sign(client, session_factory, consultation_id, headers)
    assert r_sign.status_code == 200, r_sign.text

    r = await client.post(
        f"/api/v1/provider/consultations/{consultation_id}/note/amendments",
        json={
            "baseSignedVersion": 1,
            "amendmentReasonCode": "",
            "amendmentReason": "",
            "content": _MINIMAL_CONTENT,
            "recentAuthenticationReference": "reauth-abc123",
        },
        headers=headers,
    )
    assert r.status_code == 422


async def test_patient_summary_unavailable_before_signing(client, session_factory):
    appt, consultation_id = await _setup(session_factory)
    r = await client.get(f"/api/v1/consultations/{consultation_id}/summary", headers=await _patient_headers(appt))
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "CONSULTATION_SUMMARY_NOT_AVAILABLE"


async def test_patient_summary_available_after_signing(client, session_factory):
    appt, consultation_id = await _setup(session_factory)
    headers = await _provider_headers(appt)
    await _save_draft(client, consultation_id, headers)
    r_sign = await _sign(client, session_factory, consultation_id, headers)
    assert r_sign.status_code == 200, r_sign.text

    r = await client.get(f"/api/v1/consultations/{consultation_id}/summary", headers=await _patient_headers(appt))
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    assert data["patientInstructions"] == "Seek urgent care for difficulty breathing."
    assert "assessment" not in data
