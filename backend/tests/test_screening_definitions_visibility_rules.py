"""Visibility-rule authoring API tests (spec sections 11, 21.4) —
complements the pure `domain/rule.py` unit tests in
`test_screening_definitions_rule_engine.py` by exercising the full
HTTP -> service -> repository path.
"""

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


async def _version_with_two_questions(client, headers, session_factory, user_id):
    _template_id, version_id = await make_screening_template(session_factory, actor_id=user_id)
    section = (
        await client.post(
            f"/api/v1/screening-definitions/versions/{version_id}/sections",
            json={"code": "MAIN", "title": {"en": "Main"}, "displayOrder": 1},
            headers=headers,
        )
    ).json()["data"]["id"]
    q1 = (
        await client.post(
            f"/api/v1/screening-definitions/sections/{section}/questions",
            json={"code": "HAS_MED", "questionType": "YES_NO", "prompt": {"en": "On medication?"}, "displayOrder": 1},
            headers=headers,
        )
    ).json()["data"]["id"]
    q2 = (
        await client.post(
            f"/api/v1/screening-definitions/sections/{section}/questions",
            json={
                "code": "MED_NAME",
                "questionType": "SHORT_TEXT",
                "prompt": {"en": "Which medication?"},
                "displayOrder": 2,
            },
            headers=headers,
        )
    ).json()["data"]["id"]
    return version_id, q1, q2


async def test_valid_earlier_question_dependency_accepted(client, session_factory):
    user_id, headers = await _admin(session_factory)
    version_id, q1, q2 = await _version_with_two_questions(client, headers, session_factory, user_id)

    r = await client.post(
        f"/api/v1/screening-definitions/versions/{version_id}/visibility-rules",
        json={
            "targetType": "QUESTION",
            "targetId": q2,
            "expression": {
                "operator": "AND",
                "conditions": [{"sourceQuestionCode": "HAS_MED", "comparison": "EQUALS", "value": True}],
            },
        },
        headers=headers,
    )
    assert r.status_code == 200, r.text
    assert r.json()["data"]["targetId"] == q2


async def test_dependency_on_later_question_rejected(client, session_factory):
    user_id, headers = await _admin(session_factory)
    version_id, q1, q2 = await _version_with_two_questions(client, headers, session_factory, user_id)

    # q1 (HAS_MED, order 1) depending on q2 (MED_NAME, order 2) is backwards.
    r = await client.post(
        f"/api/v1/screening-definitions/versions/{version_id}/visibility-rules",
        json={
            "targetType": "QUESTION",
            "targetId": q1,
            "expression": {
                "operator": "AND",
                "conditions": [{"sourceQuestionCode": "MED_NAME", "comparison": "EQUALS", "value": "x"}],
            },
        },
        headers=headers,
    )
    assert r.status_code == 422, r.text
    assert r.json()["error"]["code"] == "SCREENING_VISIBILITY_RULE_INVALID"


async def test_type_mismatch_rejected(client, session_factory):
    user_id, headers = await _admin(session_factory)
    version_id, q1, q2 = await _version_with_two_questions(client, headers, session_factory, user_id)

    # GREATER_THAN against a YES_NO source question is a type mismatch.
    r = await client.post(
        f"/api/v1/screening-definitions/versions/{version_id}/visibility-rules",
        json={
            "targetType": "QUESTION",
            "targetId": q2,
            "expression": {
                "operator": "AND",
                "conditions": [{"sourceQuestionCode": "HAS_MED", "comparison": "GREATER_THAN", "value": 1}],
            },
        },
        headers=headers,
    )
    assert r.status_code == 422, r.text
    assert r.json()["error"]["code"] == "SCREENING_VISIBILITY_RULE_INVALID"


async def test_unknown_source_question_rejected(client, session_factory):
    user_id, headers = await _admin(session_factory)
    version_id, q1, q2 = await _version_with_two_questions(client, headers, session_factory, user_id)

    r = await client.post(
        f"/api/v1/screening-definitions/versions/{version_id}/visibility-rules",
        json={
            "targetType": "QUESTION",
            "targetId": q2,
            "expression": {
                "operator": "AND",
                "conditions": [{"sourceQuestionCode": "DOES_NOT_EXIST", "comparison": "EQUALS", "value": True}],
            },
        },
        headers=headers,
    )
    assert r.status_code == 422, r.text
    assert r.json()["error"]["code"] == "SCREENING_VISIBILITY_RULE_INVALID"
