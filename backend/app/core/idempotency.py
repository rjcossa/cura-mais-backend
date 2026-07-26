"""Idempotency-Key support for write endpoints (spec section 24).

Usage in a route handler::

    stored = await get_idempotent_response(db, "auth.register.patient", key, body_bytes)
    if stored is not None:
        return JSONResponse(status_code=stored.status, content=stored.body)
    ... do the real work, build `response_body` ...
    await save_idempotent_response(db, "auth.register.patient", key, body_bytes, 201, response_body)
"""

from __future__ import annotations

import datetime
import hashlib
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import IdempotencyKeyReusedError, IdempotencyRequestConflictError
from app.core.models import IdempotencyKey

_DEFAULT_TTL = datetime.timedelta(hours=24)


@dataclass(slots=True)
class StoredResponse:
    status: int
    body: dict


def hash_request_body(raw_body: bytes) -> str:
    return hashlib.sha256(raw_body).hexdigest()


async def get_idempotent_response(
    db: AsyncSession, endpoint: str, idempotency_key: str, raw_body: bytes
) -> StoredResponse | None:
    request_hash = hash_request_body(raw_body)
    stmt = select(IdempotencyKey).where(
        IdempotencyKey.endpoint == endpoint, IdempotencyKey.idempotency_key == idempotency_key
    )
    existing = (await db.execute(stmt)).scalar_one_or_none()
    if existing is None:
        return None
    if existing.request_hash != request_hash:
        raise IdempotencyKeyReusedError()
    return StoredResponse(status=existing.response_status, body=existing.response_body)


async def save_idempotent_response(
    db: AsyncSession,
    endpoint: str,
    idempotency_key: str,
    raw_body: bytes,
    status: int,
    body: dict,
) -> None:
    """Persists the response for this idempotency key.

    `get_idempotent_response` (check) and this function (act) are not
    atomic, so two concurrent requests presenting the *same* key can both
    pass the check and both reach here. The `ux_idempotency_endpoint_key`
    unique index is the real guard: Postgres blocks the second writer on
    that index entry until the first's transaction resolves, then raises a
    unique-violation once it commits. Only one request should record a
    response — on that race, this rolls back the *whole* transaction
    (undoing this request's own work, not just the failed insert) rather
    than replaying the winner's response, since replaying without also
    discarding this request's earlier writes would let a duplicate,
    unreferenced side effect silently commit alongside the winner's. Per
    `app.core.database.get_db`, an `AppError` normally still commits (it's
    used for expected business rejections that should keep their side
    effects) — the explicit `db.rollback()` below is what overrides that
    for this specific error, so the caller can safely retry with the same
    key once the winner's write has committed.
    """
    record = IdempotencyKey(
        endpoint=endpoint,
        idempotency_key=idempotency_key,
        request_hash=hash_request_body(raw_body),
        response_status=status,
        response_body=body,
        expires_at=datetime.datetime.now(datetime.UTC) + _DEFAULT_TTL,
    )
    db.add(record)
    try:
        await db.flush()
    except IntegrityError as exc:
        await db.rollback()
        raise IdempotencyRequestConflictError() from exc
