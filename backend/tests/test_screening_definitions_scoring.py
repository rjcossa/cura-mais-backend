"""Scoring dimension and scoring rule authoring (spec sections 12, 21.5)."""

from __future__ import annotations

from tests.conftest import (
    SCREENING_DEFINITIONS_APPROVER_PERMISSIONS,
    auth_header,
    make_screening_template,
    make_user_with_role,
    token_for,
)


async def _admin(session_factory):
    user_id = await make_user_with_role(session_factory, "PLATFORM_ADMIN")
    token = await token_for(user_id, ["PLATFORM_ADMIN"], SCREENING_DEFINITIONS_APPROVER_PERMISSIONS)
    return user_id, auth_header(token)


async def _version_with_question(client, headers, session_factory, user_id):
    _template_id, version_id = await make_screening_template(session_factory, actor_id=user_id)
    section = (
        await client.post(
            f"/api/v1/screening-definitions/versions/{version_id}/sections",
            json={"code": "MAIN", "title": {"en": "Main"}, "displayOrder": 1},
            headers=headers,
        )
    ).json()["data"]["id"]
    q = (
        await client.post(
            f"/api/v1/screening-definitions/sections/{section}/questions",
            json={
                "code": "SYMPTOM_SEVERITY",
                "questionType": "SINGLE_CHOICE",
                "prompt": {"en": "Severity?"},
                "displayOrder": 1,
            },
            headers=headers,
        )
    ).json()["data"]["id"]
    return version_id, q


async def test_create_scoring_dimension_with_valid_range(client, session_factory):
    user_id, headers = await _admin(session_factory)
    version_id, _q = await _version_with_question(client, headers, session_factory, user_id)

    r = await client.post(
        f"/api/v1/screening-definitions/versions/{version_id}/scoring-dimensions",
        json={"code": "URGENCY_SCORE", "name": "Urgency score", "minimumScore": 0, "maximumScore": 20},
        headers=headers,
    )
    assert r.status_code == 200, r.text
    body = r.json()["data"]
    assert body["code"] == "URGENCY_SCORE"
    assert body["minimumScore"] == 0
    assert body["maximumScore"] == 20


async def test_score_rule_referencing_missing_question_rejected(client, session_factory):
    user_id, headers = await _admin(session_factory)
    version_id, _q = await _version_with_question(client, headers, session_factory, user_id)
    dimension = (
        await client.post(
            f"/api/v1/screening-definitions/versions/{version_id}/scoring-dimensions",
            json={"code": "URGENCY_SCORE", "name": "Urgency score"},
            headers=headers,
        )
    ).json()["data"]["id"]

    r = await client.post(
        f"/api/v1/screening-definitions/scoring-dimensions/{dimension}/rules",
        json={"questionCode": "DOES_NOT_EXIST", "answerMatcher": {"operator": "EQUALS", "value": "SEVERE"}, "score": 3},
        headers=headers,
    )
    assert r.status_code == 422, r.text
    assert r.json()["error"]["code"] == "SCREENING_SCORING_RULE_INVALID"


async def test_valid_scoring_rule_is_explainable(client, session_factory):
    user_id, headers = await _admin(session_factory)
    version_id, _q = await _version_with_question(client, headers, session_factory, user_id)
    dimension = (
        await client.post(
            f"/api/v1/screening-definitions/versions/{version_id}/scoring-dimensions",
            json={"code": "URGENCY_SCORE", "name": "Urgency score"},
            headers=headers,
        )
    ).json()["data"]["id"]

    r = await client.post(
        f"/api/v1/screening-definitions/scoring-dimensions/{dimension}/rules",
        json={
            "questionCode": "SYMPTOM_SEVERITY",
            "answerMatcher": {"operator": "EQUALS", "value": "SEVERE"},
            "score": 3,
        },
        headers=headers,
    )
    assert r.status_code == 200, r.text
    body = r.json()["data"]
    # Explainability: the source question and matching condition are
    # both recoverable from the stored rule (spec 21.5).
    assert body["questionCode"] == "SYMPTOM_SEVERITY"
    assert body["answerMatcher"] == {"operator": "EQUALS", "value": "SEVERE"}
    assert body["score"] == 3


async def test_invalid_score_range_rejected(client, session_factory):
    user_id, headers = await _admin(session_factory)
    version_id, _q = await _version_with_question(client, headers, session_factory, user_id)

    r = await client.post(
        f"/api/v1/screening-definitions/versions/{version_id}/scoring-dimensions",
        json={"code": "BAD_RANGE", "name": "Bad range", "minimumScore": 10, "maximumScore": 5},
        headers=headers,
    )
    assert r.status_code == 422, r.text
    assert r.json()["error"]["code"] == "SCREENING_TEMPLATE_INVALID"
