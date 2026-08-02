"""Section and question/option authoring (spec sections 9, 10, 21.2, 21.3)."""

from __future__ import annotations

from tests.conftest import (
    SCREENING_DEFINITIONS_APPROVER_PERMISSIONS,
    add_minimal_valid_content,
    auth_header,
    make_screening_template,
    make_user_with_role,
    token_for,
)


async def _admin(session_factory):
    user_id = await make_user_with_role(session_factory, "PLATFORM_ADMIN")
    token = await token_for(user_id, ["PLATFORM_ADMIN"], SCREENING_DEFINITIONS_APPROVER_PERMISSIONS)
    return user_id, auth_header(token)


async def _draft_version(session_factory, user_id):
    _template_id, version_id = await make_screening_template(session_factory, actor_id=user_id)
    return version_id


# --- Sections -----------------------------------------------------------------


async def test_add_valid_section(client, session_factory):
    user_id, headers = await _admin(session_factory)
    version_id = await _draft_version(session_factory, user_id)

    r = await client.post(
        f"/api/v1/screening-definitions/versions/{version_id}/sections",
        json={"code": "CURRENT_SYMPTOMS", "title": {"en": "Current symptoms"}, "displayOrder": 10, "optional": False},
        headers=headers,
    )
    assert r.status_code == 200, r.text
    body = r.json()["data"]
    assert body["code"] == "CURRENT_SYMPTOMS"
    assert body["displayOrder"] == 10


async def test_duplicate_section_code_rejected(client, session_factory):
    user_id, headers = await _admin(session_factory)
    version_id = await _draft_version(session_factory, user_id)
    payload = {"code": "DEMOGRAPHICS", "title": {"en": "Demographics"}, "displayOrder": 1}
    r1 = await client.post(
        f"/api/v1/screening-definitions/versions/{version_id}/sections", json=payload, headers=headers
    )
    assert r1.status_code == 200, r1.text

    r2 = await client.post(
        f"/api/v1/screening-definitions/versions/{version_id}/sections",
        json={**payload, "displayOrder": 2},
        headers=headers,
    )
    assert r2.status_code == 409, r2.text
    assert r2.json()["error"]["code"] == "SCREENING_SECTION_CODE_ALREADY_EXISTS"


async def test_duplicate_display_order_rejected(client, session_factory):
    user_id, headers = await _admin(session_factory)
    version_id = await _draft_version(session_factory, user_id)
    await client.post(
        f"/api/v1/screening-definitions/versions/{version_id}/sections",
        json={"code": "SECTION_A", "title": {"en": "A"}, "displayOrder": 1},
        headers=headers,
    )
    r = await client.post(
        f"/api/v1/screening-definitions/versions/{version_id}/sections",
        json={"code": "SECTION_B", "title": {"en": "B"}, "displayOrder": 1},
        headers=headers,
    )
    assert r.status_code == 409, r.text
    assert r.json()["error"]["code"] == "SCREENING_SECTION_ORDER_CONFLICT"


async def test_edit_published_section_rejected(client, session_factory):
    user_id, headers = await _admin(session_factory)
    version_id = await _draft_version(session_factory, user_id)
    section_id, _question_id = await add_minimal_valid_content(session_factory, version_id)

    submit = await client.post(
        f"/api/v1/screening-definitions/versions/{version_id}/submit-review", json={}, headers=headers
    )
    assert submit.status_code == 200, submit.text
    assert submit.json()["data"]["status"] == "IN_REVIEW"

    # A different actor must approve — maker-checker (spec 5.4) forbids
    # the author approving their own work.
    _approver_id, approver_headers = await _admin(session_factory)
    approve = await client.post(
        f"/api/v1/screening-definitions/versions/{version_id}/approve", json={}, headers=approver_headers
    )
    assert approve.status_code == 200, approve.text

    publish = await client.post(
        f"/api/v1/screening-definitions/versions/{version_id}/publish", json={}, headers=headers
    )
    assert publish.status_code == 200, publish.text
    assert publish.json()["data"]["status"] == "PUBLISHED"

    r = await client.patch(
        f"/api/v1/screening-definitions/sections/{section_id}", json={"optional": True, "version": 0}, headers=headers
    )
    assert r.status_code == 409, r.text
    assert r.json()["error"]["code"] == "SCREENING_VERSION_NOT_EDITABLE"


# --- Questions ------------------------------------------------------------------


async def _section(client, headers, version_id, code="MAIN", display_order=1):
    r = await client.post(
        f"/api/v1/screening-definitions/versions/{version_id}/sections",
        json={"code": code, "title": {"en": code}, "displayOrder": display_order},
        headers=headers,
    )
    assert r.status_code == 200, r.text
    return r.json()["data"]["id"]


async def test_add_valid_yes_no_question(client, session_factory):
    user_id, headers = await _admin(session_factory)
    version_id = await _draft_version(session_factory, user_id)
    section_id = await _section(client, headers, version_id)

    r = await client.post(
        f"/api/v1/screening-definitions/sections/{section_id}/questions",
        json={
            "code": "CHEST_PAIN",
            "questionType": "YES_NO",
            "prompt": {"en": "Chest pain?"},
            "required": True,
            "displayOrder": 1,
        },
        headers=headers,
    )
    assert r.status_code == 200, r.text
    body = r.json()["data"]
    assert body["code"] == "CHEST_PAIN"
    assert body["questionType"] == "YES_NO"


async def test_choice_question_without_enough_options_fails_validation(client, session_factory):
    user_id, headers = await _admin(session_factory)
    version_id = await _draft_version(session_factory, user_id)
    section_id = await _section(client, headers, version_id)
    q = await client.post(
        f"/api/v1/screening-definitions/sections/{section_id}/questions",
        json={"code": "SEVERITY", "questionType": "SINGLE_CHOICE", "prompt": {"en": "Severity?"}, "displayOrder": 1},
        headers=headers,
    )
    assert q.status_code == 200, q.text
    question_id = q.json()["data"]["id"]

    await client.post(
        f"/api/v1/screening-definitions/questions/{question_id}/options",
        json={"valueCode": "MILD", "label": {"en": "Mild"}, "displayOrder": 1},
        headers=headers,
    )

    validate = await client.post(f"/api/v1/screening-definitions/versions/{version_id}/validate", headers=headers)
    assert validate.status_code == 200, validate.text
    body = validate.json()["data"]
    assert body["valid"] is False
    assert any(e["code"] == "SCREENING_OPTION_INVALID" for e in body["errors"])


async def test_invalid_question_type_rejected(client, session_factory):
    user_id, headers = await _admin(session_factory)
    version_id = await _draft_version(session_factory, user_id)
    section_id = await _section(client, headers, version_id)
    r = await client.post(
        f"/api/v1/screening-definitions/sections/{section_id}/questions",
        json={"code": "BAD", "questionType": "NOT_A_TYPE", "prompt": {"en": "x"}, "displayOrder": 1},
        headers=headers,
    )
    assert r.status_code == 422, r.text
    assert r.json()["error"]["code"] == "SCREENING_QUESTION_TYPE_INVALID"


async def test_duplicate_question_code_rejected(client, session_factory):
    user_id, headers = await _admin(session_factory)
    version_id = await _draft_version(session_factory, user_id)
    section_id = await _section(client, headers, version_id)
    payload = {"code": "DUP", "questionType": "YES_NO", "prompt": {"en": "x"}, "displayOrder": 1}
    r1 = await client.post(
        f"/api/v1/screening-definitions/sections/{section_id}/questions", json=payload, headers=headers
    )
    assert r1.status_code == 200, r1.text
    r2 = await client.post(
        f"/api/v1/screening-definitions/sections/{section_id}/questions",
        json={**payload, "displayOrder": 2},
        headers=headers,
    )
    assert r2.status_code == 409, r2.text
    assert r2.json()["error"]["code"] == "SCREENING_QUESTION_CODE_ALREADY_EXISTS"


async def test_delete_question_referenced_by_rule_is_blocked(client, session_factory):
    user_id, headers = await _admin(session_factory)
    version_id = await _draft_version(session_factory, user_id)
    section_id = await _section(client, headers, version_id)
    q1 = (
        await client.post(
            f"/api/v1/screening-definitions/sections/{section_id}/questions",
            json={"code": "HAS_MED", "questionType": "YES_NO", "prompt": {"en": "On medication?"}, "displayOrder": 1},
            headers=headers,
        )
    ).json()["data"]["id"]
    q2 = (
        await client.post(
            f"/api/v1/screening-definitions/sections/{section_id}/questions",
            json={
                "code": "MED_NAME",
                "questionType": "SHORT_TEXT",
                "prompt": {"en": "Which medication?"},
                "displayOrder": 2,
            },
            headers=headers,
        )
    ).json()["data"]["id"]

    rule = await client.post(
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
    assert rule.status_code == 200, rule.text

    r = await client.delete(f"/api/v1/screening-definitions/questions/{q1}", headers=headers)
    assert r.status_code == 409, r.text
    assert r.json()["error"]["code"] == "SCREENING_QUESTION_REFERENCED_BY_RULE"


async def test_reorder_questions(client, session_factory):
    user_id, headers = await _admin(session_factory)
    version_id = await _draft_version(session_factory, user_id)
    section_id = await _section(client, headers, version_id)
    ids = []
    for i, code in enumerate(["Q1", "Q2", "Q3"]):
        q = await client.post(
            f"/api/v1/screening-definitions/sections/{section_id}/questions",
            json={"code": code, "questionType": "YES_NO", "prompt": {"en": code}, "displayOrder": i + 1},
            headers=headers,
        )
        ids.append(q.json()["data"]["id"])

    r = await client.put(
        f"/api/v1/screening-definitions/sections/{section_id}/questions/order",
        json={"orderedQuestionIds": list(reversed(ids))},
        headers=headers,
    )
    assert r.status_code == 200, r.text
    body = r.json()["data"]
    assert [q["id"] for q in body] == list(reversed(ids))


async def test_add_option_to_choice_question(client, session_factory):
    user_id, headers = await _admin(session_factory)
    version_id = await _draft_version(session_factory, user_id)
    section_id = await _section(client, headers, version_id)
    q = await client.post(
        f"/api/v1/screening-definitions/sections/{section_id}/questions",
        json={"code": "SEVERITY", "questionType": "SINGLE_CHOICE", "prompt": {"en": "Severity?"}, "displayOrder": 1},
        headers=headers,
    )
    question_id = q.json()["data"]["id"]

    r = await client.post(
        f"/api/v1/screening-definitions/questions/{question_id}/options",
        json={"valueCode": "SEVERE", "label": {"en": "Severe"}, "displayOrder": 1, "scoreValue": 3},
        headers=headers,
    )
    assert r.status_code == 200, r.text
    assert r.json()["data"]["valueCode"] == "SEVERE"


async def test_add_option_to_non_choice_question_rejected(client, session_factory):
    user_id, headers = await _admin(session_factory)
    version_id = await _draft_version(session_factory, user_id)
    section_id = await _section(client, headers, version_id)
    q = await client.post(
        f"/api/v1/screening-definitions/sections/{section_id}/questions",
        json={"code": "NOTE", "questionType": "SHORT_TEXT", "prompt": {"en": "Note"}, "displayOrder": 1},
        headers=headers,
    )
    question_id = q.json()["data"]["id"]

    r = await client.post(
        f"/api/v1/screening-definitions/questions/{question_id}/options",
        json={"valueCode": "X", "label": {"en": "X"}, "displayOrder": 1},
        headers=headers,
    )
    assert r.status_code == 422, r.text
    assert r.json()["error"]["code"] == "SCREENING_OPTION_INVALID"
