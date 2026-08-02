"""Submission tests (agent-2 spec sections 13, 25.6, 25.7)."""

from __future__ import annotations

from tests.conftest import (
    SCREENING_RUNTIME_PATIENT_PERMISSIONS,
    auth_header,
    make_screening_assignment,
    make_user_with_role,
    register_test_screening_definition,
    start_test_screening_session,
    token_for,
)


async def _patient(session_factory):
    user_id = await make_user_with_role(session_factory, "PATIENT")
    token = await token_for(user_id, roles=["PATIENT"], permissions=SCREENING_RUNTIME_PATIENT_PERMISSIONS)
    return user_id, auth_header(token)


async def _start(client, session_factory, headers, patient_id, definition):
    assignment_id = await make_screening_assignment(
        session_factory, patient_id=patient_id, template_version_id=definition.version_id
    )
    session_id, version = await start_test_screening_session(client, headers, assignment_id)
    return assignment_id, session_id, version


async def _answer_all_required(client, session_id, version, headers):
    r1 = await client.put(
        f"/api/v1/screenings/sessions/{session_id}/answers/HAS_SYMPTOM",
        json={"answer": False, "sessionVersion": version},
        headers=headers,
    )
    version = r1.json()["data"]["sessionVersion"]
    r2 = await client.put(
        f"/api/v1/screenings/sessions/{session_id}/answers/SEVERITY",
        json={"answer": "MILD", "sessionVersion": version},
        headers=headers,
    )
    version = r2.json()["data"]["sessionVersion"]
    return version


async def test_successful_submission_completes_assignment(client, session_factory):
    patient_id, headers = await _patient(session_factory)
    definition = register_test_screening_definition()
    assignment_id, session_id, version = await _start(client, session_factory, headers, patient_id, definition)
    version = await _answer_all_required(client, session_id, version, headers)

    r = await client.post(
        f"/api/v1/screenings/sessions/{session_id}/submit",
        json={"confirmAccuracy": True, "confirmNoEmergencyReliance": True, "sessionVersion": version},
        headers=headers,
    )
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    assert data["status"] == "SUBMITTED"
    assert data["evaluationStatus"] == "PENDING"
    assert data["responseSnapshotId"]

    assignment = await client.get(f"/api/v1/screenings/assignments/{assignment_id}", headers=headers)
    assert assignment.json()["data"]["status"] == "COMPLETED"


async def test_missing_required_answer_rejected(client, session_factory):
    patient_id, headers = await _patient(session_factory)
    definition = register_test_screening_definition()
    _assignment_id, session_id, version = await _start(client, session_factory, headers, patient_id, definition)

    r = await client.post(
        f"/api/v1/screenings/sessions/{session_id}/submit",
        json={"confirmAccuracy": True, "confirmNoEmergencyReliance": True, "sessionVersion": version},
        headers=headers,
    )
    assert r.status_code == 422, r.text
    assert r.json()["error"]["code"] == "SCREENING_REQUIRED_ANSWER_MISSING"


async def test_declaration_not_accepted_rejected(client, session_factory):
    patient_id, headers = await _patient(session_factory)
    definition = register_test_screening_definition()
    _assignment_id, session_id, version = await _start(client, session_factory, headers, patient_id, definition)
    version = await _answer_all_required(client, session_id, version, headers)

    r = await client.post(
        f"/api/v1/screenings/sessions/{session_id}/submit",
        json={"confirmAccuracy": True, "confirmNoEmergencyReliance": False, "sessionVersion": version},
        headers=headers,
    )
    assert r.status_code == 422, r.text
    assert r.json()["error"]["code"] == "SCREENING_CONFIRMATION_REQUIRED"


async def test_definition_checksum_mismatch_rejected_safely(client, session_factory):
    from app.shared.screening_definitions.port import get_screening_definition_adapter

    patient_id, headers = await _patient(session_factory)
    definition = register_test_screening_definition()
    _assignment_id, session_id, version = await _start(client, session_factory, headers, patient_id, definition)
    version = await _answer_all_required(client, session_id, version, headers)

    # Simulate the published definition changing underneath the session
    # (spec 25.7 "Definition checksum mismatch").
    definition.checksum = "a-different-checksum"
    get_screening_definition_adapter().register_definition(definition)

    r = await client.post(
        f"/api/v1/screenings/sessions/{session_id}/submit",
        json={"confirmAccuracy": True, "confirmNoEmergencyReliance": True, "sessionVersion": version},
        headers=headers,
    )
    assert r.status_code == 409, r.text
    assert r.json()["error"]["code"] == "SCREENING_DEFINITION_CHECKSUM_MISMATCH"

    session_get = await client.get(f"/api/v1/screenings/sessions/{session_id}", headers=headers)
    assert session_get.json()["data"]["status"] != "SUBMITTED"


async def test_duplicate_submit_is_idempotent(client, session_factory):
    patient_id, headers = await _patient(session_factory)
    definition = register_test_screening_definition()
    _assignment_id, session_id, version = await _start(client, session_factory, headers, patient_id, definition)
    version = await _answer_all_required(client, session_id, version, headers)

    body = {"confirmAccuracy": True, "confirmNoEmergencyReliance": True, "sessionVersion": version}
    r1 = await client.post(f"/api/v1/screenings/sessions/{session_id}/submit", json=body, headers=headers)
    assert r1.status_code == 200, r1.text

    r2 = await client.post(f"/api/v1/screenings/sessions/{session_id}/submit", json=body, headers=headers)
    assert r2.status_code == 200, r2.text
    assert r1.json()["data"]["responseSnapshotId"] == r2.json()["data"]["responseSnapshotId"]


async def test_submitted_session_rejects_all_answer_mutations(client, session_factory):
    patient_id, headers = await _patient(session_factory)
    definition = register_test_screening_definition()
    _assignment_id, session_id, version = await _start(client, session_factory, headers, patient_id, definition)
    version = await _answer_all_required(client, session_id, version, headers)

    submit = await client.post(
        f"/api/v1/screenings/sessions/{session_id}/submit",
        json={"confirmAccuracy": True, "confirmNoEmergencyReliance": True, "sessionVersion": version},
        headers=headers,
    )
    assert submit.status_code == 200, submit.text

    r_save = await client.put(
        f"/api/v1/screenings/sessions/{session_id}/answers/HAS_SYMPTOM",
        json={"answer": True, "sessionVersion": version},
        headers=headers,
    )
    assert r_save.status_code == 409
    assert r_save.json()["error"]["code"] == "SCREENING_SESSION_ALREADY_SUBMITTED"

    r_delete = await client.delete(
        f"/api/v1/screenings/sessions/{session_id}/answers/HAS_SYMPTOM?sessionVersion={version}", headers=headers
    )
    assert r_delete.status_code == 409
    assert r_delete.json()["error"]["code"] == "SCREENING_SESSION_ALREADY_SUBMITTED"

    r_batch = await client.put(
        f"/api/v1/screenings/sessions/{session_id}/answers",
        json={"answers": [{"questionCode": "HAS_SYMPTOM", "answer": True}], "sessionVersion": version},
        headers=headers,
    )
    assert r_batch.status_code == 409
    assert r_batch.json()["error"]["code"] == "SCREENING_SESSION_ALREADY_SUBMITTED"
