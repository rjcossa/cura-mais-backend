"""Consultation recording state machine (spec section 20)."""

from __future__ import annotations

from app.modules.consultations.domain.models import Consultation
from tests.conftest import (
    CONSULTATION_PATIENT_PERMISSIONS,
    CONSULTATION_PROVIDER_PERMISSIONS,
    auth_header,
    get_consultation_version,
    make_startable_consultation,
    token_for,
)


async def _provider_headers(appt, *, mfa: bool = True) -> dict:
    token = await token_for(appt.provider_user_id, ["DOCTOR"], CONSULTATION_PROVIDER_PERMISSIONS, mfa_verified=mfa)
    return auth_header(token)


async def _start(client, session_factory, consultation_id, headers) -> None:
    version = await get_consultation_version(session_factory, consultation_id)
    r = await client.post(
        f"/api/v1/provider/consultations/{consultation_id}/start", json={"expectedVersion": version}, headers=headers
    )
    assert r.status_code == 200, r.text


async def _make_in_progress_consultation(client, session_factory):
    appt, consultation_id = await make_startable_consultation(session_factory)
    await _start(client, session_factory, consultation_id, await _provider_headers(appt))
    return appt, consultation_id


async def _grant_recording_consent(client, consultation_id, appt) -> None:
    patient_token = await token_for(appt.patient_user_id, ["PATIENT"], CONSULTATION_PATIENT_PERMISSIONS)
    r = await client.post(
        f"/api/v1/consultations/{consultation_id}/consents",
        json={
            "consentType": "CONSULTATION_RECORDING",
            "policyCode": "recording-policy",
            "policyVersion": "1.0",
            "decision": "GRANTED",
            "captureMethod": "WEB_CHECKBOX",
        },
        headers=auth_header(patient_token),
    )
    assert r.status_code == 200, r.text


async def _permit_recording(session_factory, consultation_id) -> None:
    async with session_factory() as session:
        consultation = await session.get(Consultation, consultation_id)
        consultation.recording_permitted = True
        await session.commit()


async def test_start_stop_recording_round_trip(client, session_factory):
    appt, consultation_id = await _make_in_progress_consultation(client, session_factory)
    await _grant_recording_consent(client, consultation_id, appt)
    await _permit_recording(session_factory, consultation_id)

    r = await client.post(
        f"/api/v1/consultations/{consultation_id}/recording/start", headers=await _provider_headers(appt)
    )
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    assert data["status"] == "RECORDING"
    assert data["startedAt"] is not None
    recording_id = data["id"]

    r2 = await client.post(
        f"/api/v1/consultations/{consultation_id}/recording/stop", headers=await _provider_headers(appt)
    )
    assert r2.status_code == 200, r2.text
    data2 = r2.json()["data"]
    assert data2["id"] == recording_id
    assert data2["status"] == "STOPPED"
    assert data2["stoppedAt"] is not None


async def test_start_rejected_when_not_permitted(client, session_factory):
    appt, consultation_id = await _make_in_progress_consultation(client, session_factory)
    await _grant_recording_consent(client, consultation_id, appt)
    # recording_permitted left at its default False.

    r = await client.post(
        f"/api/v1/consultations/{consultation_id}/recording/start", headers=await _provider_headers(appt)
    )
    assert r.status_code == 403, r.text
    assert r.json()["error"]["code"] == "CONSULTATION_RECORDING_NOT_ALLOWED"


async def test_start_rejected_without_patient_consent(client, session_factory):
    appt, consultation_id = await _make_in_progress_consultation(client, session_factory)
    await _permit_recording(session_factory, consultation_id)
    # No CONSULTATION_RECORDING consent captured.

    r = await client.post(
        f"/api/v1/consultations/{consultation_id}/recording/start", headers=await _provider_headers(appt)
    )
    assert r.status_code == 409, r.text
    assert r.json()["error"]["code"] == "CONSULTATION_RECORDING_CONSENT_REQUIRED"


async def test_start_requires_mfa(client, session_factory):
    appt, consultation_id = await _make_in_progress_consultation(client, session_factory)
    await _grant_recording_consent(client, consultation_id, appt)
    await _permit_recording(session_factory, consultation_id)

    r = await client.post(
        f"/api/v1/consultations/{consultation_id}/recording/start", headers=await _provider_headers(appt, mfa=False)
    )
    assert r.status_code == 401
    assert r.json()["error"]["code"] == "MFA_REQUIRED"


async def test_stop_rejects_when_no_active_recording(client, session_factory):
    appt, consultation_id = await _make_in_progress_consultation(client, session_factory)

    r = await client.post(
        f"/api/v1/consultations/{consultation_id}/recording/stop", headers=await _provider_headers(appt)
    )
    assert r.status_code == 409, r.text
    assert r.json()["error"]["code"] == "CONSULTATION_RECORDING_NOT_ACTIVE"


async def test_start_rejects_second_active_recording(client, session_factory):
    appt, consultation_id = await _make_in_progress_consultation(client, session_factory)
    await _grant_recording_consent(client, consultation_id, appt)
    await _permit_recording(session_factory, consultation_id)

    headers = await _provider_headers(appt)
    r1 = await client.post(f"/api/v1/consultations/{consultation_id}/recording/start", headers=headers)
    assert r1.status_code == 200, r1.text

    r2 = await client.post(f"/api/v1/consultations/{consultation_id}/recording/start", headers=headers)
    assert r2.status_code == 409
    assert r2.json()["error"]["code"] == "CONSULTATION_RECORDING_ALREADY_ACTIVE"
