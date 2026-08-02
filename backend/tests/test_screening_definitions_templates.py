"""Template creation, listing, metadata updates and deactivation (spec
sections 7, 21.1).
"""

from __future__ import annotations

from tests.conftest import (
    SCREENING_DEFINITIONS_APPROVER_PERMISSIONS,
    SCREENING_DEFINITIONS_PROVIDER_PERMISSIONS,
    auth_header,
    make_bookable_provider,
    make_user_with_role,
    token_for,
)

PLATFORM_TEMPLATE_PAYLOAD = {
    "code": "GENERAL_PRE_CONSULTATION",
    "name": "General Pre-Consultation Screening",
    "description": "Collects symptoms and relevant history.",
    "templateType": "PRE_CONSULTATION",
    "ownerType": "PLATFORM",
    "defaultLanguage": "pt-MZ",
    "supportedLanguages": ["pt-MZ", "en"],
    "requiresClinicalApproval": True,
}


async def _platform_headers(session_factory):
    user_id = await make_user_with_role(session_factory, "PLATFORM_ADMIN")
    token = await token_for(user_id, ["PLATFORM_ADMIN"], SCREENING_DEFINITIONS_APPROVER_PERMISSIONS)
    return auth_header(token)


async def _provider_headers(session_factory, provider):
    token = await token_for(provider.user_id, ["DOCTOR"], SCREENING_DEFINITIONS_PROVIDER_PERMISSIONS)
    return auth_header(token)


async def test_successful_platform_template_creation(client, session_factory):
    headers = await _platform_headers(session_factory)
    r = await client.post("/api/v1/screening-definitions/templates", json=PLATFORM_TEMPLATE_PAYLOAD, headers=headers)
    assert r.status_code == 200, r.text
    body = r.json()["data"]
    assert body["status"] == "DRAFT"
    assert body["versionNumber"] == 1
    assert "templateId" in body and "versionId" in body


async def test_duplicate_code_rejected(client, session_factory):
    headers = await _platform_headers(session_factory)
    r1 = await client.post("/api/v1/screening-definitions/templates", json=PLATFORM_TEMPLATE_PAYLOAD, headers=headers)
    assert r1.status_code == 200, r1.text

    r2 = await client.post("/api/v1/screening-definitions/templates", json=PLATFORM_TEMPLATE_PAYLOAD, headers=headers)
    assert r2.status_code == 409, r2.text
    assert r2.json()["error"]["code"] == "SCREENING_TEMPLATE_CODE_ALREADY_EXISTS"


async def test_provider_owned_template_for_unauthorised_provider_forces_own_scope(client, session_factory):
    """A SELF-only caller can never author on behalf of another provider —
    the server always derives ownerProviderId from the authenticated
    user, ignoring whatever the client sends (spec: "the caller must be
    authorised for the owner scope").
    """
    provider = await make_bookable_provider(session_factory)
    other_provider = await make_bookable_provider(session_factory)
    headers = await _provider_headers(session_factory, provider)

    payload = {
        **PLATFORM_TEMPLATE_PAYLOAD,
        "code": "PROVIDER_OWNED",
        "ownerType": "PROVIDER",
        "ownerProviderId": str(other_provider.provider_id),
    }
    r = await client.post("/api/v1/screening-definitions/templates", json=payload, headers=headers)
    assert r.status_code == 200, r.text

    get_r = await client.get(
        f"/api/v1/screening-definitions/templates/{r.json()['data']['templateId']}", headers=headers
    )
    assert get_r.status_code == 200, get_r.text
    assert get_r.json()["data"]["ownerProviderId"] == str(provider.provider_id)


async def test_invalid_language_configuration_rejected(client, session_factory):
    headers = await _platform_headers(session_factory)
    payload = {**PLATFORM_TEMPLATE_PAYLOAD, "defaultLanguage": "fr", "supportedLanguages": ["pt-MZ", "en"]}
    r = await client.post("/api/v1/screening-definitions/templates", json=payload, headers=headers)
    assert r.status_code == 422, r.text
    assert r.json()["error"]["code"] == "SCREENING_TEMPLATE_INVALID"


async def test_no_permission_rejected(client, session_factory):
    user_id = await make_user_with_role(session_factory, "PATIENT")
    token = await token_for(user_id, ["PATIENT"], [])
    headers = auth_header(token)
    r = await client.post("/api/v1/screening-definitions/templates", json=PLATFORM_TEMPLATE_PAYLOAD, headers=headers)
    assert r.status_code == 403, r.text


async def test_list_templates_filters_by_owner_type(client, session_factory):
    headers = await _platform_headers(session_factory)
    await client.post("/api/v1/screening-definitions/templates", json=PLATFORM_TEMPLATE_PAYLOAD, headers=headers)

    r = await client.get("/api/v1/screening-definitions/templates", params={"ownerType": "PLATFORM"}, headers=headers)
    assert r.status_code == 200, r.text
    body = r.json()["data"]
    assert body["totalElements"] >= 1
    assert all(t["ownerType"] == "PLATFORM" for t in body["content"])


async def test_update_template_metadata(client, session_factory):
    headers = await _platform_headers(session_factory)
    created = (
        await client.post("/api/v1/screening-definitions/templates", json=PLATFORM_TEMPLATE_PAYLOAD, headers=headers)
    ).json()["data"]

    get_r = await client.get(f"/api/v1/screening-definitions/templates/{created['templateId']}", headers=headers)
    version = get_r.json()["data"]["version"]

    r = await client.patch(
        f"/api/v1/screening-definitions/templates/{created['templateId']}",
        json={"name": "Updated Name", "version": version},
        headers=headers,
    )
    assert r.status_code == 200, r.text
    assert r.json()["data"]["name"] == "Updated Name"


async def test_update_template_metadata_stale_version_conflict(client, session_factory):
    headers = await _platform_headers(session_factory)
    created = (
        await client.post("/api/v1/screening-definitions/templates", json=PLATFORM_TEMPLATE_PAYLOAD, headers=headers)
    ).json()["data"]

    r = await client.patch(
        f"/api/v1/screening-definitions/templates/{created['templateId']}",
        json={"name": "Updated Name", "version": 999},
        headers=headers,
    )
    assert r.status_code == 409, r.text
    assert r.json()["error"]["code"] == "SCREENING_VERSION_CONFLICT"


async def test_deactivate_template(client, session_factory):
    headers = await _platform_headers(session_factory)
    created = (
        await client.post("/api/v1/screening-definitions/templates", json=PLATFORM_TEMPLATE_PAYLOAD, headers=headers)
    ).json()["data"]

    r = await client.post(
        f"/api/v1/screening-definitions/templates/{created['templateId']}/deactivate", headers=headers
    )
    assert r.status_code == 200, r.text
    assert r.json()["data"]["active"] is False
