"""Answer validation and visibility tests (agent-2 spec sections 10, 25.3, 25.4)."""

from __future__ import annotations

import uuid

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
    return await start_test_screening_session(client, headers, assignment_id)


async def test_valid_yes_no_answer_updates_progress(client, session_factory):
    patient_id, headers = await _patient(session_factory)
    definition = register_test_screening_definition()
    session_id, version = await _start(client, session_factory, headers, patient_id, definition)

    r = await client.put(
        f"/api/v1/screenings/sessions/{session_id}/answers/HAS_SYMPTOM",
        json={"answer": False, "sessionVersion": version},
        headers=headers,
    )
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    assert data["saved"] is True
    assert data["warnings"] == []
    assert 0 < data["progressPercentage"] < 100


async def test_invalid_type_rejected(client, session_factory):
    patient_id, headers = await _patient(session_factory)
    definition = register_test_screening_definition()
    session_id, version = await _start(client, session_factory, headers, patient_id, definition)

    r = await client.put(
        f"/api/v1/screenings/sessions/{session_id}/answers/HAS_SYMPTOM",
        json={"answer": "not-a-bool", "sessionVersion": version},
        headers=headers,
    )
    assert r.status_code == 422, r.text
    assert r.json()["error"]["code"] == "SCREENING_ANSWER_INVALID"


async def test_unknown_option_rejected(client, session_factory):
    patient_id, headers = await _patient(session_factory)
    definition = register_test_screening_definition()
    session_id, version = await _start(client, session_factory, headers, patient_id, definition)

    r = await client.put(
        f"/api/v1/screenings/sessions/{session_id}/answers/SEVERITY",
        json={"answer": "NOT_AN_OPTION", "sessionVersion": version},
        headers=headers,
    )
    assert r.status_code == 422, r.text
    assert r.json()["error"]["code"] == "SCREENING_ANSWER_INVALID"


async def test_hidden_question_answer_rejected(client, session_factory):
    patient_id, headers = await _patient(session_factory)
    definition = register_test_screening_definition()
    session_id, version = await _start(client, session_factory, headers, patient_id, definition)

    # HAS_SYMPTOM has not been answered yet, so DETAILS is still hidden.
    r = await client.put(
        f"/api/v1/screenings/sessions/{session_id}/answers/DETAILS",
        json={"answer": "some text", "sessionVersion": version},
        headers=headers,
    )
    assert r.status_code == 409, r.text
    assert r.json()["error"]["code"] == "SCREENING_QUESTION_NOT_VISIBLE"


async def test_follow_up_question_becomes_visible(client, session_factory):
    patient_id, headers = await _patient(session_factory)
    definition = register_test_screening_definition()
    session_id, version = await _start(client, session_factory, headers, patient_id, definition)

    r = await client.put(
        f"/api/v1/screenings/sessions/{session_id}/answers/HAS_SYMPTOM",
        json={"answer": True, "sessionVersion": version},
        headers=headers,
    )
    assert r.status_code == 200, r.text

    form = await client.get(f"/api/v1/screenings/sessions/{session_id}/form", headers=headers)
    codes = {q["code"] for section in form.json()["data"]["sections"] for q in section["questions"]}
    assert "DETAILS" in codes


async def test_question_becomes_hidden_after_answer_change_excluded_from_completion(client, session_factory):
    patient_id, headers = await _patient(session_factory)
    definition = register_test_screening_definition()
    session_id, version = await _start(client, session_factory, headers, patient_id, definition)

    r1 = await client.put(
        f"/api/v1/screenings/sessions/{session_id}/answers/HAS_SYMPTOM",
        json={"answer": True, "sessionVersion": version},
        headers=headers,
    )
    version = r1.json()["data"]["sessionVersion"]
    r2 = await client.put(
        f"/api/v1/screenings/sessions/{session_id}/answers/SEVERITY",
        json={"answer": "MILD", "sessionVersion": version},
        headers=headers,
    )
    version = r2.json()["data"]["sessionVersion"]
    r3 = await client.put(
        f"/api/v1/screenings/sessions/{session_id}/answers/DETAILS",
        json={"answer": "some detail", "sessionVersion": version},
        headers=headers,
    )
    version = r3.json()["data"]["sessionVersion"]

    progress = await client.get(f"/api/v1/screenings/sessions/{session_id}/progress", headers=headers)
    assert progress.json()["data"]["readyToSubmit"] is True

    # Flip HAS_SYMPTOM to false -> DETAILS becomes hidden and is excluded
    # from completion even though it still has a stored answer.
    r4 = await client.put(
        f"/api/v1/screenings/sessions/{session_id}/answers/HAS_SYMPTOM",
        json={"answer": False, "sessionVersion": version},
        headers=headers,
    )
    assert r4.status_code == 200, r4.text

    progress2 = await client.get(f"/api/v1/screenings/sessions/{session_id}/progress", headers=headers)
    data = progress2.json()["data"]
    assert data["readyToSubmit"] is True
    assert data["visibleQuestionCount"] == 2  # HAS_SYMPTOM, SEVERITY only


async def test_batch_atomicity_rejects_whole_batch_on_one_invalid_answer(client, session_factory):
    patient_id, headers = await _patient(session_factory)
    definition = register_test_screening_definition()
    session_id, version = await _start(client, session_factory, headers, patient_id, definition)

    r = await client.put(
        f"/api/v1/screenings/sessions/{session_id}/answers",
        json={
            "answers": [
                {"questionCode": "HAS_SYMPTOM", "answer": True},
                {"questionCode": "SEVERITY", "answer": "INVALID_CODE"},
            ],
            "sessionVersion": version,
        },
        headers=headers,
    )
    assert r.status_code == 422, r.text

    progress = await client.get(f"/api/v1/screenings/sessions/{session_id}/progress", headers=headers)
    assert progress.json()["data"]["answeredVisibleQuestionCount"] == 0


async def test_optimistic_conflict_rejects_stale_session_version(client, session_factory):
    patient_id, headers = await _patient(session_factory)
    definition = register_test_screening_definition()
    session_id, _version = await _start(client, session_factory, headers, patient_id, definition)

    r = await client.put(
        f"/api/v1/screenings/sessions/{session_id}/answers/HAS_SYMPTOM",
        json={"answer": True, "sessionVersion": 9999},
        headers=headers,
    )
    assert r.status_code == 409, r.text
    assert r.json()["error"]["code"] == "SCREENING_SESSION_VERSION_CONFLICT"


async def test_delete_draft_answer_decreases_progress(client, session_factory):
    patient_id, headers = await _patient(session_factory)
    definition = register_test_screening_definition()
    session_id, version = await _start(client, session_factory, headers, patient_id, definition)

    r1 = await client.put(
        f"/api/v1/screenings/sessions/{session_id}/answers/HAS_SYMPTOM",
        json={"answer": False, "sessionVersion": version},
        headers=headers,
    )
    version = r1.json()["data"]["sessionVersion"]
    progress_after_answer = (
        await client.get(f"/api/v1/screenings/sessions/{session_id}/progress", headers=headers)
    ).json()["data"]
    assert progress_after_answer["answeredVisibleQuestionCount"] == 1

    r = await client.delete(
        f"/api/v1/screenings/sessions/{session_id}/answers/HAS_SYMPTOM?sessionVersion={version}", headers=headers
    )
    assert r.status_code == 200, r.text

    progress_after_delete = (
        await client.get(f"/api/v1/screenings/sessions/{session_id}/progress", headers=headers)
    ).json()["data"]
    assert progress_after_delete["answeredVisibleQuestionCount"] == 0


async def test_warning_range_returns_warning_but_saves(client, session_factory):
    from app.shared.screening_definitions.port import PublishedQuestion

    patient_id, headers = await _patient(session_factory)
    definition = register_test_screening_definition(
        questions=[
            PublishedQuestion(
                id=uuid.uuid4(),
                code="TEMPERATURE",
                question_type="TEMPERATURE",
                section_code="MAIN",
                prompt={"en": "Temperature"},
                required=False,
                display_order=1,
                answer_configuration={
                    "allowedUnits": ["CELSIUS"],
                    "hardMin": 30,
                    "hardMax": 45,
                    "warningMin": 35,
                    "warningMax": 39,
                },
            ),
        ],
        visibility_rules=[],
    )
    session_id, version = await _start(client, session_factory, headers, patient_id, definition)

    r = await client.put(
        f"/api/v1/screenings/sessions/{session_id}/answers/TEMPERATURE",
        json={"answer": {"value": 40.5, "unit": "CELSIUS"}, "sessionVersion": version},
        headers=headers,
    )
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    assert data["saved"] is True
    assert data["warnings"][0]["code"] == "VALUE_OUTSIDE_EXPECTED_RANGE"
