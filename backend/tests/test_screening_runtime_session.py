"""Screening session lifecycle tests (agent-2 spec sections 9, 25.2)."""

from __future__ import annotations

import datetime

from tests.conftest import (
    SCREENING_RUNTIME_PATIENT_PERMISSIONS,
    auth_header,
    make_screening_assignment,
    make_user_with_role,
    register_test_screening_definition,
    token_for,
)


async def _patient(session_factory):
    user_id = await make_user_with_role(session_factory, "PATIENT")
    token = await token_for(user_id, roles=["PATIENT"], permissions=SCREENING_RUNTIME_PATIENT_PERMISSIONS)
    return user_id, auth_header(token)


async def test_start_first_session(client, session_factory):
    patient_id, headers = await _patient(session_factory)
    definition = register_test_screening_definition()
    assignment_id = await make_screening_assignment(
        session_factory, patient_id=patient_id, template_version_id=definition.version_id
    )

    r = await client.post(
        f"/api/v1/screenings/assignments/{assignment_id}/sessions",
        json={"respondentType": "PATIENT", "locale": "en", "acceptEmergencyDisclaimer": True},
        headers=headers,
    )
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    assert data["status"] == "IN_PROGRESS"
    assert data["progressPercentage"] == 0

    assignment_check = await client.get(f"/api/v1/screenings/assignments/{assignment_id}", headers=headers)
    assert assignment_check.json()["data"]["status"] == "IN_PROGRESS"


async def test_resume_existing_session_does_not_create_new_attempt(client, session_factory):
    patient_id, headers = await _patient(session_factory)
    definition = register_test_screening_definition()
    assignment_id = await make_screening_assignment(
        session_factory, patient_id=patient_id, template_version_id=definition.version_id, maximum_attempts=2
    )

    r1 = await client.post(
        f"/api/v1/screenings/assignments/{assignment_id}/sessions",
        json={"respondentType": "PATIENT", "locale": "en", "acceptEmergencyDisclaimer": True},
        headers=headers,
    )
    r2 = await client.post(
        f"/api/v1/screenings/assignments/{assignment_id}/sessions",
        json={"respondentType": "PATIENT", "locale": "en", "acceptEmergencyDisclaimer": True},
        headers=headers,
    )
    assert r1.json()["data"]["sessionId"] == r2.json()["data"]["sessionId"]


async def test_attempt_limit_exceeded(client, session_factory):
    from app.core.database import get_session_factory
    from app.modules.screening_runtime.domain.models import ScreeningSession

    patient_id, headers = await _patient(session_factory)
    definition = register_test_screening_definition()
    assignment_id = await make_screening_assignment(
        session_factory, patient_id=patient_id, template_version_id=definition.version_id, maximum_attempts=1
    )

    r1 = await client.post(
        f"/api/v1/screenings/assignments/{assignment_id}/sessions",
        json={"respondentType": "PATIENT", "locale": "en", "acceptEmergencyDisclaimer": True},
        headers=headers,
    )
    session_id = r1.json()["data"]["sessionId"]

    # Force the session terminal so a second attempt is actually attempted
    # rather than transparently resumed.
    async with get_session_factory()() as db:
        session_row = await db.get(ScreeningSession, __import__("uuid").UUID(session_id))
        session_row.status = "ABANDONED"
        await db.commit()

    r2 = await client.post(
        f"/api/v1/screenings/assignments/{assignment_id}/sessions",
        json={"respondentType": "PATIENT", "locale": "en", "acceptEmergencyDisclaimer": True},
        headers=headers,
    )
    assert r2.status_code == 409, r2.text
    assert r2.json()["error"]["code"] == "SCREENING_ASSIGNMENT_ATTEMPT_LIMIT_REACHED"


async def test_unauthorised_user_cannot_start_session_for_another_patient(client, session_factory):
    patient_id, _ = await _patient(session_factory)
    _, other_headers = await _patient(session_factory)
    definition = register_test_screening_definition()
    assignment_id = await make_screening_assignment(
        session_factory, patient_id=patient_id, template_version_id=definition.version_id
    )

    r = await client.post(
        f"/api/v1/screenings/assignments/{assignment_id}/sessions",
        json={"respondentType": "PATIENT", "locale": "en", "acceptEmergencyDisclaimer": True},
        headers=other_headers,
    )
    assert r.status_code == 403, r.text
    assert r.json()["error"]["code"] == "SCREENING_RESPONDENT_NOT_AUTHORISED"


async def test_expired_assignment_cannot_start_session(client, session_factory):
    patient_id, headers = await _patient(session_factory)
    definition = register_test_screening_definition()
    assignment_id = await make_screening_assignment(
        session_factory,
        patient_id=patient_id,
        template_version_id=definition.version_id,
        due_at=datetime.datetime.now(datetime.UTC) - datetime.timedelta(hours=1),
    )

    r = await client.post(
        f"/api/v1/screenings/assignments/{assignment_id}/sessions",
        json={"respondentType": "PATIENT", "locale": "en", "acceptEmergencyDisclaimer": True},
        headers=headers,
    )
    assert r.status_code == 409, r.text
    assert r.json()["error"]["code"] == "SCREENING_ASSIGNMENT_EXPIRED"


async def test_abandon_session(client, session_factory):
    patient_id, headers = await _patient(session_factory)
    definition = register_test_screening_definition()
    assignment_id = await make_screening_assignment(
        session_factory, patient_id=patient_id, template_version_id=definition.version_id
    )

    started = await client.post(
        f"/api/v1/screenings/assignments/{assignment_id}/sessions",
        json={"respondentType": "PATIENT", "locale": "en", "acceptEmergencyDisclaimer": True},
        headers=headers,
    )
    session_id = started.json()["data"]["sessionId"]

    r = await client.post(f"/api/v1/screenings/sessions/{session_id}/abandon", headers=headers)
    assert r.status_code == 200, r.text
    assert r.json()["data"]["status"] == "ABANDONED"


async def test_get_runtime_form_reflects_visibility(client, session_factory):
    patient_id, headers = await _patient(session_factory)
    definition = register_test_screening_definition()
    assignment_id = await make_screening_assignment(
        session_factory, patient_id=patient_id, template_version_id=definition.version_id
    )

    started = await client.post(
        f"/api/v1/screenings/assignments/{assignment_id}/sessions",
        json={"respondentType": "PATIENT", "locale": "en", "acceptEmergencyDisclaimer": True},
        headers=headers,
    )
    session_id = started.json()["data"]["sessionId"]

    r = await client.get(f"/api/v1/screenings/sessions/{session_id}/form", headers=headers)
    assert r.status_code == 200, r.text
    codes = {q["code"] for section in r.json()["data"]["sections"] for q in section["questions"]}
    # DETAILS is conditionally visible only once HAS_SYMPTOM=true — hidden by default.
    assert codes == {"HAS_SYMPTOM", "SEVERITY"}
