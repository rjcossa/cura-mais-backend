"""Screening assignment lifecycle tests (agent-2 spec sections 6, 8, 14, 25.1)."""

from __future__ import annotations

import datetime
import uuid

from tests.conftest import (
    SCREENING_RUNTIME_INTERNAL_PERMISSIONS,
    SCREENING_RUNTIME_PATIENT_PERMISSIONS,
    auth_header,
    make_user_with_role,
    register_test_screening_definition,
    token_for,
)


async def _patient(session_factory):
    user_id = await make_user_with_role(session_factory, "PATIENT")
    token = await token_for(user_id, roles=["PATIENT"], permissions=SCREENING_RUNTIME_PATIENT_PERMISSIONS)
    return user_id, auth_header(token)


async def _internal_caller(session_factory):
    user_id = await make_user_with_role(session_factory, "BACK_OFFICE_REVIEWER")
    token = await token_for(user_id, roles=["BACK_OFFICE_REVIEWER"], permissions=SCREENING_RUNTIME_INTERNAL_PERMISSIONS)
    return user_id, auth_header(token)


async def test_create_appointment_assignment(client, session_factory):
    patient_id, _ = await _patient(session_factory)
    _, internal_headers = await _internal_caller(session_factory)
    definition = register_test_screening_definition()
    appointment_id = uuid.uuid4()

    r = await client.post(
        "/api/v1/internal/screenings/assignments",
        json={
            "templateVersionId": str(definition.version_id),
            "patientId": str(patient_id),
            "sourceType": "APPOINTMENT",
            "sourceReferenceId": str(appointment_id),
            "required": True,
            "completionPolicy": "BEFORE_APPOINTMENT",
        },
        headers=internal_headers,
    )
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    assert data["status"] == "PENDING"


async def test_duplicate_appointment_assignment_is_idempotent(client, session_factory):
    patient_id, _ = await _patient(session_factory)
    _, internal_headers = await _internal_caller(session_factory)
    definition = register_test_screening_definition()
    appointment_id = uuid.uuid4()
    body = {
        "templateVersionId": str(definition.version_id),
        "patientId": str(patient_id),
        "sourceType": "APPOINTMENT",
        "sourceReferenceId": str(appointment_id),
        "completionPolicy": "OPTIONAL",
    }

    r1 = await client.post("/api/v1/internal/screenings/assignments", json=body, headers=internal_headers)
    r2 = await client.post("/api/v1/internal/screenings/assignments", json=body, headers=internal_headers)
    assert r1.status_code == 200 and r2.status_code == 200
    assert r1.json()["data"]["assignmentId"] == r2.json()["data"]["assignmentId"]


async def test_unpublished_version_rejected(client, session_factory):
    patient_id, _ = await _patient(session_factory)
    _, internal_headers = await _internal_caller(session_factory)

    r = await client.post(
        "/api/v1/internal/screenings/assignments",
        json={
            "templateVersionId": str(uuid.uuid4()),
            "patientId": str(patient_id),
            "sourceType": "PATIENT_SELF_SERVICE",
            "completionPolicy": "OPTIONAL",
        },
        headers=internal_headers,
    )
    assert r.status_code == 422, r.text
    assert r.json()["error"]["code"] == "SCREENING_ASSIGNMENT_VERSION_NOT_PUBLISHED"


async def test_invalid_patient_rejected(client, session_factory):
    _, internal_headers = await _internal_caller(session_factory)
    definition = register_test_screening_definition()

    r = await client.post(
        "/api/v1/internal/screenings/assignments",
        json={
            "templateVersionId": str(definition.version_id),
            "patientId": str(uuid.uuid4()),
            "sourceType": "PATIENT_SELF_SERVICE",
            "completionPolicy": "OPTIONAL",
        },
        headers=internal_headers,
    )
    assert r.status_code == 404, r.text


async def test_due_date_before_creation_rejected(client, session_factory):
    patient_id, _ = await _patient(session_factory)
    _, internal_headers = await _internal_caller(session_factory)
    definition = register_test_screening_definition()

    r = await client.post(
        "/api/v1/internal/screenings/assignments",
        json={
            "templateVersionId": str(definition.version_id),
            "patientId": str(patient_id),
            "sourceType": "PATIENT_SELF_SERVICE",
            "completionPolicy": "OPTIONAL",
            "dueAt": (datetime.datetime.now(datetime.UTC) - datetime.timedelta(days=1)).isoformat(),
        },
        headers=internal_headers,
    )
    assert r.status_code == 422, r.text


async def test_patient_can_read_own_assignment_but_not_others(client, session_factory):
    patient_id, patient_headers = await _patient(session_factory)
    other_patient_id, other_headers = await _patient(session_factory)
    _, internal_headers = await _internal_caller(session_factory)
    definition = register_test_screening_definition(emergency_disclaimer={"en": "Not an emergency service."})

    created = await client.post(
        "/api/v1/internal/screenings/assignments",
        json={
            "templateVersionId": str(definition.version_id),
            "patientId": str(patient_id),
            "sourceType": "PATIENT_SELF_SERVICE",
            "completionPolicy": "OPTIONAL",
        },
        headers=internal_headers,
    )
    assignment_id = created.json()["data"]["assignmentId"]

    r_owner = await client.get(f"/api/v1/screenings/assignments/{assignment_id}", headers=patient_headers)
    assert r_owner.status_code == 200, r_owner.text
    assert r_owner.json()["data"]["emergencyDisclaimer"] == "Not an emergency service."

    r_other = await client.get(f"/api/v1/screenings/assignments/{assignment_id}", headers=other_headers)
    assert r_other.status_code == 403


async def test_list_my_assignments(client, session_factory):
    patient_id, patient_headers = await _patient(session_factory)
    _, internal_headers = await _internal_caller(session_factory)
    definition = register_test_screening_definition()

    await client.post(
        "/api/v1/internal/screenings/assignments",
        json={
            "templateVersionId": str(definition.version_id),
            "patientId": str(patient_id),
            "sourceType": "PATIENT_SELF_SERVICE",
            "completionPolicy": "OPTIONAL",
        },
        headers=internal_headers,
    )
    r = await client.get("/api/v1/screenings/me/assignments", headers=patient_headers)
    assert r.status_code == 200, r.text
    assert r.json()["data"]["totalElements"] == 1


async def test_cancel_assignment(client, session_factory):
    patient_id, _ = await _patient(session_factory)
    _, internal_headers = await _internal_caller(session_factory)
    definition = register_test_screening_definition()

    created = await client.post(
        "/api/v1/internal/screenings/assignments",
        json={
            "templateVersionId": str(definition.version_id),
            "patientId": str(patient_id),
            "sourceType": "PATIENT_SELF_SERVICE",
            "completionPolicy": "OPTIONAL",
        },
        headers=internal_headers,
    )
    assignment_id = created.json()["data"]["assignmentId"]

    r = await client.post(
        f"/api/v1/internal/screenings/assignments/{assignment_id}/cancel",
        json={"reasonCode": "TEST"},
        headers=internal_headers,
    )
    assert r.status_code == 200, r.text
    assert r.json()["data"]["status"] == "CANCELLED"

    r2 = await client.post(
        f"/api/v1/internal/screenings/assignments/{assignment_id}/cancel", json={}, headers=internal_headers
    )
    assert r2.status_code == 409
    assert r2.json()["error"]["code"] == "SCREENING_ASSIGNMENT_NOT_ACTIVE"


async def test_replace_assignment_before_session_starts(client, session_factory):
    patient_id, _ = await _patient(session_factory)
    _, internal_headers = await _internal_caller(session_factory)
    definition = register_test_screening_definition()
    new_definition = register_test_screening_definition(template_code="TEST_SCREENING_V2", checksum="test-checksum-v2")

    created = await client.post(
        "/api/v1/internal/screenings/assignments",
        json={
            "templateVersionId": str(definition.version_id),
            "patientId": str(patient_id),
            "sourceType": "PATIENT_SELF_SERVICE",
            "completionPolicy": "OPTIONAL",
        },
        headers=internal_headers,
    )
    assignment_id = created.json()["data"]["assignmentId"]

    r = await client.post(
        f"/api/v1/internal/screenings/assignments/{assignment_id}/replace",
        json={"newTemplateVersionId": str(new_definition.version_id)},
        headers=internal_headers,
    )
    assert r.status_code == 200, r.text
    new_assignment_id = r.json()["data"]["assignmentId"]
    assert new_assignment_id != assignment_id

    old = await client.get(f"/api/v1/screenings/assignments/{assignment_id}", headers=internal_headers)
    assert old.json()["data"]["status"] == "REPLACED"
