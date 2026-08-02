"""Version cloning (spec sections 8.3, 21.7)."""

from __future__ import annotations

import asyncio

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


async def _published_version(client, headers, session_factory, user_id):
    """`headers` (the template's author) drives creation, submission and
    publication; approval is done by a second, distinct actor since
    maker-checker (spec 5.4) forbids an author approving their own work.
    """
    template_id, version_id = await make_screening_template(session_factory, actor_id=user_id)
    await add_minimal_valid_content(session_factory, version_id)
    submit = await client.post(
        f"/api/v1/screening-definitions/versions/{version_id}/submit-review", json={}, headers=headers
    )
    assert submit.status_code == 200, submit.text

    _approver_id, approver_headers = await _admin(session_factory)
    approve = await client.post(
        f"/api/v1/screening-definitions/versions/{version_id}/approve", json={}, headers=approver_headers
    )
    assert approve.status_code == 200, approve.text

    publish = await client.post(
        f"/api/v1/screening-definitions/versions/{version_id}/publish", json={}, headers=headers
    )
    assert publish.status_code == 200, publish.text
    return template_id, version_id


async def test_clone_published_version(client, session_factory):
    user_id, headers = await _admin(session_factory)
    template_id, version_id = await _published_version(client, headers, session_factory, user_id)

    r = await client.post(
        f"/api/v1/screening-definitions/versions/{version_id}/clone",
        json={"changeSummary": "Add red-flag question."},
        headers=headers,
    )
    assert r.status_code == 200, r.text
    clone = r.json()["data"]
    assert clone["versionNumber"] == 2
    assert clone["status"] == "DRAFT"
    assert clone["id"] != version_id

    detail = await client.get(f"/api/v1/screening-definitions/versions/{clone['id']}", headers=headers)
    assert detail.status_code == 200, detail.text
    body = detail.json()["data"]
    # Stable question codes preserved verbatim.
    assert body["sections"][0]["code"] == "MAIN"
    assert body["sections"][0]["questions"][0]["code"] == "HAS_SYMPTOM"
    # New row ids issued for the clone.
    assert body["sections"][0]["id"] != version_id


async def test_clone_remaps_visibility_rule_target_id(client, session_factory):
    user_id, headers = await _admin(session_factory)
    template_id, version_id = await make_screening_template(session_factory, actor_id=user_id)
    section = (
        await client.post(
            f"/api/v1/screening-definitions/versions/{version_id}/sections",
            json={"code": "MAIN", "title": {"en": "Main"}, "displayOrder": 1},
            headers=headers,
        )
    ).json()["data"]["id"]
    # Q1's id is never referenced directly below — only its stable code
    # ("Q1", hardcoded in the visibility rule's expression) matters.
    await client.post(
        f"/api/v1/screening-definitions/sections/{section}/questions",
        json={"code": "Q1", "questionType": "YES_NO", "prompt": {"en": "Q1"}, "displayOrder": 1},
        headers=headers,
    )
    q2 = (
        await client.post(
            f"/api/v1/screening-definitions/sections/{section}/questions",
            json={"code": "Q2", "questionType": "SHORT_TEXT", "prompt": {"en": "Q2"}, "displayOrder": 2},
            headers=headers,
        )
    ).json()["data"]["id"]
    await client.post(
        f"/api/v1/screening-definitions/versions/{version_id}/visibility-rules",
        json={
            "targetType": "QUESTION",
            "targetId": q2,
            "expression": {
                "operator": "AND",
                "conditions": [{"sourceQuestionCode": "Q1", "comparison": "EQUALS", "value": True}],
            },
        },
        headers=headers,
    )

    clone = (
        await client.post(f"/api/v1/screening-definitions/versions/{version_id}/clone", json={}, headers=headers)
    ).json()["data"]
    detail = (await client.get(f"/api/v1/screening-definitions/versions/{clone['id']}", headers=headers)).json()["data"]

    cloned_q2_id = detail["sections"][0]["questions"][1]["id"]
    assert cloned_q2_id != q2  # fresh id issued
    assert len(detail["visibilityRules"]) == 1
    assert detail["visibilityRules"][0]["targetId"] == cloned_q2_id  # remapped, not the source version's q2


async def test_concurrent_clone_only_one_version_receives_each_number(client, session_factory):
    user_id, headers = await _admin(session_factory)
    template_id, version_id = await _published_version(client, headers, session_factory, user_id)

    results = await asyncio.gather(
        client.post(f"/api/v1/screening-definitions/versions/{version_id}/clone", json={}, headers=headers),
        client.post(f"/api/v1/screening-definitions/versions/{version_id}/clone", json={}, headers=headers),
        return_exceptions=True,
    )
    version_numbers = set()
    for result in results:
        if isinstance(result, Exception):
            continue
        if result.status_code == 200:
            version_numbers.add(result.json()["data"]["versionNumber"])
    # Whether one request failed outright or both succeeded, no two
    # successful clones may share the same version_number — the
    # database's ux_screening_template_version constraint is the actual
    # backstop (spec 21.7 "Concurrent clone").
    assert len(version_numbers) == len({r for r in results if not isinstance(r, Exception) and r.status_code == 200})
