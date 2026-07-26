"""Diagnoses and observations (spec section 17)."""

from __future__ import annotations

import datetime
import uuid

from tests.conftest import (
    CONSULTATION_PROVIDER_PERMISSIONS,
    auth_header,
    create_consultation_via_adapter,
    get_consultation_version,
    make_confirmed_appointment,
    token_for,
)


async def _provider_headers(appt) -> dict:
    token = await token_for(appt.provider_user_id, ["DOCTOR"], CONSULTATION_PROVIDER_PERMISSIONS, mfa_verified=True)
    return auth_header(token)


async def _setup(session_factory):
    appt = await make_confirmed_appointment(session_factory)
    consultation_id = await create_consultation_via_adapter(session_factory, appt.appointment_id)
    return appt, consultation_id


async def test_add_diagnosis_success(client, session_factory):
    appt, consultation_id = await _setup(session_factory)
    r = await client.post(
        f"/api/v1/provider/consultations/{consultation_id}/diagnoses",
        json={
            "diagnosisType": "WORKING",
            "codingSystem": "ICD-10",
            "code": "J06.9",
            "display": "Acute upper respiratory infection, unspecified",
            "rank": 1,
            "patientVisible": True,
        },
        headers=await _provider_headers(appt),
    )
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    assert data["code"] == "J06.9"
    assert data["status"] == "ACTIVE"


async def test_add_diagnosis_requires_code_or_text(client, session_factory):
    appt, consultation_id = await _setup(session_factory)
    r = await client.post(
        f"/api/v1/provider/consultations/{consultation_id}/diagnoses",
        json={"diagnosisType": "WORKING", "display": "Something"},
        headers=await _provider_headers(appt),
    )
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "CONSULTATION_DIAGNOSIS_CODE_INVALID"


async def test_text_only_diagnosis_allowed(client, session_factory):
    appt, consultation_id = await _setup(session_factory)
    r = await client.post(
        f"/api/v1/provider/consultations/{consultation_id}/diagnoses",
        json={"diagnosisType": "DIFFERENTIAL", "clinicalText": "Likely viral URI, no code available."},
        headers=await _provider_headers(appt),
    )
    assert r.status_code == 200, r.text


async def test_update_diagnosis_before_signature(client, session_factory):
    appt, consultation_id = await _setup(session_factory)
    headers = await _provider_headers(appt)
    r = await client.post(
        f"/api/v1/provider/consultations/{consultation_id}/diagnoses",
        json={"diagnosisType": "WORKING", "code": "J06.9", "display": "URI"},
        headers=headers,
    )
    diagnosis_id = r.json()["data"]["id"]

    r2 = await client.patch(
        f"/api/v1/provider/consultations/{consultation_id}/diagnoses/{diagnosis_id}",
        json={"expectedVersion": 1, "display": "Updated display"},
        headers=headers,
    )
    assert r2.status_code == 200, r2.text
    assert r2.json()["data"]["display"] == "Updated display"


async def test_update_diagnosis_locked_after_note_signed(client, session_factory):
    appt, consultation_id = await _setup(session_factory)
    headers = await _provider_headers(appt)
    r = await client.post(
        f"/api/v1/provider/consultations/{consultation_id}/diagnoses",
        json={"diagnosisType": "WORKING", "code": "J06.9", "display": "URI"},
        headers=headers,
    )
    diagnosis_id = r.json()["data"]["id"]

    content = {"chiefComplaint": "Cough", "assessment": "URI", "plan": "Rest"}
    await client.put(
        f"/api/v1/provider/consultations/{consultation_id}/note",
        json={"expectedNoteVersion": 0, "content": content},
        headers=headers,
    )
    version = await get_consultation_version(session_factory, consultation_id)
    await client.post(
        f"/api/v1/provider/consultations/{consultation_id}/note/sign",
        json={
            "noteVersion": 1,
            "attestation": "confirm",
            "recentAuthenticationReference": "reauth-1",
            "expectedConsultationVersion": version,
        },
        headers=headers,
    )

    r2 = await client.patch(
        f"/api/v1/provider/consultations/{consultation_id}/diagnoses/{diagnosis_id}",
        json={"expectedVersion": 0, "display": "Should not apply"},
        headers=headers,
    )
    assert r2.status_code == 409
    assert r2.json()["error"]["code"] == "CONSULTATION_DIAGNOSIS_LOCKED"


async def test_retract_diagnosis_always_allowed(client, session_factory):
    appt, consultation_id = await _setup(session_factory)
    headers = await _provider_headers(appt)
    r = await client.post(
        f"/api/v1/provider/consultations/{consultation_id}/diagnoses",
        json={"diagnosisType": "WORKING", "code": "J06.9", "display": "URI"},
        headers=headers,
    )
    diagnosis_id = r.json()["data"]["id"]

    r2 = await client.patch(
        f"/api/v1/provider/consultations/{consultation_id}/diagnoses/{diagnosis_id}",
        json={"expectedVersion": 0, "status": "RETRACTED", "retractionReason": "Ruled out on further review."},
        headers=headers,
    )
    assert r2.status_code == 200, r2.text
    assert r2.json()["data"]["status"] == "RETRACTED"


async def test_add_numeric_observation(client, session_factory):
    appt, consultation_id = await _setup(session_factory)
    r = await client.post(
        f"/api/v1/provider/consultations/{consultation_id}/observations",
        json={
            "codeSystem": "LOINC",
            "code": "8867-4",
            "display": "Heart rate",
            "valueType": "NUMERIC",
            "numericValue": 82,
            "unitCode": "/min",
            "source": "PATIENT_REPORTED",
            "measuredAt": datetime.datetime.now(datetime.UTC).isoformat(),
        },
        headers=await _provider_headers(appt),
    )
    assert r.status_code == 200, r.text
    assert r.json()["data"]["numericValue"] == 82.0


async def test_observation_multiple_values_rejected(client, session_factory):
    appt, consultation_id = await _setup(session_factory)
    r = await client.post(
        f"/api/v1/provider/consultations/{consultation_id}/observations",
        json={
            "display": "Weird",
            "valueType": "NUMERIC",
            "numericValue": 5,
            "textValue": "also text",
            "source": "PROVIDER_OBSERVED",
            "measuredAt": datetime.datetime.now(datetime.UTC).isoformat(),
        },
        headers=await _provider_headers(appt),
    )
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "CONSULTATION_OBSERVATION_INVALID"


async def test_screening_imported_observation_requires_reference(client, session_factory):
    appt, consultation_id = await _setup(session_factory)
    r = await client.post(
        f"/api/v1/provider/consultations/{consultation_id}/observations",
        json={
            "display": "Reported symptom score",
            "valueType": "NUMERIC",
            "numericValue": 3,
            "source": "SCREENING_IMPORTED",
            "measuredAt": datetime.datetime.now(datetime.UTC).isoformat(),
        },
        headers=await _provider_headers(appt),
    )
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "CONSULTATION_OBSERVATION_INVALID"


async def test_screening_imported_observation_with_reference_succeeds(client, session_factory):
    appt, consultation_id = await _setup(session_factory)
    r = await client.post(
        f"/api/v1/provider/consultations/{consultation_id}/observations",
        json={
            "display": "Reported symptom score",
            "valueType": "NUMERIC",
            "numericValue": 3,
            "source": "SCREENING_IMPORTED",
            "sourceReference": str(uuid.uuid4()),
            "measuredAt": datetime.datetime.now(datetime.UTC).isoformat(),
        },
        headers=await _provider_headers(appt),
    )
    assert r.status_code == 200, r.text


async def test_list_diagnoses_and_observations(client, session_factory):
    appt, consultation_id = await _setup(session_factory)
    headers = await _provider_headers(appt)
    await client.post(
        f"/api/v1/provider/consultations/{consultation_id}/diagnoses",
        json={"diagnosisType": "WORKING", "code": "J06.9", "display": "URI"},
        headers=headers,
    )
    await client.post(
        f"/api/v1/provider/consultations/{consultation_id}/observations",
        json={
            "display": "Temperature",
            "valueType": "NUMERIC",
            "numericValue": 37.2,
            "source": "PROVIDER_OBSERVED",
            "measuredAt": datetime.datetime.now(datetime.UTC).isoformat(),
        },
        headers=headers,
    )

    r1 = await client.get(f"/api/v1/provider/consultations/{consultation_id}/diagnoses", headers=headers)
    assert len(r1.json()["data"]) == 1
    r2 = await client.get(f"/api/v1/provider/consultations/{consultation_id}/observations", headers=headers)
    assert len(r2.json()["data"]) == 1
