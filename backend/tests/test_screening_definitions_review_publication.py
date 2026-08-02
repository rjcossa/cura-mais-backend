"""Review submission, maker-checker approval/rejection, and
publication/retirement (spec sections 5, 8.5-8.9, 21.8, 21.9).
"""

from __future__ import annotations

from tests.conftest import (
    SCREENING_DEFINITIONS_APPROVER_PERMISSIONS,
    SCREENING_DEFINITIONS_REVIEWER_PERMISSIONS,
    add_minimal_valid_content,
    auth_header,
    make_screening_template,
    make_user_with_role,
    token_for,
)


async def _user(session_factory, role: str, permissions: list[str]):
    user_id = await make_user_with_role(session_factory, role)
    token = await token_for(user_id, [role], permissions)
    return user_id, auth_header(token)


async def _approver(session_factory):
    return await _user(session_factory, "BACK_OFFICE_APPROVER", SCREENING_DEFINITIONS_APPROVER_PERMISSIONS)


async def _reviewer(session_factory):
    return await _user(session_factory, "BACK_OFFICE_REVIEWER", SCREENING_DEFINITIONS_REVIEWER_PERMISSIONS)


# --- Submission -----------------------------------------------------------------


async def test_submit_valid_version_becomes_in_review(client, session_factory):
    author_id, headers = await _approver(session_factory)
    _template_id, version_id = await make_screening_template(session_factory, actor_id=author_id)
    await add_minimal_valid_content(session_factory, version_id)

    r = await client.post(
        f"/api/v1/screening-definitions/versions/{version_id}/submit-review", json={}, headers=headers
    )
    assert r.status_code == 200, r.text
    assert r.json()["data"]["status"] == "IN_REVIEW"


async def test_submit_invalid_version_stays_draft(client, session_factory):
    author_id, headers = await _approver(session_factory)
    _template_id, version_id = await make_screening_template(session_factory, actor_id=author_id)
    # No sections/questions added — must fail validation.

    r = await client.post(
        f"/api/v1/screening-definitions/versions/{version_id}/submit-review", json={}, headers=headers
    )
    assert r.status_code == 200, r.text
    body = r.json()["data"]
    assert body["status"] == "DRAFT"
    assert body["validationStatus"]["valid"] is False
    assert body["validationStatus"]["errors"]


# --- Version content (emergency disclaimer, introduction/completion text) ---------


async def test_emergency_rule_without_disclaimer_fails_validation_until_set(client, session_factory):
    author_id, headers = await _approver(session_factory)
    _template_id, version_id = await make_screening_template(session_factory, actor_id=author_id)
    await add_minimal_valid_content(session_factory, version_id, emergency=True)
    # Overwrite the disclaimer conftest's helper set directly, to exercise
    # the real endpoint end to end: clear it, confirm validation fails,
    # set it via the API, confirm validation then passes.
    from sqlalchemy import select

    from app.modules.screening_definitions.domain.models import ScreeningTemplateVersion

    async with session_factory() as session:
        version = (
            await session.execute(select(ScreeningTemplateVersion).where(ScreeningTemplateVersion.id == version_id))
        ).scalar_one()
        version.emergency_disclaimer_content = None
        await session.commit()

    missing = await client.post(f"/api/v1/screening-definitions/versions/{version_id}/validate", headers=headers)
    assert missing.status_code == 200, missing.text
    assert missing.json()["data"]["valid"] is False
    assert any(e["code"] == "SCREENING_EMERGENCY_RULE_REQUIRED" for e in missing.json()["data"]["errors"])

    detail = await client.get(f"/api/v1/screening-definitions/versions/{version_id}", headers=headers)
    current_version = detail.json()["data"]["version"]

    update = await client.patch(
        f"/api/v1/screening-definitions/versions/{version_id}",
        json={
            "emergencyDisclaimerContent": {"en": "This platform is not an emergency service."},
            "version": current_version,
        },
        headers=headers,
    )
    assert update.status_code == 200, update.text

    fixed = await client.post(f"/api/v1/screening-definitions/versions/{version_id}/validate", headers=headers)
    assert fixed.status_code == 200, fixed.text
    assert fixed.json()["data"]["valid"] is True


# --- Maker-checker ----------------------------------------------------------------


async def test_author_approving_own_template_is_maker_checker_violation(client, session_factory):
    author_id, headers = await _approver(session_factory)
    _template_id, version_id = await make_screening_template(session_factory, actor_id=author_id)
    await add_minimal_valid_content(session_factory, version_id)
    await client.post(f"/api/v1/screening-definitions/versions/{version_id}/submit-review", json={}, headers=headers)

    r = await client.post(f"/api/v1/screening-definitions/versions/{version_id}/approve", json={}, headers=headers)
    assert r.status_code == 403, r.text
    assert r.json()["error"]["code"] == "SCREENING_MAKER_CHECKER_VIOLATION"


async def test_different_approver_can_approve(client, session_factory):
    author_id, author_headers = await _reviewer(session_factory)
    _template_id, version_id = await make_screening_template(session_factory, actor_id=author_id)
    await add_minimal_valid_content(session_factory, version_id)
    await client.post(
        f"/api/v1/screening-definitions/versions/{version_id}/submit-review", json={}, headers=author_headers
    )

    _approver_id, approver_headers = await _approver(session_factory)
    r = await client.post(
        f"/api/v1/screening-definitions/versions/{version_id}/approve",
        json={"comments": "Looks good."},
        headers=approver_headers,
    )
    assert r.status_code == 200, r.text
    assert r.json()["data"]["status"] == "APPROVED"


async def test_reviewer_cannot_approve_maker_checker_permission_split(client, session_factory):
    """BACK_OFFICE_REVIEWER never receives SCREENING_TEMPLATE_APPROVE —
    the permission-level half of the maker-checker separation, mirroring
    Onboarding's own reviewer/approver split.
    """
    author_id, author_headers = await _approver(session_factory)
    _template_id, version_id = await make_screening_template(session_factory, actor_id=author_id)
    await add_minimal_valid_content(session_factory, version_id)
    await client.post(
        f"/api/v1/screening-definitions/versions/{version_id}/submit-review", json={}, headers=author_headers
    )

    _reviewer_id, reviewer_headers = await _reviewer(session_factory)
    r = await client.post(
        f"/api/v1/screening-definitions/versions/{version_id}/approve", json={}, headers=reviewer_headers
    )
    assert r.status_code == 403, r.text


async def test_reviewer_rejects_with_reason_and_comments_stored(client, session_factory):
    author_id, author_headers = await _approver(session_factory)
    _template_id, version_id = await make_screening_template(session_factory, actor_id=author_id)
    await add_minimal_valid_content(session_factory, version_id)
    await client.post(
        f"/api/v1/screening-definitions/versions/{version_id}/submit-review", json={}, headers=author_headers
    )

    _approver_id, approver_headers = await _approver(session_factory)
    r = await client.post(
        f"/api/v1/screening-definitions/versions/{version_id}/reject",
        json={"reasonCode": "EMERGENCY_RULE_INCOMPLETE", "comments": "Needs an emergency acknowledgement action."},
        headers=approver_headers,
    )
    assert r.status_code == 200, r.text
    assert r.json()["data"]["status"] == "REJECTED"

    status = await client.get(f"/api/v1/screening-definitions/versions/{version_id}/approval", headers=approver_headers)
    assert status.status_code == 200, status.text
    latest = status.json()["data"]["latest"]
    assert latest["decision"] == "REJECTED"
    assert latest["comments"] == "Needs an emergency acknowledgement action."


# --- Publication ------------------------------------------------------------------


async def _approved_version(client, session_factory):
    author_id, author_headers = await _reviewer(session_factory)
    _template_id, version_id = await make_screening_template(session_factory, actor_id=author_id)
    await add_minimal_valid_content(session_factory, version_id)
    await client.post(
        f"/api/v1/screening-definitions/versions/{version_id}/submit-review", json={}, headers=author_headers
    )
    _approver_id, approver_headers = await _approver(session_factory)
    await client.post(f"/api/v1/screening-definitions/versions/{version_id}/approve", json={}, headers=approver_headers)
    return version_id, approver_headers


async def test_publish_approved_version(client, session_factory):
    version_id, headers = await _approved_version(client, session_factory)

    r = await client.post(f"/api/v1/screening-definitions/versions/{version_id}/publish", json={}, headers=headers)
    assert r.status_code == 200, r.text
    body = r.json()["data"]
    assert body["status"] == "PUBLISHED"
    assert body["immutable"] is True


async def test_publish_without_approval_rejected(client, session_factory):
    author_id, headers = await _approver(session_factory)
    _template_id, version_id = await make_screening_template(
        session_factory, actor_id=author_id, requires_clinical_approval=True
    )
    await add_minimal_valid_content(session_factory, version_id)
    await client.post(f"/api/v1/screening-definitions/versions/{version_id}/submit-review", json={}, headers=headers)

    r = await client.post(f"/api/v1/screening-definitions/versions/{version_id}/publish", json={}, headers=headers)
    assert r.status_code == 409, r.text
    assert r.json()["error"]["code"] == "SCREENING_APPROVAL_REQUIRED"


async def test_publish_draft_without_clinical_approval_requirement_fast_path(client, session_factory):
    author_id, headers = await _approver(session_factory)
    _template_id, version_id = await make_screening_template(
        session_factory, actor_id=author_id, requires_clinical_approval=False
    )
    await add_minimal_valid_content(session_factory, version_id)

    r = await client.post(f"/api/v1/screening-definitions/versions/{version_id}/publish", json={}, headers=headers)
    assert r.status_code == 200, r.text
    assert r.json()["data"]["status"] == "PUBLISHED"


async def test_publish_invalid_version_rejected(client, session_factory):
    author_id, headers = await _approver(session_factory)
    _template_id, version_id = await make_screening_template(
        session_factory, actor_id=author_id, requires_clinical_approval=False
    )
    # No content — publish must re-run full validation and fail.

    r = await client.post(f"/api/v1/screening-definitions/versions/{version_id}/publish", json={}, headers=headers)
    assert r.status_code == 422, r.text
    assert r.json()["error"]["code"] == "SCREENING_TEMPLATE_INVALID"


async def test_edit_after_publication_all_mutation_apis_fail(client, session_factory):
    version_id, headers = await _approved_version(client, session_factory)
    publish = await client.post(
        f"/api/v1/screening-definitions/versions/{version_id}/publish", json={}, headers=headers
    )
    assert publish.status_code == 200, publish.text

    detail = (await client.get(f"/api/v1/screening-definitions/versions/{version_id}", headers=headers)).json()["data"]
    section_id = detail["sections"][0]["id"]

    add_section = await client.post(
        f"/api/v1/screening-definitions/versions/{version_id}/sections",
        json={"code": "NEW", "title": {"en": "New"}, "displayOrder": 99},
        headers=headers,
    )
    assert add_section.status_code == 409
    assert add_section.json()["error"]["code"] == "SCREENING_VERSION_NOT_EDITABLE"

    update_section = await client.patch(
        f"/api/v1/screening-definitions/sections/{section_id}", json={"optional": True, "version": 0}, headers=headers
    )
    assert update_section.status_code == 409
    assert update_section.json()["error"]["code"] == "SCREENING_VERSION_NOT_EDITABLE"


async def test_publish_supersedes_previous_published_version(client, session_factory):
    version_id, headers = await _approved_version(client, session_factory)
    publish = await client.post(
        f"/api/v1/screening-definitions/versions/{version_id}/publish", json={}, headers=headers
    )
    template_id = publish.json()["data"]["templateId"]

    # Cloning and submitting as the same actor is fine — maker-checker
    # only gates the *approve* step, so a second, distinct approver is
    # needed only there.
    clone = (
        await client.post(f"/api/v1/screening-definitions/versions/{version_id}/clone", json={}, headers=headers)
    ).json()["data"]
    await client.post(f"/api/v1/screening-definitions/versions/{clone['id']}/submit-review", json={}, headers=headers)

    _second_approver_id, second_approver_headers = await _approver(session_factory)
    approve = await client.post(
        f"/api/v1/screening-definitions/versions/{clone['id']}/approve", json={}, headers=second_approver_headers
    )
    assert approve.status_code == 200, approve.text

    second_publish = await client.post(
        f"/api/v1/screening-definitions/versions/{clone['id']}/publish", json={}, headers=headers
    )
    assert second_publish.status_code == 200, second_publish.text

    old_version = await client.get(f"/api/v1/screening-definitions/versions/{version_id}", headers=headers)
    assert old_version.json()["data"]["status"] == "RETIRED"

    template = await client.get(f"/api/v1/screening-definitions/templates/{template_id}", headers=headers)
    assert template.json()["data"]["currentPublishedVersionId"] == clone["id"]


async def test_retire_published_version(client, session_factory):
    version_id, headers = await _approved_version(client, session_factory)
    await client.post(f"/api/v1/screening-definitions/versions/{version_id}/publish", json={}, headers=headers)

    r = await client.post(f"/api/v1/screening-definitions/versions/{version_id}/retire", json={}, headers=headers)
    assert r.status_code == 200, r.text
    assert r.json()["data"]["status"] == "RETIRED"

    # Historical usage remains valid: the version can still be read.
    detail = await client.get(f"/api/v1/screening-definitions/versions/{version_id}", headers=headers)
    assert detail.status_code == 200, detail.text
