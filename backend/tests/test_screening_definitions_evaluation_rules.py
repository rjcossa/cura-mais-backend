"""Evaluation and emergency rule authoring (spec sections 13, 21.6)."""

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
    for i, code in enumerate(["CHEST_PAIN", "SHORTNESS_OF_BREATH"]):
        await client.post(
            f"/api/v1/screening-definitions/sections/{section}/questions",
            json={"code": code, "questionType": "YES_NO", "prompt": {"en": code}, "displayOrder": i + 1},
            headers=headers,
        )
    return version_id


EMERGENCY_CONDITIONS = {
    "operator": "AND",
    "conditions": [
        {"sourceType": "ANSWER", "sourceCode": "CHEST_PAIN", "comparison": "EQUALS", "value": True},
        {"sourceType": "ANSWER", "sourceCode": "SHORTNESS_OF_BREATH", "comparison": "EQUALS", "value": True},
    ],
}


async def test_create_emergency_rule_with_conditions_and_actions_stored(client, session_factory):
    user_id, headers = await _admin(session_factory)
    version_id = await _version_with_two_questions(client, headers, session_factory, user_id)

    r = await client.post(
        f"/api/v1/screening-definitions/versions/{version_id}/evaluation-rules",
        json={
            "code": "CHEST_PAIN_EMERGENCY",
            "name": "Chest pain emergency rule",
            "priority": 1000,
            "ruleCategory": "EMERGENCY",
            "stopProcessingOnMatch": True,
            "conditions": EMERGENCY_CONDITIONS,
            "actions": [
                {"actionType": "SET_PRIORITY", "configuration": {"priority": "EMERGENCY"}},
                {"actionType": "ADD_FLAG", "configuration": {"flagCode": "POSSIBLE_EMERGENCY"}},
                {"actionType": "BLOCK_BOOKING", "configuration": {"reasonCode": "EMERGENCY_GUIDANCE_REQUIRED"}},
                {"actionType": "REQUIRE_EMERGENCY_ACKNOWLEDGEMENT", "configuration": {}},
            ],
        },
        headers=headers,
    )
    assert r.status_code == 200, r.text
    body = r.json()["data"]
    assert body["ruleCategory"] == "EMERGENCY"
    assert body["conditions"]["operator"] == "AND"
    assert len(body["actions"]) == 4
    assert {a["actionType"] for a in body["actions"]} == {
        "SET_PRIORITY",
        "ADD_FLAG",
        "BLOCK_BOOKING",
        "REQUIRE_EMERGENCY_ACKNOWLEDGEMENT",
    }


async def test_emergency_rule_without_acknowledgement_action_rejected(client, session_factory):
    user_id, headers = await _admin(session_factory)
    version_id = await _version_with_two_questions(client, headers, session_factory, user_id)

    r = await client.post(
        f"/api/v1/screening-definitions/versions/{version_id}/evaluation-rules",
        json={
            "code": "CHEST_PAIN_EMERGENCY",
            "name": "Chest pain emergency rule",
            "priority": 1000,
            "ruleCategory": "EMERGENCY",
            "conditions": EMERGENCY_CONDITIONS,
            "actions": [{"actionType": "SET_PRIORITY", "configuration": {"priority": "EMERGENCY"}}],
        },
        headers=headers,
    )
    assert r.status_code == 422, r.text
    assert r.json()["error"]["code"] == "SCREENING_EMERGENCY_RULE_REQUIRED"


async def test_unknown_question_reference_rejected(client, session_factory):
    user_id, headers = await _admin(session_factory)
    version_id = await _version_with_two_questions(client, headers, session_factory, user_id)

    r = await client.post(
        f"/api/v1/screening-definitions/versions/{version_id}/evaluation-rules",
        json={
            "code": "BAD_RULE",
            "name": "Bad rule",
            "ruleCategory": "STANDARD",
            "conditions": {
                "operator": "AND",
                "conditions": [
                    {"sourceType": "ANSWER", "sourceCode": "DOES_NOT_EXIST", "comparison": "EQUALS", "value": True}
                ],
            },
            "actions": [{"actionType": "SET_PRIORITY", "configuration": {"priority": "STANDARD"}}],
        },
        headers=headers,
    )
    assert r.status_code == 422, r.text
    assert r.json()["error"]["code"] == "SCREENING_EVALUATION_RULE_INVALID"


async def test_duplicate_rule_code_rejected(client, session_factory):
    user_id, headers = await _admin(session_factory)
    version_id = await _version_with_two_questions(client, headers, session_factory, user_id)
    payload = {
        "code": "DUP_RULE",
        "name": "Rule",
        "ruleCategory": "STANDARD",
        "conditions": {
            "operator": "AND",
            "conditions": [{"sourceType": "ANSWER", "sourceCode": "CHEST_PAIN", "comparison": "EQUALS", "value": True}],
        },
        "actions": [{"actionType": "SET_PRIORITY", "configuration": {"priority": "STANDARD"}}],
    }
    r1 = await client.post(
        f"/api/v1/screening-definitions/versions/{version_id}/evaluation-rules", json=payload, headers=headers
    )
    assert r1.status_code == 200, r1.text
    r2 = await client.post(
        f"/api/v1/screening-definitions/versions/{version_id}/evaluation-rules", json=payload, headers=headers
    )
    assert r2.status_code == 422, r2.text
    assert r2.json()["error"]["code"] == "SCREENING_EVALUATION_RULE_INVALID"


async def test_priority_ordering_sorts_higher_priority_first(client, session_factory):
    user_id, headers = await _admin(session_factory)
    version_id = await _version_with_two_questions(client, headers, session_factory, user_id)
    base_condition = {
        "operator": "AND",
        "conditions": [{"sourceType": "ANSWER", "sourceCode": "CHEST_PAIN", "comparison": "EQUALS", "value": True}],
    }
    action = [{"actionType": "SET_PRIORITY", "configuration": {"priority": "STANDARD"}}]

    for code, priority in [("LOW_PRI", 10), ("HIGH_PRI", 1000), ("MID_PRI", 500)]:
        r = await client.post(
            f"/api/v1/screening-definitions/versions/{version_id}/evaluation-rules",
            json={
                "code": code,
                "name": code,
                "ruleCategory": "STANDARD",
                "priority": priority,
                "conditions": base_condition,
                "actions": action,
            },
            headers=headers,
        )
        assert r.status_code == 200, r.text

    detail = await client.get(f"/api/v1/screening-definitions/versions/{version_id}", headers=headers)
    assert detail.status_code == 200, detail.text
    codes = [r["code"] for r in detail.json()["data"]["evaluationRules"]]
    assert codes == ["HIGH_PRI", "MID_PRI", "LOW_PRI"]
