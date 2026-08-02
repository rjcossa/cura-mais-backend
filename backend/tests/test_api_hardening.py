"""Cross-cutting API hardening closed on 2026-08-01 (PRODUCTION_READINESS.md
P1-6 and P2).

Three things were true before that date and must not become true again:
interactive docs and the raw OpenAPI schema were served anonymously in every
environment; `Strict-Transport-Security` was never sent; and six list
endpoints took an uncapped `size`, so `?size=1000000` was a one-request
memory-pressure lever.

The environment-sensitive cases rebuild the app under a patched
`ENVIRONMENT`. `get_settings` is `lru_cache`d, so each one clears the cache
on the way in *and* on the way out — otherwise a production-flavoured
`Settings` would leak into every later test in the session.
"""

from __future__ import annotations

import os
from contextlib import contextmanager

from app.core.config import get_settings


@contextmanager
def _environment(value: str):
    previous = os.environ.get("ENVIRONMENT")
    os.environ["ENVIRONMENT"] = value
    get_settings.cache_clear()
    try:
        yield
    finally:
        if previous is None:
            os.environ.pop("ENVIRONMENT", None)
        else:
            os.environ["ENVIRONMENT"] = previous
        get_settings.cache_clear()


def test_docs_are_served_outside_production():
    from app.main import create_app

    with _environment("test"):
        app = create_app()

    assert app.docs_url == "/docs"
    assert app.redoc_url == "/redoc"
    assert app.openapi_url == "/openapi.json"


def test_docs_and_schema_are_disabled_in_production():
    from app.main import create_app

    with _environment("production"):
        app = create_app()

    assert app.docs_url is None
    assert app.redoc_url is None
    assert app.openapi_url is None


def test_openapi_export_still_works_with_docs_disabled():
    """`scripts/export_openapi.py` calls `app.openapi()` directly rather than
    fetching `/openapi.json`, so disabling the route must not disable the
    generator.
    """
    from app.main import create_app

    with _environment("production"):
        app = create_app()
        schema = app.openapi()

    assert schema["info"]["title"]
    assert schema["paths"]


async def test_baseline_security_headers_are_always_present(client):
    response = await client.get("/health")
    assert response.status_code == 200
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["referrer-policy"] == "no-referrer"
    assert "x-request-id" in response.headers


async def test_hsts_is_not_sent_outside_production(client):
    """Sending HSTS over plain-HTTP local dev would pin `localhost` to HTTPS
    in the developer's browser and break every other project on that origin.
    """
    response = await client.get("/health")
    assert "strict-transport-security" not in response.headers


def test_hsts_value_is_production_only_and_preload_eligible():
    """The header itself is resolved at import time from settings, so this
    asserts the resolution rule rather than driving a production app.
    """
    import app.core.middleware as middleware

    assert middleware._HSTS_HEADER == b"max-age=63072000; includeSubDomains; preload"
    assert middleware._hsts_value is None  # tests run outside production


async def test_oversized_page_size_is_rejected_not_served(client, session_factory):
    """Previously `size` had no upper bound on this endpoint: the request
    below returned 200 and attempted to materialise a million rows.
    """
    from tests.conftest import auth_header, make_user_with_role, token_for

    user_id = await make_user_with_role(session_factory, "PATIENT", email="pagination@example.com")
    headers = auth_header(await token_for(user_id, ["PATIENT"], ["PRESCRIPTION_READ_SELF"]))

    response = await client.get("/api/v1/patients/me/prescriptions?size=1000000", headers=headers)
    assert response.status_code == 422

    within_cap = await client.get("/api/v1/patients/me/prescriptions?size=100", headers=headers)
    assert within_cap.status_code == 200, within_cap.text
