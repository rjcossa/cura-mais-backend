"""Integration tests for the Nutrition module (Iterations 1-2: engagement
lifecycle and care-team membership, assessment/facts, goals, measurements;
Iteration 3: advisory-target calculations and the recipe layer), against
real PostgreSQL per this repo's established testing convention — plus a
handful of pure unit tests of `domain/calculations.py` and
`domain/recipe_nutrients.py`, which take no session and no clock precisely
so they can be tested without one.
"""

from __future__ import annotations

import datetime
import uuid
from decimal import Decimal

import pytest
import sqlalchemy as sa
from sqlalchemy.exc import DBAPIError

from app.modules.nutrition.domain.models import NutritionAssessmentFact
from tests.conftest import (
    SCREENING_RUNTIME_PATIENT_PERMISSIONS,
    auth_header,
    make_provider,
    make_screening_assignment,
    make_user_with_role,
    register_test_screening_definition,
    start_test_screening_session,
    token_for,
)

NUTRITION_PROVIDER_PERMISSIONS = [
    "NUTRITION_ENGAGEMENT_CREATE",
    "NUTRITION_ENGAGEMENT_READ_SELF",
    "NUTRITION_ENGAGEMENT_UPDATE_SELF",
    "NUTRITION_ASSESSMENT_MANAGE_SELF",
    "NUTRITION_GOAL_MANAGE_SELF",
    "NUTRITION_MEASUREMENT_RECORD_SELF",
    "NUTRITION_CALCULATION_REVIEW_SELF",
    "NUTRITION_PLAN_CREATE_SELF",
    "NUTRITION_PLAN_UPDATE_DRAFT_SELF",
    "NUTRITION_PLAN_REVIEW_SELF",
    "NUTRITION_PLAN_PUBLISH_SELF",
    "NUTRITION_PLAN_WITHDRAW_SELF",
    "NUTRITION_PLAN_READ_SELF",
    # A nutritionist authoring plans needs recipes too — plan items bind to
    # published recipe versions, so the two capabilities travel together.
    "NUTRITION_RECIPE_MANAGE_SELF",
]
NUTRITION_PATIENT_PERMISSIONS = [
    "NUTRITION_ENGAGEMENT_READ_SELF",
    "NUTRITION_GOAL_READ_SELF",
    "NUTRITION_MEASUREMENT_SUBMIT_SELF",
    "NUTRITION_PLAN_READ_SELF",
]
NUTRITION_BACKOFFICE_PERMISSIONS = ["NUTRITION_ENGAGEMENT_SEARCH", "NUTRITION_ENGAGEMENT_READ"]


async def _nutritionist(session_factory, *, email: str) -> tuple[uuid.UUID, uuid.UUID, dict]:
    user_id = await make_user_with_role(session_factory, "NUTRITIONIST", email=email)
    provider_id = await make_provider(
        session_factory,
        user_id,
        provider_type="NUTRITIONIST",
        first_name="Nadia",
        last_name="Nutri",
        verification_status="VERIFIED",
        profile_status="ACTIVE",
    )
    token = await token_for(
        user_id, roles=["NUTRITIONIST"], permissions=NUTRITION_PROVIDER_PERMISSIONS, mfa_verified=True
    )
    return user_id, provider_id, auth_header(token)


async def _patient(session_factory, *, email: str) -> tuple[uuid.UUID, dict]:
    user_id = await make_user_with_role(session_factory, "PATIENT", email=email)
    token = await token_for(user_id, roles=["PATIENT"], permissions=NUTRITION_PATIENT_PERMISSIONS)
    return user_id, auth_header(token)


async def _back_office(session_factory, *, email: str) -> dict:
    user_id = await make_user_with_role(session_factory, "BACK_OFFICE_REVIEWER", email=email)
    token = await token_for(user_id, roles=["BACK_OFFICE_REVIEWER"], permissions=NUTRITION_BACKOFFICE_PERMISSIONS)
    return auth_header(token)


def _engagement_request(
    *, patient_id: uuid.UUID, nutritionist_id: uuid.UUID, purpose: str = "Sports nutrition support"
) -> dict:
    return {
        "patientId": str(patient_id),
        "primaryNutritionistId": str(nutritionist_id),
        "engagementType": "SPORTS_NUTRITION",
        "purpose": purpose,
        "consentReference": str(uuid.uuid4()),
    }


async def _create_engagement(
    client, headers: dict, *, patient_id: uuid.UUID, nutritionist_id: uuid.UUID, **kwargs
) -> dict:
    response = await client.post(
        "/api/v1/nutrition/engagements",
        json=_engagement_request(patient_id=patient_id, nutritionist_id=nutritionist_id, **kwargs),
        headers=headers,
    )
    assert response.status_code == 200, response.text
    return response.json()["data"]


async def test_create_engagement_happy_path(client, session_factory):
    _, provider_id, nutritionist_headers = await _nutritionist(session_factory, email="nutri1@example.com")
    patient_id, _ = await _patient(session_factory, email="patient1@example.com")

    data = await _create_engagement(client, nutritionist_headers, patient_id=patient_id, nutritionist_id=provider_id)

    assert data["status"] == "ACTIVE"
    assert data["patientId"] == str(patient_id)
    assert data["primaryNutritionistProviderId"] == str(provider_id)
    assert data["engagementNumber"].startswith("NUT-")
    # SQLAlchemy's `version_id_col` bumps the counter on the row's very
    # first flush (not just subsequent UPDATEs), so a freshly created row
    # is already at 1, not the column's DDL default of 0 — confirmed
    # against this same ORM/DB combination directly, not assumed.
    assert data["version"] == 1


async def test_patient_cannot_create_engagement(client, session_factory):
    _, provider_id, _ = await _nutritionist(session_factory, email="nutri2@example.com")
    patient_id, patient_headers = await _patient(session_factory, email="patient2@example.com")

    response = await client.post(
        "/api/v1/nutrition/engagements",
        json=_engagement_request(patient_id=patient_id, nutritionist_id=provider_id),
        headers=patient_headers,
    )
    assert response.status_code == 403


async def test_nutritionist_cannot_create_engagement_naming_another_nutritionist_as_primary(client, session_factory):
    _, provider_id_a, headers_a = await _nutritionist(session_factory, email="nutriA@example.com")
    _, provider_id_b, _headers_b = await _nutritionist(session_factory, email="nutriB@example.com")
    patient_id, _ = await _patient(session_factory, email="patient3@example.com")

    # nutritionist A calls the endpoint but names nutritionist B as primary.
    response = await client.post(
        "/api/v1/nutrition/engagements",
        json=_engagement_request(patient_id=patient_id, nutritionist_id=provider_id_b),
        headers=headers_a,
    )
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "NUTRITION_PROVIDER_NOT_AUTHORISED"


async def test_unverified_nutritionist_cannot_create_engagement(client, session_factory):
    user_id = await make_user_with_role(session_factory, "NUTRITIONIST", email="unverified@example.com")
    provider_id = await make_provider(
        session_factory,
        user_id,
        provider_type="NUTRITIONIST",
        verification_status="NOT_VERIFIED",
        profile_status="ACTIVE",
    )
    token = await token_for(user_id, roles=["NUTRITIONIST"], permissions=NUTRITION_PROVIDER_PERMISSIONS)
    headers = auth_header(token)
    patient_id, _ = await _patient(session_factory, email="patient4@example.com")

    response = await client.post(
        "/api/v1/nutrition/engagements",
        json=_engagement_request(patient_id=patient_id, nutritionist_id=provider_id),
        headers=headers,
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "NUTRITION_PROVIDER_NOT_VERIFIED"


async def test_dependant_engagement_rejected(client, session_factory):
    _, provider_id, headers = await _nutritionist(session_factory, email="nutri5@example.com")
    patient_id, _ = await _patient(session_factory, email="patient5@example.com")

    body = _engagement_request(patient_id=patient_id, nutritionist_id=provider_id)
    body["dependantId"] = str(uuid.uuid4())
    response = await client.post("/api/v1/nutrition/engagements", json=body, headers=headers)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "NUTRITION_GUARDIAN_AUTHORITY_REQUIRED"


async def test_duplicate_open_engagement_rejected(client, session_factory):
    _, provider_id, headers = await _nutritionist(session_factory, email="nutri6@example.com")
    patient_id, _ = await _patient(session_factory, email="patient6@example.com")

    await _create_engagement(
        client, headers, patient_id=patient_id, nutritionist_id=provider_id, purpose="Same purpose"
    )
    response = await client.post(
        "/api/v1/nutrition/engagements",
        json=_engagement_request(patient_id=patient_id, nutritionist_id=provider_id, purpose="Same purpose"),
        headers=headers,
    )
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "NUTRITION_ENGAGEMENT_ALREADY_EXISTS"


async def test_cross_patient_bola_on_get_engagement(client, session_factory):
    _, provider_id, nutritionist_headers = await _nutritionist(session_factory, email="nutri7@example.com")
    patient_id, _ = await _patient(session_factory, email="patient7@example.com")
    _, other_patient_headers = await _patient(session_factory, email="other-patient7@example.com")

    engagement = await _create_engagement(
        client, nutritionist_headers, patient_id=patient_id, nutritionist_id=provider_id
    )

    response = await client.get(f"/api/v1/nutrition/me/engagements/{engagement['id']}", headers=other_patient_headers)
    assert response.status_code == 404


async def test_cross_nutritionist_bola_on_pause(client, session_factory):
    """An unrelated nutritionist (no membership on this engagement at all)
    gets 404, not 403 — the route resolves the engagement through the
    same read-access-checked getter used for `If-Match` fallback before
    ever reaching the write-only primary-nutritionist check, so a totally
    unrelated caller can't even confirm the engagement exists (spec
    section 26: "Use 404 for inaccessible resources to avoid subject
    enumeration"). A related-but-unauthorised caller (e.g. a supervising
    member) would instead see a 403 from the primary-nutritionist check
    inside `pause_engagement` itself — not exercised here.
    """
    _, provider_id, nutritionist_headers = await _nutritionist(session_factory, email="nutri8@example.com")
    _, _other_provider_id, other_nutritionist_headers = await _nutritionist(
        session_factory, email="nutri8b@example.com"
    )
    patient_id, _ = await _patient(session_factory, email="patient8@example.com")

    engagement = await _create_engagement(
        client, nutritionist_headers, patient_id=patient_id, nutritionist_id=provider_id
    )

    response = await client.post(
        f"/api/v1/nutrition/engagements/{engagement['id']}/pause", json={}, headers=other_nutritionist_headers
    )
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "NUTRITION_ENGAGEMENT_NOT_FOUND"


async def test_engagement_pause_complete_lifecycle(client, session_factory):
    _, provider_id, headers = await _nutritionist(session_factory, email="nutri9@example.com")
    patient_id, _ = await _patient(session_factory, email="patient9@example.com")
    engagement = await _create_engagement(client, headers, patient_id=patient_id, nutritionist_id=provider_id)
    engagement_id = engagement["id"]

    pause_response = await client.post(
        f"/api/v1/nutrition/engagements/{engagement_id}/pause",
        json={"reason": "Patient travelling"},
        headers={**headers, "If-Match": f'"{engagement["version"]}"'},
    )
    assert pause_response.status_code == 200, pause_response.text
    paused = pause_response.json()["data"]
    assert paused["status"] == "PAUSED"
    assert paused["version"] == engagement["version"] + 1

    complete_response = await client.post(
        f"/api/v1/nutrition/engagements/{engagement_id}/complete",
        json={"summary": "Programme complete, goals achieved."},
        headers={**headers, "If-Match": f'"{paused["version"]}"'},
    )
    assert complete_response.status_code == 200, complete_response.text
    assert complete_response.json()["data"]["status"] == "COMPLETED"

    # A completed engagement can't be paused again.
    reopen_response = await client.post(
        f"/api/v1/nutrition/engagements/{engagement_id}/pause", json={}, headers=headers
    )
    assert reopen_response.status_code == 409
    assert reopen_response.json()["error"]["code"] == "NUTRITION_ENGAGEMENT_STATE_INVALID"


async def test_stale_if_match_returns_version_conflict(client, session_factory):
    _, provider_id, headers = await _nutritionist(session_factory, email="nutri10@example.com")
    patient_id, _ = await _patient(session_factory, email="patient10@example.com")
    engagement = await _create_engagement(client, headers, patient_id=patient_id, nutritionist_id=provider_id)

    response = await client.post(
        f"/api/v1/nutrition/engagements/{engagement['id']}/pause",
        json={},
        headers={**headers, "If-Match": '"99"'},
    )
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "NUTRITION_ENGAGEMENT_VERSION_CONFLICT"


async def test_assessment_fact_and_completion_flow(client, session_factory):
    _, provider_id, headers = await _nutritionist(session_factory, email="nutri11@example.com")
    patient_id, _ = await _patient(session_factory, email="patient11@example.com")
    engagement = await _create_engagement(client, headers, patient_id=patient_id, nutritionist_id=provider_id)

    create_resp = await client.post(
        f"/api/v1/nutrition/engagements/{engagement['id']}/assessments",
        json={"assessmentType": "INITIAL_INTAKE"},
        headers=headers,
    )
    assert create_resp.status_code == 200, create_resp.text
    assessment = create_resp.json()["data"]
    assert assessment["status"] == "DRAFT"

    fact_resp = await client.put(
        f"/api/v1/nutrition/assessments/{assessment['id']}/facts/PEANUT",
        json={
            "category": "FOOD_ALLERGY",
            "value": {"allergenCode": "PEANUT", "severity": "SEVERE"},
            "sourceType": "MEDICAL_RECORD",
            "verificationStatus": "CLINICALLY_VERIFIED",
            "safetyCritical": True,
        },
        headers=headers,
    )
    assert fact_resp.status_code == 200, fact_resp.text
    fact = fact_resp.json()["data"]
    assert fact["code"] == "PEANUT"
    assert fact["valueType"] == "OBJECT"
    assert fact["safetyCritical"] is True

    # Assessment should now be IN_PROGRESS after the first fact write.
    get_resp = await client.get(f"/api/v1/nutrition/assessments/{assessment['id']}", headers=headers)
    assert get_resp.status_code == 200
    detail = get_resp.json()["data"]
    assert detail["status"] == "IN_PROGRESS"
    assert len(detail["facts"]) == 1

    # Upserting the same category/code again updates in place, not duplicates.
    fact_resp2 = await client.put(
        f"/api/v1/nutrition/assessments/{assessment['id']}/facts/PEANUT",
        json={"category": "FOOD_ALLERGY", "value": {"allergenCode": "PEANUT", "severity": "MODERATE"}},
        headers=headers,
    )
    assert fact_resp2.status_code == 200
    facts_resp = await client.get(f"/api/v1/nutrition/assessments/{assessment['id']}/facts", headers=headers)
    assert len(facts_resp.json()["data"]["items"]) == 1

    # Completion without attestation is rejected.
    incomplete_resp = await client.post(
        f"/api/v1/nutrition/assessments/{assessment['id']}/complete",
        json={"attestationAccepted": False},
        headers=headers,
    )
    assert incomplete_resp.status_code == 422
    assert incomplete_resp.json()["error"]["code"] == "NUTRITION_ASSESSMENT_ATTESTATION_REQUIRED"

    # `detail["version"]`, not the stale `assessment["version"]` captured
    # at creation — the DRAFT -> IN_PROGRESS transition on the first fact
    # write already bumped the assessment's own version once.
    complete_resp = await client.post(
        f"/api/v1/nutrition/assessments/{assessment['id']}/complete",
        json={"professionalSummary": "Peanut allergy confirmed.", "attestationAccepted": True},
        headers={**headers, "If-Match": f'"{detail["version"]}"'},
    )
    assert complete_resp.status_code == 200, complete_resp.text
    assert complete_resp.json()["data"]["status"] == "COMPLETED"

    # Facts are now immutable.
    blocked_resp = await client.put(
        f"/api/v1/nutrition/assessments/{assessment['id']}/facts/PEANUT",
        json={"category": "FOOD_ALLERGY", "value": {"allergenCode": "PEANUT", "severity": "MILD"}},
        headers=headers,
    )
    assert blocked_resp.status_code == 409
    assert blocked_resp.json()["error"]["code"] == "NUTRITION_ASSESSMENT_IMMUTABLE"


async def test_completed_assessment_fact_immutable_at_db_level(client, session_factory):
    """`test_assessment_fact_and_completion_flow` already proves the
    application-level `_MUTABLE_ASSESSMENT_STATUSES` check blocks a fact
    write through the API once the assessment is `COMPLETED`. This test
    proves the *DB trigger*
    (`trg_nutrition_assessment_facts_immutable_when_completed`) is the one
    actually holding the line, by going around the service layer entirely
    and issuing a raw UPDATE/DELETE straight at the row.
    """
    _, provider_id, headers = await _nutritionist(session_factory, email="nutri_trigger@example.com")
    patient_id, _ = await _patient(session_factory, email="patient_trigger@example.com")
    engagement = await _create_engagement(client, headers, patient_id=patient_id, nutritionist_id=provider_id)

    create_resp = await client.post(
        f"/api/v1/nutrition/engagements/{engagement['id']}/assessments",
        json={"assessmentType": "INITIAL_INTAKE"},
        headers=headers,
    )
    assessment_id = create_resp.json()["data"]["id"]

    fact_resp = await client.put(
        f"/api/v1/nutrition/assessments/{assessment_id}/facts/EGG",
        json={
            "category": "FOOD_ALLERGY",
            "value": {"allergenCode": "EGG", "severity": "MILD"},
        },
        headers=headers,
    )
    assert fact_resp.status_code == 200, fact_resp.text
    fact_id = uuid.UUID(fact_resp.json()["data"]["id"])

    detail = (await client.get(f"/api/v1/nutrition/assessments/{assessment_id}", headers=headers)).json()["data"]
    complete_resp = await client.post(
        f"/api/v1/nutrition/assessments/{assessment_id}/complete",
        json={"attestationAccepted": True},
        headers={**headers, "If-Match": f'"{detail["version"]}"'},
    )
    assert complete_resp.status_code == 200, complete_resp.text

    async with session_factory() as session:
        with pytest.raises(DBAPIError, match="Cannot modify facts of a completed nutrition assessment"):
            await session.execute(
                sa.update(NutritionAssessmentFact)
                .where(NutritionAssessmentFact.id == fact_id)
                .values(value_json={"allergenCode": "EGG", "severity": "SEVERE"})
            )
        await session.rollback()

        with pytest.raises(DBAPIError, match="Cannot modify facts of a completed nutrition assessment"):
            await session.execute(sa.delete(NutritionAssessmentFact).where(NutritionAssessmentFact.id == fact_id))
        await session.rollback()

    async with session_factory() as session:
        still_there = (
            await session.execute(sa.select(NutritionAssessmentFact).where(NutritionAssessmentFact.id == fact_id))
        ).scalar_one()
        assert still_there.value_json == {"allergenCode": "EGG", "severity": "MILD"}


async def test_assessment_screening_response_validated_against_screening_runtime(client, session_factory):
    """`screeningResponseId` (Nutrition spec 12.1) is validated for
    existence and patient ownership against the real `screening_runtime`
    module (`ScreeningAdapter`) at assessment creation, not accepted as a
    bare unchecked UUID.
    """
    _, provider_id, headers = await _nutritionist(session_factory, email="nutri_screen@example.com")
    patient_id, _ = await _patient(session_factory, email="patient_screen@example.com")
    engagement = await _create_engagement(client, headers, patient_id=patient_id, nutritionist_id=provider_id)

    definition = register_test_screening_definition(template_code="NUTRITION_TEST_SCREENING")
    screening_headers = auth_header(
        await token_for(patient_id, roles=["PATIENT"], permissions=SCREENING_RUNTIME_PATIENT_PERMISSIONS)
    )
    assignment_id = await make_screening_assignment(
        session_factory, patient_id=patient_id, template_version_id=definition.version_id
    )
    session_id, version = await start_test_screening_session(client, screening_headers, assignment_id)
    r1 = await client.put(
        f"/api/v1/screenings/sessions/{session_id}/answers/HAS_SYMPTOM",
        json={"answer": False, "sessionVersion": version},
        headers=screening_headers,
    )
    version = r1.json()["data"]["sessionVersion"]
    r2 = await client.put(
        f"/api/v1/screenings/sessions/{session_id}/answers/SEVERITY",
        json={"answer": "MILD", "sessionVersion": version},
        headers=screening_headers,
    )
    version = r2.json()["data"]["sessionVersion"]
    submit_resp = await client.post(
        f"/api/v1/screenings/sessions/{session_id}/submit",
        json={"confirmAccuracy": True, "confirmNoEmergencyReliance": True, "sessionVersion": version},
        headers=screening_headers,
    )
    assert submit_resp.status_code == 200, submit_resp.text
    screening_response_id = submit_resp.json()["data"]["responseSnapshotId"]

    ok_resp = await client.post(
        f"/api/v1/nutrition/engagements/{engagement['id']}/assessments",
        json={"assessmentType": "INITIAL_INTAKE", "screeningResponseId": screening_response_id},
        headers=headers,
    )
    assert ok_resp.status_code == 200, ok_resp.text
    assert ok_resp.json()["data"]["screeningResponseId"] == screening_response_id

    not_found_resp = await client.post(
        f"/api/v1/nutrition/engagements/{engagement['id']}/assessments",
        json={"assessmentType": "INITIAL_INTAKE", "screeningResponseId": str(uuid.uuid4())},
        headers=headers,
    )
    assert not_found_resp.status_code == 404
    assert not_found_resp.json()["error"]["code"] == "NUTRITION_SCREENING_RESPONSE_NOT_FOUND"

    other_patient_id, _ = await _patient(session_factory, email="patient_screen_other@example.com")
    other_engagement = await _create_engagement(
        client, headers, patient_id=other_patient_id, nutritionist_id=provider_id
    )
    mismatch_resp = await client.post(
        f"/api/v1/nutrition/engagements/{other_engagement['id']}/assessments",
        json={"assessmentType": "INITIAL_INTAKE", "screeningResponseId": screening_response_id},
        headers=headers,
    )
    assert mismatch_resp.status_code == 422
    assert mismatch_resp.json()["error"]["code"] == "NUTRITION_SCREENING_RESPONSE_PATIENT_MISMATCH"


async def test_goal_lifecycle_and_status_transitions(client, session_factory):
    _, provider_id, headers = await _nutritionist(session_factory, email="nutri12@example.com")
    patient_id, patient_headers = await _patient(session_factory, email="patient12@example.com")
    engagement = await _create_engagement(client, headers, patient_id=patient_id, nutritionist_id=provider_id)

    create_resp = await client.post(
        f"/api/v1/nutrition/engagements/{engagement['id']}/goals",
        json={
            "goalType": "PERFORMANCE",
            "title": "Improve recovery",
            "target": {"minimum": 7, "preferred": 8, "maximum": 9, "unit": "SCORE_1_10"},
            "priority": 1,
            "patientAgreed": True,
        },
        headers=headers,
    )
    assert create_resp.status_code == 200, create_resp.text
    goal = create_resp.json()["data"]
    assert goal["status"] == "ACTIVE"
    assert goal["patientAgreed"] is True

    # Illegal transition (ACTIVE -> DRAFT) is rejected.
    bad_transition = await client.post(
        f"/api/v1/nutrition/goals/{goal['id']}/status",
        json={"targetStatus": "DRAFT"},
        headers={**headers, "If-Match": f'"{goal["version"]}"'},
    )
    assert bad_transition.status_code == 409
    assert bad_transition.json()["error"]["code"] == "NUTRITION_GOAL_STATE_INVALID"

    pause_resp = await client.post(
        f"/api/v1/nutrition/goals/{goal['id']}/status",
        json={"targetStatus": "PAUSED", "reason": "Injury"},
        headers={**headers, "If-Match": f'"{goal["version"]}"'},
    )
    assert pause_resp.status_code == 200, pause_resp.text
    assert pause_resp.json()["data"]["status"] == "PAUSED"

    # Patient can read (but not create) goals.
    patient_list = await client.get(
        f"/api/v1/nutrition/me/engagements/{engagement['id']}/goals", headers=patient_headers
    )
    assert patient_list.status_code == 200
    assert len(patient_list.json()["data"]["items"]) == 1

    patient_create = await client.post(
        f"/api/v1/nutrition/engagements/{engagement['id']}/goals",
        json={"goalType": "GENERAL_WELLNESS", "title": "Should fail"},
        headers=patient_headers,
    )
    assert patient_create.status_code == 403


async def test_measurement_recording_with_unit_conversion_and_patient_submission(client, session_factory):
    _, provider_id, headers = await _nutritionist(session_factory, email="nutri13@example.com")
    patient_id, patient_headers = await _patient(session_factory, email="patient13@example.com")
    engagement = await _create_engagement(client, headers, patient_id=patient_id, nutritionist_id=provider_id)

    record_resp = await client.post(
        f"/api/v1/nutrition/engagements/{engagement['id']}/measurements",
        json={
            "measurementType": "WEIGHT",
            "value": "154",
            "unit": "lb",
            "measuredAt": datetime.datetime.now(datetime.UTC).isoformat(),
        },
        headers=headers,
    )
    assert record_resp.status_code == 200, record_resp.text
    measurement = record_resp.json()["data"]
    assert measurement["originalUnitCode"] == "lb"
    assert measurement["canonicalUnitCode"] == "kg"
    assert abs(float(measurement["canonicalValue"]) - 69.85) < 0.5
    assert measurement["sourceType"] == "NUTRITIONIST_MEASURED"
    assert measurement["verificationStatus"] == "VERIFIED"

    incompatible_resp = await client.post(
        f"/api/v1/nutrition/engagements/{engagement['id']}/measurements",
        json={
            "measurementType": "WEIGHT",
            "value": "70",
            "unit": "stone",
            "measuredAt": datetime.datetime.now(datetime.UTC).isoformat(),
        },
        headers=headers,
    )
    assert incompatible_resp.status_code == 422
    assert incompatible_resp.json()["error"]["code"] == "NUTRITION_MEASUREMENT_UNIT_INCOMPATIBLE"

    submit_resp = await client.post(
        f"/api/v1/nutrition/me/engagements/{engagement['id']}/measurements",
        json={
            "measurementType": "WEIGHT",
            "value": "70",
            "unit": "kg",
            "measuredAt": datetime.datetime.now(datetime.UTC).isoformat(),
        },
        headers=patient_headers,
    )
    assert submit_resp.status_code == 200, submit_resp.text
    submitted = submit_resp.json()["data"]
    assert submitted["sourceType"] == "CLIENT_REPORTED"
    assert submitted["verificationStatus"] == "UNVERIFIED"

    list_resp = await client.get(f"/api/v1/nutrition/engagements/{engagement['id']}/measurements", headers=headers)
    assert list_resp.status_code == 200
    assert len(list_resp.json()["data"]["items"]) == 2


async def test_care_team_member_addition(client, session_factory):
    _, provider_id, headers = await _nutritionist(session_factory, email="nutri14@example.com")
    _, supervising_provider_id, _ = await _nutritionist(session_factory, email="nutri14b@example.com")
    patient_id, _ = await _patient(session_factory, email="patient14@example.com")
    engagement = await _create_engagement(client, headers, patient_id=patient_id, nutritionist_id=provider_id)

    add_resp = await client.post(
        f"/api/v1/nutrition/engagements/{engagement['id']}/members",
        json={"providerId": str(supervising_provider_id), "role": "SUPERVISING_NUTRITIONIST"},
        headers=headers,
    )
    assert add_resp.status_code == 200, add_resp.text
    member = add_resp.json()["data"]
    assert member["roleCode"] == "SUPERVISING_NUTRITIONIST"
    assert member["status"] == "ACTIVE"

    get_resp = await client.get(f"/api/v1/nutrition/engagements/{engagement['id']}", headers=headers)
    assert get_resp.status_code == 200
    members = get_resp.json()["data"]["members"]
    assert len(members) == 2  # primary nutritionist + supervising nutritionist


async def test_back_office_search_and_detail(client, session_factory):
    _, provider_id, headers = await _nutritionist(session_factory, email="nutri15@example.com")
    patient_id, _ = await _patient(session_factory, email="patient15@example.com")
    engagement = await _create_engagement(client, headers, patient_id=patient_id, nutritionist_id=provider_id)
    backoffice_headers = await _back_office(session_factory, email="reviewer15@example.com")

    search_resp = await client.get(
        "/api/v1/back-office/nutrition/engagements", params={"patientId": str(patient_id)}, headers=backoffice_headers
    )
    assert search_resp.status_code == 200, search_resp.text
    assert search_resp.json()["data"]["meta"]["total"] == 1

    detail_resp = await client.get(
        f"/api/v1/back-office/nutrition/engagements/{engagement['id']}", headers=backoffice_headers
    )
    assert detail_resp.status_code == 200
    assert detail_resp.json()["data"]["id"] == engagement["id"]


async def test_idempotent_engagement_creation(client, session_factory):
    _, provider_id, headers = await _nutritionist(session_factory, email="nutri16@example.com")
    patient_id, _ = await _patient(session_factory, email="patient16@example.com")
    idempotency_key = str(uuid.uuid4())
    body = _engagement_request(patient_id=patient_id, nutritionist_id=provider_id)

    first = await client.post(
        "/api/v1/nutrition/engagements", json=body, headers={**headers, "Idempotency-Key": idempotency_key}
    )
    assert first.status_code == 200
    second = await client.post(
        "/api/v1/nutrition/engagements", json=body, headers={**headers, "Idempotency-Key": idempotency_key}
    )
    assert second.status_code == 200
    assert first.json()["data"]["id"] == second.json()["data"]["id"]


# --- Iteration 3: calculation engine -----------------------------------------


async def _record_measurement(client, headers, engagement_id, *, measurement_type: str, value: str, unit: str) -> dict:
    response = await client.post(
        f"/api/v1/nutrition/engagements/{engagement_id}/measurements",
        json={
            "measurementType": measurement_type,
            "value": value,
            "unit": unit,
            "measuredAt": datetime.datetime.now(datetime.UTC).isoformat(),
        },
        headers=headers,
    )
    assert response.status_code == 200, response.text
    return response.json()["data"]


async def _calculate(client, headers, engagement_id, **body) -> dict:
    response = await client.post(
        f"/api/v1/nutrition/engagements/{engagement_id}/calculations", json=body, headers=headers
    )
    assert response.status_code == 200, response.text
    return response.json()["data"]


def test_calculation_formulas_match_fixed_reference_fixtures():
    """Spec 31.8 asks for "approved fixed reference fixtures for every
    supported BMR/RMR formula". Pure-function assertions, no database — the
    whole reason `domain/calculations.py` takes no session.
    """
    from decimal import Decimal

    from app.modules.nutrition.domain import calculations
    from app.modules.nutrition.domain.calculations import CalculationInputs

    # 80 kg, 180 cm -> 80 / 1.8^2 = 24.69 -> 24.7 at one decimal place.
    bmi = calculations.evaluate("BMI", CalculationInputs(weight_kg=Decimal("80"), height_cm=Decimal("180")))
    assert bmi.status == "COMPLETED"
    assert bmi.final_value == Decimal("24.7")
    assert bmi.unit_code == "kg/m2"
    assert bmi.result_snapshot()["derived"] is True
    assert bmi.result_snapshot()["diagnostic"] is False

    # Mifflin-St Jeor, male: 10*80 + 6.25*180 - 5*30 + 5 = 800 + 1125 - 150 + 5.
    male = CalculationInputs(
        weight_kg=Decimal("80"), height_cm=Decimal("180"), age_years=Decimal("30"), biological_sex="MALE"
    )
    mifflin = calculations.evaluate("BMR_MIFFLIN_ST_JEOR", male)
    assert mifflin.final_value == Decimal("1780")

    # Same body, female: ... - 161 instead of + 5, a 166 kcal difference.
    female = CalculationInputs(
        weight_kg=Decimal("80"), height_cm=Decimal("180"), age_years=Decimal("30"), biological_sex="FEMALE"
    )
    assert calculations.evaluate("BMR_MIFFLIN_ST_JEOR", female).final_value == Decimal("1614")

    # Harris-Benedict (Roza & Shizgal revision), male:
    # 88.362 + 13.397*80 + 4.799*180 - 5.677*30 = 88.362 + 1071.76 + 863.82 - 170.31
    assert calculations.evaluate("BMR_HARRIS_BENEDICT", male).final_value == Decimal("1854")

    # Katch-McArdle: 370 + 21.6 * 64 = 1752. Sex-independent by design.
    katch = calculations.evaluate("BMR_KATCH_MCARDLE", CalculationInputs(lean_mass_kg=Decimal("64")))
    assert katch.final_value == Decimal("1752")

    # TDEE: 1780 * 1.65 = 2937.
    tdee = calculations.evaluate("TDEE", CalculationInputs(bmr_kcal=Decimal("1780"), activity_factor=Decimal("1.65")))
    assert tdee.final_value == Decimal("2937")

    # Goal adjustment applied exactly once (spec 31.8).
    energy = calculations.evaluate(
        "ENERGY_TARGET",
        CalculationInputs(tdee_kcal=Decimal("2937"), goal_energy_adjustment_kcal=Decimal("-500")),
    )
    assert energy.final_value == Decimal("2437")

    # Fat from the energy remainder, so the macros reconcile exactly.
    protein = calculations.evaluate(
        "PROTEIN_TARGET", CalculationInputs(grams_per_kg=Decimal("1.8"), weight_kg=Decimal("80"))
    )
    assert protein.final_value == Decimal("144.0")
    carbohydrate = calculations.evaluate(
        "CARBOHYDRATE_TARGET", CalculationInputs(grams_per_kg=Decimal("4"), weight_kg=Decimal("80"))
    )
    assert carbohydrate.final_value == Decimal("320.0")
    fat = calculations.evaluate(
        "FAT_TARGET",
        CalculationInputs(
            energy_target_kcal=Decimal("2437"), protein_g=Decimal("144.0"), carbohydrate_g=Decimal("320.0")
        ),
    )
    # (2437 - 576 - 1280) / 9 = 64.55...
    assert fat.final_value == Decimal("64.6")
    residual = calculations.macro_energy_residual(
        energy_target_kcal=Decimal("2437"),
        protein_g=Decimal("144.0"),
        carbohydrate_g=Decimal("320.0"),
        fat_g=Decimal("64.6"),
    )
    assert abs(residual) <= calculations.MACRO_ENERGY_TOLERANCE_KCAL


def test_calculation_missing_input_is_not_calculable_never_zero():
    """Spec 21.6/31.8: "Missing input is NOT_CALCULABLE, never zero.\""""
    from decimal import Decimal

    from app.modules.nutrition.domain import calculations
    from app.modules.nutrition.domain.calculations import CalculationInputs

    outcome = calculations.evaluate("BMI", CalculationInputs(weight_kg=Decimal("80")))
    assert outcome.status == "NOT_CALCULABLE"
    assert outcome.final_value is None  # crucially not Decimal("0")
    assert outcome.missing_inputs == ["height_cm"]

    # An unknown sex routes to the configured sex-independent alternative
    # rather than guessing (spec 31.8).
    unknown_sex = calculations.evaluate(
        "BMR_MIFFLIN_ST_JEOR",
        CalculationInputs(weight_kg=Decimal("80"), height_cm=Decimal("180"), age_years=Decimal("30")),
    )
    assert unknown_sex.status == "NOT_CALCULABLE"
    assert "biological_sex" in unknown_sex.missing_inputs
    assert unknown_sex.warnings[0]["alternativeFormulaCode"] == "BMR_KATCH_MCARDLE"


def test_calculation_safety_clamp_retains_raw_and_final():
    """Spec 21.6: "Store raw and final values when a safety clamp is
    applied." An aggressive deficit is the case that matters (21.7).
    """
    from decimal import Decimal

    from app.modules.nutrition.domain import calculations
    from app.modules.nutrition.domain.calculations import CalculationInputs

    outcome = calculations.evaluate(
        "ENERGY_TARGET",
        CalculationInputs(tdee_kcal=Decimal("1800"), goal_energy_adjustment_kcal=Decimal("-1200")),
    )
    assert outcome.status == "COMPLETED"
    assert outcome.safety_clamped is True
    assert outcome.raw_value == Decimal("600")  # what the formula said
    assert outcome.final_value == Decimal("1200")  # what is safe to act on
    assert outcome.warnings[0]["code"] == "NUTRITION_ENERGY_TARGET_BELOW_SAFE_FLOOR"

    # A zero height would divide by zero — must be a FAILED outcome, never an
    # unhandled error or a NaN (spec 31.8).
    zero_height = calculations.evaluate("BMI", CalculationInputs(weight_kg=Decimal("80"), height_cm=Decimal("0")))
    assert zero_height.status == "FAILED"
    assert zero_height.final_value is None


async def test_calculation_chain_from_real_measurements_to_macro_targets(client, session_factory):
    """The full Iteration 3 path: real measurements -> BMR -> TDEE ->
    energy target -> macro targets, each step reading the previous record.
    """
    from decimal import Decimal

    _, provider_id, headers = await _nutritionist(session_factory, email="nutricalc1@example.com")
    patient_id, _ = await _patient(session_factory, email="patientcalc1@example.com")
    engagement = await _create_engagement(client, headers, patient_id=patient_id, nutritionist_id=provider_id)
    engagement_id = engagement["id"]

    weight = await _record_measurement(client, headers, engagement_id, measurement_type="WEIGHT", value="80", unit="kg")
    await _record_measurement(client, headers, engagement_id, measurement_type="HEIGHT", value="180", unit="cm")

    bmi = await _calculate(client, headers, engagement_id, calculationType="BMI")
    assert bmi["calculationStatus"] == "COMPLETED"
    assert Decimal(str(bmi["finalResultValue"])) == Decimal("24.700000")
    assert bmi["reviewStatus"] == "NOT_REQUIRED"
    # The measurement rows that fed it are recorded, per spec 31.8.
    assert bmi["inputSnapshot"]["_measurementRefs"]["weight_kg"] == weight["id"]
    assert bmi["inputHash"]

    bmr = await _calculate(
        client,
        headers,
        engagement_id,
        calculationType="BMR",
        method="MIFFLIN_ST_JEOR",  # the spec 13.7 example's short form
        ageYears="30",
        biologicalSex="MALE",
    )
    assert bmr["formulaCode"] == "BMR_MIFFLIN_ST_JEOR"
    assert Decimal(str(bmr["finalResultValue"])) == Decimal("1780")

    tdee = await _calculate(client, headers, engagement_id, calculationType="TDEE", activityFactor="1.65")
    assert Decimal(str(tdee["finalResultValue"])) == Decimal("2937")
    # Chained off the stored BMR record, not a recomputation.
    assert tdee["inputSnapshot"]["_measurementRefs"]["bmr_kcal"] == bmr["id"]

    energy = await _calculate(
        client, headers, engagement_id, calculationType="ENERGY_TARGET", goalEnergyAdjustmentKcal="-500"
    )
    assert Decimal(str(energy["finalResultValue"])) == Decimal("2437")

    await _calculate(client, headers, engagement_id, calculationType="PROTEIN_TARGET", gramsPerKg="1.8")
    await _calculate(client, headers, engagement_id, calculationType="CARBOHYDRATE_TARGET", gramsPerKg="4")
    fat = await _calculate(client, headers, engagement_id, calculationType="FAT_TARGET")
    assert Decimal(str(fat["finalResultValue"])) == Decimal("64.600000")

    hydration = await _calculate(
        client, headers, engagement_id, calculationType="HYDRATION_TARGET", millilitresPerKg="35"
    )
    assert Decimal(str(hydration["finalResultValue"])) == Decimal("2800")

    reconciliation = await client.get(
        f"/api/v1/nutrition/engagements/{engagement_id}/calculations/macro-reconciliation", headers=headers
    )
    assert reconciliation.status_code == 200, reconciliation.text
    assert reconciliation.json()["data"]["withinTolerance"] is True

    listed = await client.get(f"/api/v1/nutrition/engagements/{engagement_id}/calculations", headers=headers)
    assert listed.status_code == 200
    # BMI, BMR, TDEE, ENERGY_TARGET, PROTEIN, CARBOHYDRATE, FAT, HYDRATION.
    assert len(listed.json()["data"]["items"]) == 8

    filtered = await client.get(
        f"/api/v1/nutrition/engagements/{engagement_id}/calculations?calculationType=TDEE", headers=headers
    )
    assert [r["calculationType"] for r in filtered.json()["data"]["items"]] == ["TDEE"]


async def test_calculation_without_measurements_is_stored_as_not_calculable(client, session_factory):
    _, provider_id, headers = await _nutritionist(session_factory, email="nutricalc2@example.com")
    patient_id, _ = await _patient(session_factory, email="patientcalc2@example.com")
    engagement = await _create_engagement(client, headers, patient_id=patient_id, nutritionist_id=provider_id)

    # No measurements recorded at all: a stored record, not a 4xx — the
    # attempt itself is auditable, and the record names what was missing.
    record = await _calculate(client, headers, engagement["id"], calculationType="BMI")
    assert record["calculationStatus"] == "NOT_CALCULABLE"
    assert record["finalResultValue"] is None
    assert record["reviewStatus"] == "PENDING"
    assert set(record["resultSnapshot"]["missingInputs"]) == {"weight_kg", "height_cm"}


async def test_calculation_rejects_unapproved_and_mismatched_formulas(client, session_factory):
    _, provider_id, headers = await _nutritionist(session_factory, email="nutricalc3@example.com")
    patient_id, _ = await _patient(session_factory, email="patientcalc3@example.com")
    engagement = await _create_engagement(client, headers, patient_id=patient_id, nutritionist_id=provider_id)
    engagement_id = engagement["id"]

    # Spec 21.6: formula choice is approved configuration, not free input.
    unapproved = await client.post(
        f"/api/v1/nutrition/engagements/{engagement_id}/calculations",
        json={"calculationType": "BMR", "method": "MY_OWN_FORMULA"},
        headers=headers,
    )
    assert unapproved.status_code == 422
    assert unapproved.json()["error"]["code"] == "NUTRITION_CALCULATION_FORMULA_NOT_APPROVED"

    # An approved formula that produces the wrong type is refused too, so a
    # record can't end up mislabelled.
    mismatched = await client.post(
        f"/api/v1/nutrition/engagements/{engagement_id}/calculations",
        json={"calculationType": "BMI", "method": "TDEE"},
        headers=headers,
    )
    assert mismatched.status_code == 422
    assert mismatched.json()["error"]["code"] == "NUTRITION_CALCULATION_FORMULA_NOT_APPROVED"

    # BMR deliberately has no default method — the choice is clinical.
    no_method = await client.post(
        f"/api/v1/nutrition/engagements/{engagement_id}/calculations",
        json={"calculationType": "BMR"},
        headers=headers,
    )
    assert no_method.status_code == 422
    assert no_method.json()["error"]["code"] == "NUTRITION_CALCULATION_TYPE_NOT_SUPPORTED"

    # A type whose inputs don't exist in this build.
    unsupported = await client.post(
        f"/api/v1/nutrition/engagements/{engagement_id}/calculations",
        json={"calculationType": "RECIPE_NUTRIENTS"},
        headers=headers,
    )
    assert unsupported.status_code == 422
    assert unsupported.json()["error"]["code"] == "NUTRITION_CALCULATION_TYPE_NOT_SUPPORTED"


async def test_calculation_review_override_takes_effect_downstream(client, session_factory):
    from decimal import Decimal

    _, provider_id, headers = await _nutritionist(session_factory, email="nutricalc4@example.com")
    patient_id, _ = await _patient(session_factory, email="patientcalc4@example.com")
    engagement = await _create_engagement(client, headers, patient_id=patient_id, nutritionist_id=provider_id)
    engagement_id = engagement["id"]

    await _record_measurement(client, headers, engagement_id, measurement_type="WEIGHT", value="80", unit="kg")
    await _record_measurement(client, headers, engagement_id, measurement_type="HEIGHT", value="180", unit="cm")
    bmr = await _calculate(
        client,
        headers,
        engagement_id,
        calculationType="BMR",
        method="MIFFLIN_ST_JEOR",
        ageYears="30",
        biologicalSex="MALE",
    )
    assert Decimal(str(bmr["finalResultValue"])) == Decimal("1780")

    review = await client.post(
        f"/api/v1/nutrition/calculations/{bmr['id']}/review",
        json={
            "decision": "ACCEPT_WITH_OVERRIDE",
            "overrideResult": {"value": "1900", "unit": "kcal/d"},
            "reasonCode": "OBSERVED_RESPONSE",
            "reason": "Adjusted for current training block and observed response.",
        },
        headers=headers,
    )
    assert review.status_code == 200, review.text
    reviewed = review.json()["data"]
    assert reviewed["reviewStatus"] == "OVERRIDDEN"
    assert Decimal(str(reviewed["overrideValue"])) == Decimal("1900")
    # The override becomes operative, but the formula's own number survives.
    assert Decimal(str(reviewed["finalResultValue"])) == Decimal("1900")
    assert Decimal(str(reviewed["rawResultValue"])) == Decimal("1780")
    assert reviewed["resultSnapshot"]["manuallyOverridden"] is True

    # The whole reason chaining reads stored records: 1900 * 1.5 = 2850,
    # not 1780 * 1.5 = 2670.
    tdee = await _calculate(client, headers, engagement_id, calculationType="TDEE", activityFactor="1.5")
    assert Decimal(str(tdee["finalResultValue"])) == Decimal("2850")

    # Reviewing twice is refused.
    again = await client.post(
        f"/api/v1/nutrition/calculations/{bmr['id']}/review", json={"decision": "ACCEPT"}, headers=headers
    )
    assert again.status_code == 409
    assert again.json()["error"]["code"] == "NUTRITION_CALCULATION_ALREADY_REVIEWED"


async def test_calculation_override_must_still_pass_safety_thresholds(client, session_factory):
    """Spec 21.6: "Manual targets must still pass safety thresholds." An
    out-of-range override is refused, not silently clamped.
    """
    _, provider_id, headers = await _nutritionist(session_factory, email="nutricalc5@example.com")
    patient_id, _ = await _patient(session_factory, email="patientcalc5@example.com")
    engagement = await _create_engagement(client, headers, patient_id=patient_id, nutritionist_id=provider_id)
    engagement_id = engagement["id"]

    await _record_measurement(client, headers, engagement_id, measurement_type="WEIGHT", value="80", unit="kg")
    await _record_measurement(client, headers, engagement_id, measurement_type="HEIGHT", value="180", unit="cm")
    await _calculate(
        client,
        headers,
        engagement_id,
        calculationType="BMR",
        method="MIFFLIN_ST_JEOR",
        ageYears="30",
        biologicalSex="MALE",
    )
    await _calculate(client, headers, engagement_id, calculationType="TDEE", activityFactor="1.5")
    energy = await _calculate(client, headers, engagement_id, calculationType="ENERGY_TARGET")

    unsafe = await client.post(
        f"/api/v1/nutrition/calculations/{energy['id']}/review",
        json={
            "decision": "ACCEPT_WITH_OVERRIDE",
            "overrideResult": {"value": "400"},
            "reasonCode": "RAPID_WEIGHT_CUT",
        },
        headers=headers,
    )
    assert unsafe.status_code == 422
    assert unsafe.json()["error"]["code"] == "NUTRITION_CALCULATION_OVERRIDE_UNSAFE"

    # An override with no reason code is invalid regardless of the value.
    no_reason = await client.post(
        f"/api/v1/nutrition/calculations/{energy['id']}/review",
        json={"decision": "ACCEPT_WITH_OVERRIDE", "overrideResult": {"value": "2500"}},
        headers=headers,
    )
    assert no_reason.status_code == 422
    assert no_reason.json()["error"]["code"] == "NUTRITION_CALCULATION_OVERRIDE_INVALID"


async def test_calculation_is_reproducible_from_its_stored_snapshot(client, session_factory):
    """Spec 31.8: "Reproduction from the stored snapshot yields the same
    result." Proven against a record whose source measurements have since
    been superseded — reproduction reads the snapshot, not live data.
    """
    _, provider_id, headers = await _nutritionist(session_factory, email="nutricalc6@example.com")
    patient_id, _ = await _patient(session_factory, email="patientcalc6@example.com")
    engagement = await _create_engagement(client, headers, patient_id=patient_id, nutritionist_id=provider_id)
    engagement_id = engagement["id"]

    await _record_measurement(client, headers, engagement_id, measurement_type="WEIGHT", value="80", unit="kg")
    await _record_measurement(client, headers, engagement_id, measurement_type="HEIGHT", value="180", unit="cm")
    bmi = await _calculate(client, headers, engagement_id, calculationType="BMI")

    # A newer weight arrives. The old record must still reproduce.
    await _record_measurement(client, headers, engagement_id, measurement_type="WEIGHT", value="95", unit="kg")

    reproduce = await client.post(f"/api/v1/nutrition/calculations/{bmi['id']}/reproduce", headers=headers)
    assert reproduce.status_code == 200, reproduce.text
    body = reproduce.json()["data"]
    assert body["reproducible"] is True
    assert body["recomputed"]["finalValue"] == "24.7"
    assert body["formulaVersion"] == bmi["formulaVersion"]

    # And a fresh calculation now picks up the newer weight: 95/1.8^2 = 29.3.
    refreshed = await _calculate(client, headers, engagement_id, calculationType="BMI")
    assert str(refreshed["finalResultValue"]).startswith("29.3")
    # The superseded record is chained, not overwritten.
    assert refreshed["supersedesCalculationId"] == bmi["id"]
    old = await client.get(f"/api/v1/nutrition/calculations/{bmi['id']}", headers=headers)
    assert old.json()["data"]["calculationStatus"] == "SUPERSEDED"


async def test_calculation_bola_another_nutritionist_gets_404(client, session_factory):
    _, provider_a, headers_a = await _nutritionist(session_factory, email="nutricalc7a@example.com")
    _, _provider_b, headers_b = await _nutritionist(session_factory, email="nutricalc7b@example.com")
    patient_id, patient_headers = await _patient(session_factory, email="patientcalc7@example.com")
    engagement = await _create_engagement(client, headers_a, patient_id=patient_id, nutritionist_id=provider_a)
    engagement_id = engagement["id"]

    await _record_measurement(client, headers_a, engagement_id, measurement_type="WEIGHT", value="70", unit="kg")
    await _record_measurement(client, headers_a, engagement_id, measurement_type="HEIGHT", value="170", unit="cm")
    bmi = await _calculate(client, headers_a, engagement_id, calculationType="BMI")

    # 404, not 403 — spec section 26's non-enumeration rule.
    denied = await client.get(f"/api/v1/nutrition/calculations/{bmi['id']}", headers=headers_b)
    assert denied.status_code == 404
    assert denied.json()["error"]["code"] == "NUTRITION_ENGAGEMENT_NOT_FOUND"

    denied_create = await client.post(
        f"/api/v1/nutrition/engagements/{engagement_id}/calculations",
        json={"calculationType": "BMI"},
        headers=headers_b,
    )
    assert denied_create.status_code == 404

    # The patient may read their own engagement's calculations...
    patient_read = await client.get(f"/api/v1/nutrition/calculations/{bmi['id']}", headers=patient_headers)
    assert patient_read.status_code == 200
    # ...but has no permission to run or review one.
    patient_create = await client.post(
        f"/api/v1/nutrition/engagements/{engagement_id}/calculations",
        json={"calculationType": "BMI"},
        headers=patient_headers,
    )
    assert patient_create.status_code == 403


async def test_calculation_pinned_measurement_from_another_engagement_is_ignored(client, session_factory):
    """A caller-supplied measurement id belonging to someone else's
    engagement must never feed this patient's calculation, and must not be
    confirmed to exist either.
    """
    from decimal import Decimal

    _, provider_a, headers_a = await _nutritionist(session_factory, email="nutricalc8a@example.com")
    patient_a, _ = await _patient(session_factory, email="patientcalc8a@example.com")
    engagement_a = await _create_engagement(client, headers_a, patient_id=patient_a, nutritionist_id=provider_a)

    _, provider_b, headers_b = await _nutritionist(session_factory, email="nutricalc8b@example.com")
    patient_b, _ = await _patient(session_factory, email="patientcalc8b@example.com")
    engagement_b = await _create_engagement(client, headers_b, patient_id=patient_b, nutritionist_id=provider_b)

    foreign_weight = await _record_measurement(
        client, headers_b, engagement_b["id"], measurement_type="WEIGHT", value="120", unit="kg"
    )
    await _record_measurement(client, headers_a, engagement_a["id"], measurement_type="WEIGHT", value="60", unit="kg")
    await _record_measurement(client, headers_a, engagement_a["id"], measurement_type="HEIGHT", value="170", unit="cm")

    record = await _calculate(
        client, headers_a, engagement_a["id"], calculationType="BMI", inputMeasurementIds=[foreign_weight["id"]]
    )
    # 60 kg (own) was used, not 120 kg (foreign): 60/1.7^2 = 20.8.
    assert Decimal(str(record["finalResultValue"])) == Decimal("20.800000")
    assert record["inputSnapshot"]["_measurementRefs"]["weight_kg"] != foreign_weight["id"]


async def test_paused_engagement_can_be_resumed(client, session_factory):
    """A `PAUSED` engagement used to be a dead end — only `COMPLETED` or
    `TERMINATED` were reachable, so pausing care meant losing the
    engagement's history to resume it.
    """
    _, provider_id, headers = await _nutritionist(session_factory, email="nutriresume@example.com")
    patient_id, _ = await _patient(session_factory, email="patientresume@example.com")
    engagement = await _create_engagement(client, headers, patient_id=patient_id, nutritionist_id=provider_id)

    paused = await client.post(
        f"/api/v1/nutrition/engagements/{engagement['id']}/pause",
        json={"reason": "Patient hospitalised"},
        headers=headers,
    )
    assert paused.status_code == 200, paused.text
    assert paused.json()["data"]["status"] == "PAUSED"

    resumed = await client.post(
        f"/api/v1/nutrition/engagements/{engagement['id']}/resume",
        json={"reason": "Discharged, care continuing"},
        headers=headers,
    )
    assert resumed.status_code == 200, resumed.text
    assert resumed.json()["data"]["status"] == "ACTIVE"

    # Resuming an already-active engagement is a state error.
    again = await client.post(
        f"/api/v1/nutrition/engagements/{engagement['id']}/resume", json={"reason": "again"}, headers=headers
    )
    assert again.status_code == 409
    assert again.json()["error"]["code"] == "NUTRITION_ENGAGEMENT_STATE_INVALID"


async def test_back_office_search_accepts_camel_case_query_params(client, session_factory):
    """The back-office search filters used to be snake_case on the wire,
    unlike the conceptually identical `engagementType` on the
    nutritionist-facing list route — query params aren't covered by
    `CamelModel`'s automatic aliasing.
    """
    _, provider_id, headers = await _nutritionist(session_factory, email="nutricase@example.com")
    patient_id, _ = await _patient(session_factory, email="patientcase@example.com")
    await _create_engagement(client, headers, patient_id=patient_id, nutritionist_id=provider_id)
    back_office_headers = await _back_office(session_factory, email="bocase@example.com")

    response = await client.get(
        f"/api/v1/back-office/nutrition/engagements?patientId={patient_id}&engagementType=SPORTS_NUTRITION",
        headers=back_office_headers,
    )
    assert response.status_code == 200, response.text
    assert response.json()["data"]["meta"]["total"] == 1

    # A non-matching filter really does filter, i.e. the alias is bound
    # rather than being silently ignored as an unknown parameter.
    empty = await client.get(
        "/api/v1/back-office/nutrition/engagements?engagementType=PAEDIATRIC", headers=back_office_headers
    )
    assert empty.json()["data"]["meta"]["total"] == 0


# --- Iteration 3 (recipe half): recipes, aggregation, versioning, moderation --

RICE_ID = uuid.UUID("00000000-0000-0000-0000-0000000000f1")
CHICKEN_ID = uuid.UUID("00000000-0000-0000-0000-0000000000f2")
OIL_ID = uuid.UUID("00000000-0000-0000-0000-0000000000f3")
PEANUT_ID = uuid.UUID("00000000-0000-0000-0000-0000000000f4")

NUTRITION_RECIPE_PERMISSIONS = ["NUTRITION_RECIPE_MANAGE_SELF"]
NUTRITION_MODERATOR_PERMISSIONS = ["NUTRITION_PLAN_TEMPLATE_MODERATE"]


async def _recipe_author(session_factory, *, email: str) -> tuple[uuid.UUID, uuid.UUID, dict]:
    user_id = await make_user_with_role(session_factory, "NUTRITIONIST", email=email)
    provider_id = await make_provider(
        session_factory,
        user_id,
        provider_type="NUTRITIONIST",
        first_name="Rita",
        last_name="Recipe",
        verification_status="VERIFIED",
        profile_status="ACTIVE",
    )
    token = await token_for(
        user_id, roles=["NUTRITIONIST"], permissions=NUTRITION_RECIPE_PERMISSIONS, mfa_verified=True
    )
    return user_id, provider_id, auth_header(token)


async def _moderator(session_factory, *, email: str) -> dict:
    user_id = await make_user_with_role(session_factory, "BACK_OFFICE_APPROVER", email=email)
    token = await token_for(user_id, roles=["BACK_OFFICE_APPROVER"], permissions=NUTRITION_MODERATOR_PERMISSIONS)
    return auth_header(token)


def _recipe_request(**overrides) -> dict:
    body = {
        "title": "Chicken and rice bowl",
        "summary": "A simple high-protein bowl.",
        "cuisineCode": "MZ",
        "tags": ["HIGH_PROTEIN"],
        "visibilityScope": "PRIVATE",
        "servings": "2",
        "servingSizeValue": "350",
        "servingSizeUnitCode": "G",
        "preparationTimeMinutes": 25,
        "methodSteps": ["Cook the rice.", "Grill the chicken.", "Combine."],
    }
    body.update(overrides)
    return body


async def _create_recipe(client, headers, **overrides) -> dict:
    response = await client.post("/api/v1/nutrition/recipes", json=_recipe_request(**overrides), headers=headers)
    assert response.status_code == 200, response.text
    return response.json()["data"]


async def _add_ingredient(client, headers, recipe_id, version_id, *, food_id, quantity, unit="G") -> dict:
    response = await client.post(
        f"/api/v1/nutrition/recipes/{recipe_id}/versions/{version_id}/ingredients",
        json={"foodCatalogueItemId": str(food_id), "quantity": quantity, "quantityUnitCode": unit},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    return response.json()["data"]


async def test_recipe_aggregation_matches_the_catalogue_arithmetic(client, session_factory):
    _, provider_id, headers = await _recipe_author(session_factory, email="recipe1@example.com")
    recipe = await _create_recipe(client, headers)
    assert recipe["recipeNumber"].startswith("NRCP-")
    assert str(recipe["ownerProviderId"]) == str(provider_id)
    version_id = recipe["versions"][0]["id"]
    assert recipe["versions"][0]["status"] == "DRAFT"
    # No ingredients yet -> NOT_CALCULABLE, never a confident zero.
    assert recipe["versions"][0]["nutrientSummary"] == {}

    # 200 g cooked rice: 130 kcal/100 g -> 260 kcal, 5.4 g protein.
    await _add_ingredient(client, headers, recipe["id"], version_id, food_id=RICE_ID, quantity="200")
    # 300 g chicken breast: 165 kcal/100 g -> 495 kcal, 93 g protein.
    version = await _add_ingredient(client, headers, recipe["id"], version_id, food_id=CHICKEN_ID, quantity="300")

    summary = version["nutrientSummary"]
    assert summary["status"] == "COMPLETED"
    assert summary["total"]["ENERGY_KCAL"] == "755"
    assert summary["total"]["PROTEIN_G"] == "98.4"
    assert summary["total"]["CARBOHYDRATE_G"] == "56.4"
    # Servings is 2, so per-serving is exactly half — divided from the
    # unrounded totals, then rounded once.
    assert summary["perServing"]["ENERGY_KCAL"] == "378"
    assert summary["perServing"]["PROTEIN_G"] == "49.2"
    assert summary["units"]["ENERGY_KCAL"] == "kcal"
    assert summary["derived"] is True

    # Each ingredient carries its own contribution, so a nutritionist can
    # see where the numbers came from.
    contributions = {i["foodCatalogueItemId"]: i["nutrientContribution"] for i in version["ingredients"]}
    assert contributions[str(RICE_ID)]["ENERGY_KCAL"] == "260"
    assert contributions[str(CHICKEN_ID)]["ENERGY_KCAL"] == "495"


async def test_changing_servings_recomputes_per_serving_values(client, session_factory):
    _, _, headers = await _recipe_author(session_factory, email="recipe2@example.com")
    recipe = await _create_recipe(client, headers)
    version_id = recipe["versions"][0]["id"]
    version = await _add_ingredient(client, headers, recipe["id"], version_id, food_id=RICE_ID, quantity="400")
    assert version["nutrientSummary"]["perServing"]["ENERGY_KCAL"] == "260"

    resp = await client.patch(
        f"/api/v1/nutrition/recipes/{recipe['id']}/versions/{version_id}",
        json={"servings": "4"},
        headers={**headers, "If-Match": f'"{version["version"]}"'},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["nutrientSummary"]["perServing"]["ENERGY_KCAL"] == "130"
    assert resp.json()["data"]["nutrientSummary"]["total"]["ENERGY_KCAL"] == "520"


async def test_household_measures_are_converted_by_the_catalogue(client, session_factory):
    _, _, headers = await _recipe_author(session_factory, email="recipe3@example.com")
    recipe = await _create_recipe(client, headers, servings="1")
    version_id = recipe["versions"][0]["id"]

    # One tablespoon of sunflower oil is 13.6 g in the catalogue's own
    # measure table — Nutrition never guesses a density itself.
    version = await _add_ingredient(
        client, headers, recipe["id"], version_id, food_id=OIL_ID, quantity="1", unit="TABLESPOON"
    )
    ingredient = version["ingredients"][0]
    assert Decimal(str(ingredient["canonicalQuantityG"])) == Decimal("13.6")
    assert version["nutrientSummary"]["total"]["ENERGY_KCAL"] == "120"

    # A measure that food doesn't declare is refused, not guessed at.
    bad = await client.post(
        f"/api/v1/nutrition/recipes/{recipe['id']}/versions/{version_id}/ingredients",
        json={"foodCatalogueItemId": str(RICE_ID), "quantity": "1", "quantityUnitCode": "TABLESPOON"},
        headers=headers,
    )
    assert bad.status_code == 422
    assert bad.json()["error"]["code"] == "NUTRITION_FOOD_UNIT_NOT_CONVERTIBLE"
    assert "CUP" in bad.json()["error"]["details"]["knownMeasures"]


async def test_allergens_propagate_from_ingredients_to_the_recipe(client, session_factory):
    _, _, headers = await _recipe_author(session_factory, email="recipe4@example.com")
    recipe = await _create_recipe(client, headers)
    version_id = recipe["versions"][0]["id"]

    await _add_ingredient(client, headers, recipe["id"], version_id, food_id=RICE_ID, quantity="150")
    version = await _add_ingredient(client, headers, recipe["id"], version_id, food_id=PEANUT_ID, quantity="30")
    assert version["allergenSummary"] == ["PEANUT"]

    # Removing the peanuts removes the allergen, and the nutrients drop back.
    peanut_line = next(i for i in version["ingredients"] if i["foodCatalogueItemId"] == str(PEANUT_ID))
    removed = await client.delete(
        f"/api/v1/nutrition/recipes/{recipe['id']}/versions/{version_id}/ingredients/{peanut_line['id']}",
        headers=headers,
    )
    assert removed.status_code == 200, removed.text
    assert removed.json()["data"]["allergenSummary"] == []
    assert removed.json()["data"]["nutrientSummary"]["total"]["ENERGY_KCAL"] == "195"


async def test_publish_then_new_draft_supersedes_without_rewriting_history(client, session_factory):
    _, _, headers = await _recipe_author(session_factory, email="recipe5@example.com")
    recipe = await _create_recipe(client, headers)
    v1_id = recipe["versions"][0]["id"]
    await _add_ingredient(client, headers, recipe["id"], v1_id, food_id=RICE_ID, quantity="200")

    published = await client.post(f"/api/v1/nutrition/recipes/{recipe['id']}/versions/{v1_id}/publish", headers=headers)
    assert published.status_code == 200, published.text
    assert published.json()["data"]["status"] == "PUBLISHED"
    v1_energy = published.json()["data"]["nutrientSummary"]["total"]["ENERGY_KCAL"]
    assert v1_energy == "260"

    # A published version is immutable — editing it means a new draft.
    frozen = await client.post(
        f"/api/v1/nutrition/recipes/{recipe['id']}/versions/{v1_id}/ingredients",
        json={"foodCatalogueItemId": str(OIL_ID), "quantity": "10", "quantityUnitCode": "G"},
        headers=headers,
    )
    assert frozen.status_code == 409
    assert frozen.json()["error"]["code"] == "NUTRITION_RECIPE_IMMUTABLE"

    draft = await client.post(f"/api/v1/nutrition/recipes/{recipe['id']}/versions", headers=headers)
    assert draft.status_code == 200, draft.text
    v2 = draft.json()["data"]
    assert v2["versionNumber"] == 2
    assert v2["status"] == "DRAFT"
    # Ingredients were copied forward, not lost.
    assert [i["foodCatalogueItemId"] for i in v2["ingredients"]] == [str(RICE_ID)]

    # Only one open draft at a time.
    second_draft = await client.post(f"/api/v1/nutrition/recipes/{recipe['id']}/versions", headers=headers)
    assert second_draft.status_code == 409
    assert second_draft.json()["error"]["code"] == "NUTRITION_RECIPE_DRAFT_EXISTS"

    await _add_ingredient(client, headers, recipe["id"], v2["id"], food_id=OIL_ID, quantity="10")
    published_v2 = await client.post(
        f"/api/v1/nutrition/recipes/{recipe['id']}/versions/{v2['id']}/publish", headers=headers
    )
    assert published_v2.status_code == 200, published_v2.text
    assert published_v2.json()["data"]["nutrientSummary"]["total"]["ENERGY_KCAL"] == "348"

    detail = (await client.get(f"/api/v1/nutrition/recipes/{recipe['id']}", headers=headers)).json()["data"]
    by_number = {v["versionNumber"]: v for v in detail["versions"]}
    assert by_number[2]["status"] == "PUBLISHED"
    # v1 is superseded, not rewritten: it still reports what it published with.
    assert by_number[1]["status"] == "SUPERSEDED"
    assert by_number[1]["supersededByVersionId"] == v2["id"]
    assert by_number[1]["nutrientSummary"]["total"]["ENERGY_KCAL"] == v1_energy
    assert detail["publishedVersionId"] == v2["id"]


async def test_a_recipe_with_no_ingredients_cannot_be_published(client, session_factory):
    _, _, headers = await _recipe_author(session_factory, email="recipe6@example.com")
    recipe = await _create_recipe(client, headers)
    version_id = recipe["versions"][0]["id"]

    resp = await client.post(f"/api/v1/nutrition/recipes/{recipe['id']}/versions/{version_id}/publish", headers=headers)
    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "NUTRITION_RECIPE_NOT_CALCULABLE"


async def test_platform_visibility_goes_through_moderation(client, session_factory):
    _, _, headers = await _recipe_author(session_factory, email="recipe7@example.com")
    moderator_headers = await _moderator(session_factory, email="recipemod7@example.com")
    recipe = await _create_recipe(client, headers, visibilityScope="PLATFORM")
    version_id = recipe["versions"][0]["id"]
    await _add_ingredient(client, headers, recipe["id"], version_id, food_id=CHICKEN_ID, quantity="200")

    # Direct publication is refused: otherwise the queue would be optional.
    direct = await client.post(
        f"/api/v1/nutrition/recipes/{recipe['id']}/versions/{version_id}/publish", headers=headers
    )
    assert direct.status_code == 409
    assert direct.json()["error"]["code"] == "NUTRITION_RECIPE_STATE_INVALID"

    submitted = await client.post(
        f"/api/v1/nutrition/recipes/{recipe['id']}/versions/{version_id}/submit", headers=headers
    )
    assert submitted.status_code == 200, submitted.text
    assert submitted.json()["data"]["status"] == "PENDING_MODERATION"

    queue = await client.get("/api/v1/back-office/nutrition/recipes/pending-moderation", headers=moderator_headers)
    assert queue.status_code == 200, queue.text
    assert [v["id"] for v in queue.json()["data"]["versions"]] == [version_id]

    approved = await client.post(
        f"/api/v1/back-office/nutrition/recipes/{recipe['id']}/versions/{version_id}/moderate",
        json={"decision": "APPROVE", "comments": "Looks sound."},
        headers=moderator_headers,
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["data"]["status"] == "PUBLISHED"
    assert approved.json()["data"]["moderatedAt"] is not None


async def test_moderation_rejection_requires_a_reason_and_blocks_publication(client, session_factory):
    _, _, headers = await _recipe_author(session_factory, email="recipe8@example.com")
    moderator_headers = await _moderator(session_factory, email="recipemod8@example.com")
    recipe = await _create_recipe(client, headers, visibilityScope="PLATFORM")
    version_id = recipe["versions"][0]["id"]
    await _add_ingredient(client, headers, recipe["id"], version_id, food_id=CHICKEN_ID, quantity="200")
    await client.post(f"/api/v1/nutrition/recipes/{recipe['id']}/versions/{version_id}/submit", headers=headers)

    missing_reason = await client.post(
        f"/api/v1/back-office/nutrition/recipes/{recipe['id']}/versions/{version_id}/moderate",
        json={"decision": "REJECT", "comments": "No."},
        headers=moderator_headers,
    )
    assert missing_reason.status_code == 409
    assert missing_reason.json()["error"]["code"] == "NUTRITION_RECIPE_STATE_INVALID"

    rejected = await client.post(
        f"/api/v1/back-office/nutrition/recipes/{recipe['id']}/versions/{version_id}/moderate",
        json={"decision": "REJECT", "reasonCode": "UNSUPPORTED_CLAIM", "comments": "Remove the health claim."},
        headers=moderator_headers,
    )
    assert rejected.status_code == 200, rejected.text
    assert rejected.json()["data"]["status"] == "REJECTED"
    assert rejected.json()["data"]["moderationReasonCode"] == "UNSUPPORTED_CLAIM"

    detail = (await client.get(f"/api/v1/nutrition/recipes/{recipe['id']}", headers=headers)).json()["data"]
    assert detail["publishedVersionId"] is None


async def test_recipe_bola_a_private_recipe_is_invisible_to_another_nutritionist(client, session_factory):
    _, _, owner_headers = await _recipe_author(session_factory, email="recipe9a@example.com")
    _, _, other_headers = await _recipe_author(session_factory, email="recipe9b@example.com")
    recipe = await _create_recipe(client, owner_headers)

    resp = await client.get(f"/api/v1/nutrition/recipes/{recipe['id']}", headers=other_headers)
    # 404, not 403 — confirming it exists would leak that somebody else has
    # a recipe by that id (spec 26).
    assert resp.status_code == 404
    assert resp.json()["error"]["code"] == "NUTRITION_RECIPE_NOT_FOUND"

    # ...and their own list doesn't contain it either.
    mine = await client.get("/api/v1/nutrition/recipes", headers=other_headers)
    assert mine.status_code == 200
    assert mine.json()["data"]["meta"]["total"] == 0


async def test_unverified_nutritionist_cannot_author_recipes(client, session_factory):
    user_id = await make_user_with_role(session_factory, "NUTRITIONIST", email="recipe10@example.com")
    await make_provider(
        session_factory,
        user_id,
        provider_type="NUTRITIONIST",
        first_name="Una",
        last_name="Unverified",
        verification_status="PENDING",
        profile_status="ACTIVE",
    )
    token = await token_for(
        user_id, roles=["NUTRITIONIST"], permissions=NUTRITION_RECIPE_PERMISSIONS, mfa_verified=True
    )
    resp = await client.post("/api/v1/nutrition/recipes", json=_recipe_request(), headers=auth_header(token))
    assert resp.status_code == 403
    assert resp.json()["error"]["code"] == "NUTRITION_PROVIDER_NOT_AUTHORISED"


async def test_recalled_food_cannot_be_added_and_duplicate_lines_are_refused(client, session_factory):
    _, _, headers = await _recipe_author(session_factory, email="recipe11@example.com")
    recipe = await _create_recipe(client, headers)
    version_id = recipe["versions"][0]["id"]
    await _add_ingredient(client, headers, recipe["id"], version_id, food_id=RICE_ID, quantity="100")

    duplicate = await client.post(
        f"/api/v1/nutrition/recipes/{recipe['id']}/versions/{version_id}/ingredients",
        json={"foodCatalogueItemId": str(RICE_ID), "quantity": "50", "quantityUnitCode": "G"},
        headers=headers,
    )
    assert duplicate.status_code == 409
    assert duplicate.json()["error"]["code"] == "NUTRITION_RECIPE_INGREDIENT_DUPLICATE"

    from app.shared.food_catalogue.port import get_food_catalogue_adapter

    catalogue = get_food_catalogue_adapter()
    catalogue.mark_recalled(PEANUT_ID)
    try:
        recalled = await client.post(
            f"/api/v1/nutrition/recipes/{recipe['id']}/versions/{version_id}/ingredients",
            json={"foodCatalogueItemId": str(PEANUT_ID), "quantity": "20", "quantityUnitCode": "G"},
            headers=headers,
        )
        assert recalled.status_code == 422
        assert recalled.json()["error"]["code"] == "NUTRITION_FOOD_NOT_AVAILABLE"
    finally:
        # The mock adapter is a process-wide singleton, so a recall left in
        # place would leak into every later test in this session.
        catalogue.lift_recall(PEANUT_ID)


def test_recipe_aggregation_is_pure_and_never_substitutes_zero():
    """Unit test — no database, no HTTP. The whole point of keeping
    `domain/recipe_nutrients.py` session-free is that this can exist.
    """
    from app.modules.nutrition.domain.recipe_nutrients import (
        IngredientQuantity,
        RecipeNutrientStatus,
        aggregate,
    )

    resolved = IngredientQuantity(
        ingredient_id="a",
        food_item_id="f1",
        food_name="Rice",
        food_catalogue_version=1,
        quantity=Decimal("200"),
        quantity_unit_code="G",
        grams=Decimal("200"),
        reference_quantity=Decimal("100"),
        nutrients_per_reference={"ENERGY_KCAL": Decimal("130"), "PROTEIN_G": Decimal("2.7")},
    )
    outcome = aggregate([resolved], servings=Decimal("2"))
    assert outcome.status == RecipeNutrientStatus.COMPLETED
    assert outcome.totals["ENERGY_KCAL"] == Decimal("260")
    assert outcome.per_serving["ENERGY_KCAL"] == Decimal("130")

    # An ingredient the catalogue couldn't resolve makes the whole recipe
    # NOT_CALCULABLE and names it — it never contributes zero.
    unresolved = IngredientQuantity(
        ingredient_id="b",
        food_item_id="f2",
        food_name="Mystery",
        food_catalogue_version=1,
        quantity=Decimal("1"),
        quantity_unit_code="HANDFUL",
        grams=None,
        reference_quantity=None,
        nutrients_per_reference=None,
    )
    blocked = aggregate([resolved, unresolved], servings=Decimal("2"))
    assert blocked.status == RecipeNutrientStatus.NOT_CALCULABLE
    assert blocked.unresolved_ingredients == ["b"]
    assert blocked.totals == {}

    empty = aggregate([], servings=Decimal("1"))
    assert empty.status == RecipeNutrientStatus.NOT_CALCULABLE
    assert empty.warnings[0]["code"] == "NUTRITION_RECIPE_NO_INGREDIENTS"


def test_recipe_macro_energy_mismatch_is_warned_not_silently_accepted():
    """A composition entry whose macros don't reconcile to its declared
    energy is flagged, but the recipe still computes — the disagreement is
    usually the catalogue's, and refusing to save over it would blame the
    nutritionist.
    """
    from app.modules.nutrition.domain.recipe_nutrients import IngredientQuantity, RecipeNutrientStatus, aggregate

    inconsistent = IngredientQuantity(
        ingredient_id="a",
        food_item_id="f1",
        food_name="Impossible food",
        food_catalogue_version=1,
        quantity=Decimal("100"),
        quantity_unit_code="G",
        grams=Decimal("100"),
        reference_quantity=Decimal("100"),
        nutrients_per_reference={
            "ENERGY_KCAL": Decimal("100"),
            "PROTEIN_G": Decimal("50"),
            "CARBOHYDRATE_G": Decimal("50"),
            "FAT_G": Decimal("50"),
        },
    )
    outcome = aggregate([inconsistent], servings=Decimal("1"))
    assert outcome.status == RecipeNutrientStatus.COMPLETED
    assert outcome.totals["ENERGY_KCAL"] == Decimal("100")
    assert [w["code"] for w in outcome.warnings] == ["NUTRITION_RECIPE_MACRO_ENERGY_MISMATCH"]
    assert outcome.warnings[0]["derivedEnergyKcal"] == "850"


# --- Outbox delivery (P1-3) ---------------------------------------------------
#
# `_deliver` was `return None` until 2026-08-01: rows were marked PROCESSED and
# no patient was ever notified. These assert delivery actually happens, and
# that the two recipient-resolution paths (engagement -> patient, recipe ->
# owner) each address the right person.


async def test_outbox_delivers_engagement_created_to_the_patient(client, session_factory):
    from app.core.notifications import get_email_adapter
    from app.modules.nutrition.application.outbox_dispatcher import dispatch_once

    _, provider_id, nutritionist_headers = await _nutritionist(session_factory, email="nutri-notify@example.com")
    patient_id, _ = await _patient(session_factory, email="patient-notify@example.com")

    engagement = await _create_engagement(
        client, nutritionist_headers, patient_id=patient_id, nutritionist_id=provider_id
    )

    sent_before = len(get_email_adapter().sent)
    processed = await dispatch_once()
    assert processed > 0

    delivered = get_email_adapter().sent[sent_before:]
    created = [m for m in delivered if m.template_code == "NUTRITION_ENGAGEMENT_CREATED"]
    assert created, f"nothing delivered; got {[m.template_code for m in delivered]}"
    # Addressed to the patient, not to the nutritionist who created it.
    assert created[0].destination == "patient-notify@example.com"
    assert created[0].parameters["engagementNumber"] == engagement["engagementNumber"]


async def test_outbox_delivers_recipe_publication_to_the_recipe_owner(client, session_factory):
    """The second resolution path: `recipeId` -> template owner, not a
    patient — these payloads carry no `engagementId` at all.
    """
    from app.core.notifications import get_email_adapter
    from app.modules.nutrition.application.outbox_dispatcher import dispatch_once

    _, _, author_headers = await _recipe_author(session_factory, email="recipe-owner-notify@example.com")
    moderator_headers = await _moderator(session_factory, email="recipe-mod-notify@example.com")

    recipe = await _create_recipe(client, author_headers, visibilityScope="PLATFORM")
    recipe_id = recipe["id"]
    version_id = recipe["versions"][0]["id"]
    await _add_ingredient(client, author_headers, recipe_id, version_id, food_id=RICE_ID, quantity="200")

    submit = await client.post(
        f"/api/v1/nutrition/recipes/{recipe_id}/versions/{version_id}/submit", headers=author_headers
    )
    assert submit.status_code == 200, submit.text
    approve = await client.post(
        f"/api/v1/back-office/nutrition/recipes/{recipe_id}/versions/{version_id}/moderate",
        json={"decision": "APPROVE", "comments": "Looks sound."},
        headers=moderator_headers,
    )
    assert approve.status_code == 200, approve.text
    assert approve.json()["data"]["status"] == "PUBLISHED"

    sent_before = len(get_email_adapter().sent)
    await dispatch_once()

    delivered = get_email_adapter().sent[sent_before:]
    published = [m for m in delivered if m.template_code == "NUTRITION_RECIPE_PUBLISHED"]
    assert published, f"nothing delivered; got {[m.template_code for m in delivered]}"
    assert published[0].destination == "recipe-owner-notify@example.com"


async def test_outbox_stays_silent_for_audit_only_nutrition_events(client, session_factory):
    """`MeasurementRecorded` is clinician-side bookkeeping with no patient
    template — processed successfully, nothing sent.
    """
    from app.core.notifications import get_email_adapter
    from app.modules.nutrition.application.outbox_dispatcher import dispatch_once

    _, provider_id, nutritionist_headers = await _nutritionist(session_factory, email="nutri-silent@example.com")
    patient_id, _ = await _patient(session_factory, email="patient-silent@example.com")
    engagement = await _create_engagement(
        client, nutritionist_headers, patient_id=patient_id, nutritionist_id=provider_id
    )
    await dispatch_once()  # drain the creation event

    await _record_measurement(
        client, nutritionist_headers, engagement["id"], measurement_type="WEIGHT", value="72.5", unit="kg"
    )

    sent_before = len(get_email_adapter().sent)
    await dispatch_once()

    delivered = [m for m in get_email_adapter().sent[sent_before:] if m.destination == "patient-silent@example.com"]
    assert delivered == []


# --- At-rest encryption of clinical free-text (P1-5) --------------------------
#
# `closure_comments_encrypted`, `interpreted_summary_encrypted` and
# `description_encrypted` carried the `_encrypted` suffix while storing
# plaintext TEXT until 2026-08-01 — a name that promised protection the data
# did not have. These assert the promise now holds, by reading the raw column
# rather than trusting the API round-trip.


async def test_goal_description_is_ciphertext_at_rest_and_plaintext_over_the_api(client, session_factory):
    from sqlalchemy import select

    from app.modules.nutrition.domain.models import NutritionGoal

    secret = "Patient discloses an eating disorder history; avoid calorie talk."

    _, provider_id, headers = await _nutritionist(session_factory, email="nutri-crypto@example.com")
    patient_id, _ = await _patient(session_factory, email="patient-crypto@example.com")
    engagement = await _create_engagement(client, headers, patient_id=patient_id, nutritionist_id=provider_id)

    create_resp = await client.post(
        f"/api/v1/nutrition/engagements/{engagement['id']}/goals",
        json={
            "goalType": "PERFORMANCE",
            "title": "Improve recovery",
            "description": secret,
            "target": {"minimum": 7, "preferred": 8, "maximum": 9, "unit": "SCORE_1_10"},
            "priority": 1,
            "patientAgreed": True,
        },
        headers=headers,
    )
    assert create_resp.status_code == 200, create_resp.text
    goal_id = create_resp.json()["data"]["id"]
    # The API still returns the plaintext to an authorised reader.
    assert create_resp.json()["data"]["description"] == secret

    async with session_factory() as session:
        stored = (
            await session.execute(select(NutritionGoal.description_encrypted).where(NutritionGoal.id == goal_id))
        ).scalar_one()

    assert isinstance(stored, bytes)
    assert secret.encode() not in stored
    assert stored.startswith(b"gAAAAA")  # Fernet token prefix (version byte 0x80, base64url).

    from app.modules.nutrition.infrastructure.crypto import get_content_cipher

    assert get_content_cipher().decrypt(stored) == secret


async def test_absent_clinical_text_stays_null_rather_than_encrypting_nothing(client, session_factory):
    """A goal with no description must store SQL NULL — not the ciphertext of
    an empty string, which would be indistinguishable from real content.
    """
    from sqlalchemy import select

    from app.modules.nutrition.domain.models import NutritionGoal

    _, provider_id, headers = await _nutritionist(session_factory, email="nutri-crypto2@example.com")
    patient_id, _ = await _patient(session_factory, email="patient-crypto2@example.com")
    engagement = await _create_engagement(client, headers, patient_id=patient_id, nutritionist_id=provider_id)

    create_resp = await client.post(
        f"/api/v1/nutrition/engagements/{engagement['id']}/goals",
        json={
            "goalType": "PERFORMANCE",
            "title": "Improve recovery",
            "target": {"minimum": 7, "preferred": 8, "maximum": 9, "unit": "SCORE_1_10"},
            "priority": 1,
            "patientAgreed": True,
        },
        headers=headers,
    )
    assert create_resp.status_code == 200, create_resp.text
    assert create_resp.json()["data"]["description"] is None

    async with session_factory() as session:
        stored = (
            await session.execute(
                select(NutritionGoal.description_encrypted).where(NutritionGoal.id == create_resp.json()["data"]["id"])
            )
        ).scalar_one()

    assert stored is None


# --- Iteration 4: plan authoring, validation and publication ------------------
#
# The capability the whole module exists to produce. These cover the four rules
# `application/plan_service.py` is built on: DRAFT is the only mutable state,
# publishing supersedes rather than overwrites, validation gates publication and
# is invalidated by any edit, and recipe items bind to a *published version*.


async def _publish_recipe(client, headers, *, food_id=RICE_ID, quantity="200") -> tuple[str, str]:
    """Authors and publishes a PRIVATE recipe, returning (recipeId, versionId)."""
    recipe = await _create_recipe(client, headers)
    version_id = recipe["versions"][0]["id"]
    await _add_ingredient(client, headers, recipe["id"], version_id, food_id=food_id, quantity=quantity)
    published = await client.post(
        f"/api/v1/nutrition/recipes/{recipe['id']}/versions/{version_id}/publish", headers=headers
    )
    assert published.status_code == 200, published.text
    return recipe["id"], version_id


async def _plan_with_one_meal(client, session_factory, *, email_prefix: str, food_id=RICE_ID):
    """Creates an engagement, a published recipe, and a plan whose single day
    holds one meal containing that recipe. Returns everything the caller needs.
    """
    _, provider_id, headers = await _nutritionist(session_factory, email=f"{email_prefix}-n@example.com")
    patient_id, patient_headers = await _patient(session_factory, email=f"{email_prefix}-p@example.com")
    engagement = await _create_engagement(client, headers, patient_id=patient_id, nutritionist_id=provider_id)

    _, recipe_version_id = await _publish_recipe(client, headers, food_id=food_id)

    created = await client.post(
        f"/api/v1/nutrition/engagements/{engagement['id']}/plans",
        json={"title": "Two-week reset", "planType": "MEAL_PLAN", "durationDays": 1},
        headers=headers,
    )
    assert created.status_code == 200, created.text
    plan = created.json()["data"]
    version_id = plan["versions"][0]["id"]

    day = await client.post(
        f"/api/v1/nutrition/plans/{plan['id']}/versions/{version_id}/days",
        json={"dayNumber": 1, "label": "Monday"},
        headers=headers,
    )
    assert day.status_code == 200, day.text

    meal = await client.post(
        f"/api/v1/nutrition/plans/{plan['id']}/versions/{version_id}/days/{day.json()['data']['id']}/meals",
        json={"mealCode": "LUNCH", "scheduledTime": "12:30:00"},
        headers=headers,
    )
    assert meal.status_code == 200, meal.text

    item = await client.post(
        f"/api/v1/nutrition/plans/{plan['id']}/versions/{version_id}/meals/{meal.json()['data']['id']}/items",
        json={"itemType": "RECIPE", "recipeVersionId": recipe_version_id, "servings": "1"},
        headers=headers,
    )
    assert item.status_code == 200, item.text

    return {
        "headers": headers,
        "patient_headers": patient_headers,
        "engagement": engagement,
        "plan": plan,
        "version_id": version_id,
        "day_id": day.json()["data"]["id"],
        "meal_id": meal.json()["data"]["id"],
        "item_id": item.json()["data"]["id"],
        "recipe_version_id": recipe_version_id,
    }


async def _validate(client, headers, plan_id, version_id) -> dict:
    resp = await client.post(f"/api/v1/nutrition/plans/{plan_id}/versions/{version_id}/validate", headers=headers)
    assert resp.status_code == 200, resp.text
    return resp.json()["data"]


async def test_plan_creation_yields_a_plan_and_its_first_draft(client, session_factory):
    _, provider_id, headers = await _nutritionist(session_factory, email="plan1-n@example.com")
    patient_id, _ = await _patient(session_factory, email="plan1-p@example.com")
    engagement = await _create_engagement(client, headers, patient_id=patient_id, nutritionist_id=provider_id)

    resp = await client.post(
        f"/api/v1/nutrition/engagements/{engagement['id']}/plans",
        json={"title": "Reset", "planType": "MEAL_PLAN", "durationDays": 7},
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]

    assert data["planNumber"].startswith("NPLN-")
    assert data["status"] == "ACTIVE"
    assert len(data["versions"]) == 1
    version = data["versions"][0]
    assert version["status"] == "DRAFT"
    assert version["versionNumber"] == 1
    assert version["durationDays"] == 7
    # A brand-new draft has been validated by nobody.
    assert version["validationStatus"] == "NOT_RUN"


async def test_another_nutritionist_cannot_create_a_plan_on_someone_elses_engagement(client, session_factory):
    _, provider_id, headers = await _nutritionist(session_factory, email="plan2-n@example.com")
    patient_id, _ = await _patient(session_factory, email="plan2-p@example.com")
    engagement = await _create_engagement(client, headers, patient_id=patient_id, nutritionist_id=provider_id)

    _, _, intruder_headers = await _nutritionist(session_factory, email="plan2-intruder@example.com")
    resp = await client.post(
        f"/api/v1/nutrition/engagements/{engagement['id']}/plans",
        json={"title": "Not mine", "planType": "MEAL_PLAN"},
        headers=intruder_headers,
    )
    assert resp.status_code == 403
    assert resp.json()["error"]["code"] == "NUTRITION_MEMBER_NOT_AUTHORISED"


async def test_plan_nutrients_sum_the_recipes_frozen_per_serving_values(client, session_factory):
    """200 g cooked rice is 260 kcal (130 kcal/100 g), and the recipe declares
    2 servings — so one *serving* is 130 kcal. One serving of that recipe in a
    one-day plan must therefore give a 130 kcal daily mean.

    The number comes from the recipe version's stored `perServing`, not from
    re-reading the catalogue: that is what stops a later catalogue revision
    silently restating a plan a patient is already following.
    """
    ctx = await _plan_with_one_meal(client, session_factory, email_prefix="plan3")
    run = await _validate(client, ctx["headers"], ctx["plan"]["id"], ctx["version_id"])
    assert run["status"] in {"PASSED", "PASSED_WITH_WARNINGS"}

    detail = await client.get(
        f"/api/v1/nutrition/plans/{ctx['plan']['id']}/versions/{ctx['version_id']}", headers=ctx["headers"]
    )
    assert detail.status_code == 200, detail.text
    summary = detail.json()["data"]["nutrientSummary"]
    assert summary["status"] == "COMPLETED"
    assert summary["dayCount"] == 1
    assert summary["dailyMean"]["ENERGY_KCAL"] == "130"
    assert summary["derived"] is True


async def test_publication_is_refused_until_validation_has_run(client, session_factory):
    ctx = await _plan_with_one_meal(client, session_factory, email_prefix="plan4")

    resp = await client.post(
        f"/api/v1/nutrition/plans/{ctx['plan']['id']}/versions/{ctx['version_id']}/publish", headers=ctx["headers"]
    )
    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "NUTRITION_PLAN_NOT_VALIDATED"


async def test_editing_a_draft_invalidates_its_validation_verdict(client, session_factory):
    """The single most important rule in the service: validate, then edit, and
    the PASSED verdict must not survive to gate publication.
    """
    ctx = await _plan_with_one_meal(client, session_factory, email_prefix="plan5")
    run = await _validate(client, ctx["headers"], ctx["plan"]["id"], ctx["version_id"])
    assert run["status"] in {"PASSED", "PASSED_WITH_WARNINGS"}

    added = await client.post(
        f"/api/v1/nutrition/plans/{ctx['plan']['id']}/versions/{ctx['version_id']}/meals/{ctx['meal_id']}/items",
        json={"itemType": "FREE_TEXT", "description": "A glass of water"},
        headers=ctx["headers"],
    )
    assert added.status_code == 200, added.text

    detail = await client.get(
        f"/api/v1/nutrition/plans/{ctx['plan']['id']}/versions/{ctx['version_id']}", headers=ctx["headers"]
    )
    assert detail.json()["data"]["validationStatus"] == "NOT_RUN"

    resp = await client.post(
        f"/api/v1/nutrition/plans/{ctx['plan']['id']}/versions/{ctx['version_id']}/publish", headers=ctx["headers"]
    )
    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "NUTRITION_PLAN_NOT_VALIDATED"


async def test_publish_then_new_draft_supersedes_rather_than_overwrites(client, session_factory):
    ctx = await _plan_with_one_meal(client, session_factory, email_prefix="plan6")
    plan_id, first_version_id, headers = ctx["plan"]["id"], ctx["version_id"], ctx["headers"]

    await _validate(client, headers, plan_id, first_version_id)
    published = await client.post(
        f"/api/v1/nutrition/plans/{plan_id}/versions/{first_version_id}/publish", headers=headers
    )
    assert published.status_code == 200, published.text
    assert published.json()["data"]["status"] == "PUBLISHED"

    # A published version is immutable.
    blocked = await client.post(
        f"/api/v1/nutrition/plans/{plan_id}/versions/{first_version_id}/days",
        json={"dayNumber": 2},
        headers=headers,
    )
    assert blocked.status_code == 409
    assert blocked.json()["error"]["code"] == "NUTRITION_PLAN_VERSION_NOT_EDITABLE"

    draft = await client.post(f"/api/v1/nutrition/plans/{plan_id}/versions", headers=headers)
    assert draft.status_code == 200, draft.text
    second = draft.json()["data"]
    assert second["versionNumber"] == 2
    assert second["status"] == "DRAFT"
    # The copy carried the structure forward, so it is publishable after a
    # fresh validation without re-authoring anything.
    assert second["validationStatus"] == "NOT_RUN"

    copied = await client.get(f"/api/v1/nutrition/plans/{plan_id}/versions/{second['id']}", headers=headers)
    assert len(copied.json()["data"]["days"]) == 1
    assert len(copied.json()["data"]["days"][0]["meals"][0]["items"]) == 1

    await _validate(client, headers, plan_id, second["id"])
    republished = await client.post(
        f"/api/v1/nutrition/plans/{plan_id}/versions/{second['id']}/publish", headers=headers
    )
    assert republished.status_code == 200, republished.text

    # Version 1 is SUPERSEDED, not deleted — a patient holding it still reads it.
    history = await client.get(f"/api/v1/nutrition/plans/{plan_id}", headers=headers)
    by_id = {v["id"]: v for v in history.json()["data"]["versions"]}
    assert by_id[first_version_id]["status"] == "SUPERSEDED"
    assert by_id[first_version_id]["supersededByVersionId"] == second["id"]
    assert by_id[second["id"]]["status"] == "PUBLISHED"


async def test_only_one_open_draft_per_plan(client, session_factory):
    ctx = await _plan_with_one_meal(client, session_factory, email_prefix="plan7")
    resp = await client.post(f"/api/v1/nutrition/plans/{ctx['plan']['id']}/versions", headers=ctx["headers"])
    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "NUTRITION_PLAN_DRAFT_ALREADY_OPEN"


async def test_an_unpublished_recipe_version_cannot_be_added_to_a_plan(client, session_factory):
    _, provider_id, headers = await _nutritionist(session_factory, email="plan8-n@example.com")
    patient_id, _ = await _patient(session_factory, email="plan8-p@example.com")
    engagement = await _create_engagement(client, headers, patient_id=patient_id, nutritionist_id=provider_id)

    # A draft recipe — never published.
    recipe = await _create_recipe(client, headers)
    draft_version_id = recipe["versions"][0]["id"]
    await _add_ingredient(client, headers, recipe["id"], draft_version_id, food_id=RICE_ID, quantity="100")

    created = await client.post(
        f"/api/v1/nutrition/engagements/{engagement['id']}/plans",
        json={"title": "Bad plan", "planType": "MEAL_PLAN", "durationDays": 1},
        headers=headers,
    )
    plan = created.json()["data"]
    version_id = plan["versions"][0]["id"]
    day = await client.post(
        f"/api/v1/nutrition/plans/{plan['id']}/versions/{version_id}/days",
        json={"dayNumber": 1},
        headers=headers,
    )
    meal = await client.post(
        f"/api/v1/nutrition/plans/{plan['id']}/versions/{version_id}/days/{day.json()['data']['id']}/meals",
        json={"mealCode": "LUNCH"},
        headers=headers,
    )

    resp = await client.post(
        f"/api/v1/nutrition/plans/{plan['id']}/versions/{version_id}/meals/{meal.json()['data']['id']}/items",
        json={"itemType": "RECIPE", "recipeVersionId": draft_version_id, "servings": "1"},
        headers=headers,
    )
    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "NUTRITION_PLAN_RECIPE_NOT_PUBLISHED"


async def test_a_target_cannot_borrow_another_engagements_calculation(client, session_factory):
    """A calculation record belongs to one engagement. Accepting another's
    would leak one patient's advisory numbers into another patient's plan.
    """
    ctx = await _plan_with_one_meal(client, session_factory, email_prefix="plan9")

    # A second engagement, with its own calculation record.
    _, other_provider_id, other_headers = await _nutritionist(session_factory, email="plan9-other-n@example.com")
    other_patient_id, _ = await _patient(session_factory, email="plan9-other-p@example.com")
    other_engagement = await _create_engagement(
        client, other_headers, patient_id=other_patient_id, nutritionist_id=other_provider_id
    )
    await _record_measurement(
        client, other_headers, other_engagement["id"], measurement_type="WEIGHT", value="80", unit="kg"
    )
    await _record_measurement(
        client, other_headers, other_engagement["id"], measurement_type="HEIGHT", value="180", unit="cm"
    )
    calculation = await _calculate(client, other_headers, other_engagement["id"], calculationType="BMI")

    resp = await client.put(
        f"/api/v1/nutrition/plans/{ctx['plan']['id']}/versions/{ctx['version_id']}/targets",
        json={
            "targetCode": "ENERGY_KCAL",
            "unitCode": "kcal",
            "sourceType": "CALCULATION",
            "calculationRecordId": calculation["id"],
            "preferredValue": "2000",
        },
        headers=ctx["headers"],
    )
    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "NUTRITION_PLAN_CALCULATION_NOT_APPLICABLE"


async def test_a_manual_target_below_the_plan_warns_but_does_not_block(client, session_factory):
    ctx = await _plan_with_one_meal(client, session_factory, email_prefix="plan10")

    target = await client.put(
        f"/api/v1/nutrition/plans/{ctx['plan']['id']}/versions/{ctx['version_id']}/targets",
        json={
            "targetCode": "ENERGY_KCAL",
            "unitCode": "kcal",
            "sourceType": "MANUAL",
            "minimumValue": "2000",
        },
        headers=ctx["headers"],
    )
    assert target.status_code == 200, target.text

    run = await _validate(client, ctx["headers"], ctx["plan"]["id"], ctx["version_id"])
    assert run["status"] == "PASSED_WITH_WARNINGS"
    assert run["errorCount"] == 0
    codes = {f["findingCode"] for f in run["findings"]}
    assert "PLAN_DAILY_MEAN_BELOW_TARGET_MINIMUM" in codes

    # A warning is a judgement call, not a blocker.
    published = await client.post(
        f"/api/v1/nutrition/plans/{ctx['plan']['id']}/versions/{ctx['version_id']}/publish", headers=ctx["headers"]
    )
    assert published.status_code == 200, published.text


async def test_an_allergen_the_patient_reacts_to_fails_validation_and_blocks_publication(client, session_factory):
    """The clinical rule, and the reason validation exists at all.

    The plan contains peanuts; the patient's completed intake assessment
    recorded a peanut allergy. Validation must FAIL — an ERROR, not a warning —
    and publication must be refused outright.
    """
    _, provider_id, headers = await _nutritionist(session_factory, email="plan11-n@example.com")
    patient_id, _ = await _patient(session_factory, email="plan11-p@example.com")
    engagement = await _create_engagement(client, headers, patient_id=patient_id, nutritionist_id=provider_id)

    assessment = await client.post(
        f"/api/v1/nutrition/engagements/{engagement['id']}/assessments",
        json={"assessmentType": "INITIAL_INTAKE"},
        headers=headers,
    )
    assert assessment.status_code == 200, assessment.text
    assessment_id = assessment.json()["data"]["id"]
    fact = await client.put(
        f"/api/v1/nutrition/assessments/{assessment_id}/facts/PEANUT",
        json={
            "category": "FOOD_ALLERGY",
            "valueType": "TEXT",
            "value": "PEANUT",
            "sourceType": "PATIENT_DECLARED",
            "safetyCritical": True,
        },
        headers=headers,
    )
    assert fact.status_code == 200, fact.text
    completed = await client.post(
        f"/api/v1/nutrition/assessments/{assessment_id}/complete",
        json={"professionalSummary": "Peanut allergy confirmed.", "attestationAccepted": True},
        headers=headers,
    )
    assert completed.status_code == 200, completed.text

    created = await client.post(
        f"/api/v1/nutrition/engagements/{engagement['id']}/plans",
        json={"title": "Risky", "planType": "MEAL_PLAN", "durationDays": 1},
        headers=headers,
    )
    plan = created.json()["data"]
    version_id = plan["versions"][0]["id"]
    day = await client.post(
        f"/api/v1/nutrition/plans/{plan['id']}/versions/{version_id}/days",
        json={"dayNumber": 1},
        headers=headers,
    )
    meal = await client.post(
        f"/api/v1/nutrition/plans/{plan['id']}/versions/{version_id}/days/{day.json()['data']['id']}/meals",
        json={"mealCode": "MORNING_SNACK"},
        headers=headers,
    )
    item = await client.post(
        f"/api/v1/nutrition/plans/{plan['id']}/versions/{version_id}/meals/{meal.json()['data']['id']}/items",
        json={
            "itemType": "FOOD",
            "foodCatalogueItemId": str(PEANUT_ID),
            "quantity": "30",
            "quantityUnitCode": "G",
        },
        headers=headers,
    )
    assert item.status_code == 200, item.text
    assert item.json()["data"]["allergens"] == ["PEANUT"]

    run = await _validate(client, headers, plan["id"], version_id)
    assert run["contextSnapshot"]["patientAllergens"] == ["PEANUT"]
    assert run["status"] == "FAILED"
    assert run["errorCount"] >= 1
    conflicts = [f for f in run["findings"] if f["findingCode"] == "PLAN_ITEM_ALLERGEN_CONFLICT"]
    assert conflicts, run["findings"]
    assert conflicts[0]["severity"] == "ERROR"
    assert conflicts[0]["details"]["allergens"] == ["PEANUT"]

    refused = await client.post(f"/api/v1/nutrition/plans/{plan['id']}/versions/{version_id}/publish", headers=headers)
    assert refused.status_code == 409
    assert refused.json()["error"]["code"] == "NUTRITION_PLAN_VALIDATION_FAILED"


async def test_an_alternative_may_not_reintroduce_an_allergen_the_item_avoided(client, session_factory):
    """An alternative carrying an allergen is arguably more dangerous than a
    primary item carrying one, because nobody is looking at it.
    """
    _, provider_id, headers = await _nutritionist(session_factory, email="plan11b-n@example.com")
    patient_id, _ = await _patient(session_factory, email="plan11b-p@example.com")
    engagement = await _create_engagement(client, headers, patient_id=patient_id, nutritionist_id=provider_id)

    assessment = await client.post(
        f"/api/v1/nutrition/engagements/{engagement['id']}/assessments",
        json={"assessmentType": "INITIAL_INTAKE"},
        headers=headers,
    )
    assessment_id = assessment.json()["data"]["id"]
    await client.put(
        f"/api/v1/nutrition/assessments/{assessment_id}/facts/PEANUT",
        json={"category": "FOOD_ALLERGY", "valueType": "TEXT", "value": "PEANUT", "sourceType": "PATIENT_DECLARED"},
        headers=headers,
    )
    await client.post(
        f"/api/v1/nutrition/assessments/{assessment_id}/complete",
        json={"professionalSummary": "Peanut allergy confirmed.", "attestationAccepted": True},
        headers=headers,
    )

    created = await client.post(
        f"/api/v1/nutrition/engagements/{engagement['id']}/plans",
        json={"title": "Swap risk", "planType": "MEAL_PLAN", "durationDays": 1},
        headers=headers,
    )
    plan = created.json()["data"]
    version_id = plan["versions"][0]["id"]
    day = await client.post(
        f"/api/v1/nutrition/plans/{plan['id']}/versions/{version_id}/days",
        json={"dayNumber": 1},
        headers=headers,
    )
    meal = await client.post(
        f"/api/v1/nutrition/plans/{plan['id']}/versions/{version_id}/days/{day.json()['data']['id']}/meals",
        json={"mealCode": "LUNCH"},
        headers=headers,
    )
    # The primary item is safe rice...
    item = await client.post(
        f"/api/v1/nutrition/plans/{plan['id']}/versions/{version_id}/meals/{meal.json()['data']['id']}/items",
        json={"itemType": "FOOD", "foodCatalogueItemId": str(RICE_ID), "quantity": "200", "quantityUnitCode": "G"},
        headers=headers,
    )
    assert item.status_code == 200, item.text
    item_id = item.json()["data"]["id"]

    clean = await _validate(client, headers, plan["id"], version_id)
    assert clean["status"] in {"PASSED", "PASSED_WITH_WARNINGS"}

    # ...but the swap the patient is invited to make is not.
    alternative = await client.post(
        f"/api/v1/nutrition/plans/{plan['id']}/versions/{version_id}/items/{item_id}/alternatives",
        json={"itemType": "FOOD", "foodCatalogueItemId": str(PEANUT_ID), "quantity": "30", "quantityUnitCode": "G"},
        headers=headers,
    )
    assert alternative.status_code == 200, alternative.text

    run = await _validate(client, headers, plan["id"], version_id)
    assert run["status"] == "FAILED"
    codes = {f["findingCode"] for f in run["findings"]}
    assert "PLAN_ALTERNATIVE_ALLERGEN_CONFLICT" in codes


async def test_withdrawing_a_published_version_clears_the_plans_current_publication(client, session_factory):
    ctx = await _plan_with_one_meal(client, session_factory, email_prefix="plan12")
    plan_id, version_id, headers = ctx["plan"]["id"], ctx["version_id"], ctx["headers"]

    await _validate(client, headers, plan_id, version_id)
    await client.post(f"/api/v1/nutrition/plans/{plan_id}/versions/{version_id}/publish", headers=headers)

    missing_reason = await client.post(
        f"/api/v1/nutrition/plans/{plan_id}/versions/{version_id}/withdraw", json={}, headers=headers
    )
    assert missing_reason.status_code == 422  # reasonCode is required by the schema

    withdrawn = await client.post(
        f"/api/v1/nutrition/plans/{plan_id}/versions/{version_id}/withdraw",
        json={"reasonCode": "SAFETY_CONCERN"},
        headers=headers,
    )
    assert withdrawn.status_code == 200, withdrawn.text
    assert withdrawn.json()["data"]["status"] == "WITHDRAWN"
    assert withdrawn.json()["data"]["withdrawalReasonCode"] == "SAFETY_CONCERN"

    plan = await client.get(f"/api/v1/nutrition/plans/{plan_id}", headers=headers)
    # No current publication: the engagement has no plan in force until a new
    # one is published. WITHDRAWN is deliberately distinct from SUPERSEDED.
    assert plan.json()["data"]["publishedVersionId"] is None


async def test_an_empty_plan_fails_validation_with_errors(client, session_factory):
    _, provider_id, headers = await _nutritionist(session_factory, email="plan13-n@example.com")
    patient_id, _ = await _patient(session_factory, email="plan13-p@example.com")
    engagement = await _create_engagement(client, headers, patient_id=patient_id, nutritionist_id=provider_id)

    created = await client.post(
        f"/api/v1/nutrition/engagements/{engagement['id']}/plans",
        json={"title": "Empty", "planType": "MEAL_PLAN", "durationDays": 3},
        headers=headers,
    )
    plan = created.json()["data"]
    version_id = plan["versions"][0]["id"]

    run = await _validate(client, headers, plan["id"], version_id)
    assert run["status"] == "FAILED"
    assert run["errorCount"] >= 1
    assert "PLAN_HAS_NO_DAYS" in {f["findingCode"] for f in run["findings"]}

    resp = await client.post(f"/api/v1/nutrition/plans/{plan['id']}/versions/{version_id}/publish", headers=headers)
    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "NUTRITION_PLAN_VALIDATION_FAILED"


async def test_the_patient_can_read_their_own_plan_but_a_stranger_cannot(client, session_factory):
    ctx = await _plan_with_one_meal(client, session_factory, email_prefix="plan14")

    mine = await client.get(f"/api/v1/nutrition/plans/{ctx['plan']['id']}", headers=ctx["patient_headers"])
    assert mine.status_code == 200, mine.text
    assert mine.json()["data"]["id"] == ctx["plan"]["id"]

    _, stranger_headers = await _patient(session_factory, email="plan14-stranger@example.com")
    theirs = await client.get(f"/api/v1/nutrition/plans/{ctx['plan']['id']}", headers=stranger_headers)
    # 404, not 403 — a stranger learns nothing about whether the plan exists.
    assert theirs.status_code == 404
    assert theirs.json()["error"]["code"] == "NUTRITION_ENGAGEMENT_NOT_FOUND"


async def test_validation_runs_are_append_only_history(client, session_factory):
    ctx = await _plan_with_one_meal(client, session_factory, email_prefix="plan15")
    plan_id, version_id, headers = ctx["plan"]["id"], ctx["version_id"], ctx["headers"]

    first = await _validate(client, headers, plan_id, version_id)
    second = await _validate(client, headers, plan_id, version_id)

    assert first["runNumber"] == 1
    assert second["runNumber"] == 2
    assert first["id"] != second["id"]

    # The earlier run stays readable — "what did we know when we published?"
    fetched = await client.get(f"/api/v1/nutrition/plans/{plan_id}/validation-runs/{first['id']}", headers=headers)
    assert fetched.status_code == 200, fetched.text
    assert fetched.json()["data"]["runNumber"] == 1


async def test_back_office_review_queue_lists_submitted_versions(client, session_factory):
    """The consumer `submit_for_review` never had (handoff item 1's
    "no reviewer routing" note): `list_pending_review` existed on the
    repository and nothing called it, so a submitted version was invisible
    to anyone outside the engagement that produced it.
    """
    ctx = await _plan_with_one_meal(client, session_factory, email_prefix="queue1")
    plan_id, version_id, headers = ctx["plan"]["id"], ctx["version_id"], ctx["headers"]
    bo_headers = await _back_office(session_factory, email="queue1-bo@example.com")

    await _validate(client, headers, plan_id, version_id)

    before = await client.get("/api/v1/back-office/nutrition/plan-versions/pending-review", headers=bo_headers)
    assert before.status_code == 200, before.text
    assert version_id not in [row["planVersionId"] for row in before.json()["data"]["items"]]

    submitted = await client.post(f"/api/v1/nutrition/plans/{plan_id}/versions/{version_id}/submit", headers=headers)
    assert submitted.status_code == 200, submitted.text
    assert submitted.json()["data"]["status"] == "PENDING_REVIEW"

    after = await client.get("/api/v1/back-office/nutrition/plan-versions/pending-review", headers=bo_headers)
    assert after.status_code == 200, after.text
    row = next(r for r in after.json()["data"]["items"] if r["planVersionId"] == version_id)
    # A queue row has to identify itself: version id alone names no plan,
    # no engagement, and no submitter.
    assert row["planId"] == plan_id
    assert row["planNumber"] == ctx["plan"]["planNumber"]
    assert row["engagementId"] == ctx["engagement"]["id"]
    assert row["versionNumber"] == 1
    assert row["validationStatus"] in {"PASSED", "PASSED_WITH_WARNINGS"}
    assert row["submittedAt"] is not None
    assert after.json()["data"]["meta"]["total"] >= 1

    # Deciding still runs through the engagement-scoped `review` path, so a
    # reviewer outside the engagement cannot approve what the queue shows.
    _, _, stranger_headers = await _nutritionist(session_factory, email="queue1-stranger@example.com")
    denied = await client.post(
        f"/api/v1/nutrition/plans/{plan_id}/versions/{version_id}/review",
        json={"decision": "APPROVE"},
        headers=stranger_headers,
    )
    assert denied.status_code in {403, 404}, denied.text

    # Once decided, the version leaves the queue.
    approved = await client.post(
        f"/api/v1/nutrition/plans/{plan_id}/versions/{version_id}/review",
        json={"decision": "APPROVE"},
        headers=headers,
    )
    assert approved.status_code == 200, approved.text

    final = await client.get("/api/v1/back-office/nutrition/plan-versions/pending-review", headers=bo_headers)
    assert version_id not in [row["planVersionId"] for row in final.json()["data"]["items"]]


async def test_review_queue_requires_a_back_office_permission(client, session_factory):
    _, _, headers = await _nutritionist(session_factory, email="queue2-n@example.com")
    resp = await client.get("/api/v1/back-office/nutrition/plan-versions/pending-review", headers=headers)
    assert resp.status_code == 403, resp.text
