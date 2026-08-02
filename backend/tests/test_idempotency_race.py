"""Concurrent-request behaviour for the Idempotency-Key mechanism
(app/core/idempotency.py). `get_idempotent_response` (check) and
`save_idempotent_response` (act) are not atomic, so two requests
presenting the same key can both pass the check; the
`ux_idempotency_endpoint_key` DB unique index is the real guard.

These tests call `save_idempotent_response` directly against two separate
sessions (mirroring the one-session-per-request shape every route uses)
rather than racing a real endpoint with `asyncio.gather`: registration
(and several other idempotent endpoints) has its own domain-level unique
constraint the two concurrent calls would hit first (see
test_registration.py's duplicate-email race test), which would make an
endpoint-level test non-deterministic about *which* race it's exercising.
Sequencing session A's commit before session B's flush deterministically
reproduces the state B would be in after Postgres unblocks it from the
row lock it would otherwise wait on for a genuinely concurrent writer.
"""

from __future__ import annotations

import pytest
from sqlalchemy import select

from app.core.exceptions import IdempotencyRequestConflictError
from app.core.idempotency import get_idempotent_response, hash_request_body, save_idempotent_response
from app.core.models import IdempotencyKey


async def test_losing_writer_gets_conflict_and_is_fully_rolled_back(session_factory):
    endpoint = "test.race"
    key = "race-key"
    raw_body = b'{"x": 1}'

    async with session_factory() as session_a:
        await save_idempotent_response(session_a, endpoint, key, raw_body, 201, {"winner": True})
        await session_a.commit()

    async with session_factory() as session_b:
        # Simulate this request's own earlier, unrelated work sitting in
        # the same not-yet-committed transaction as the idempotency save.
        from app.modules.identity.domain.models import IdentitySecurityEvent

        sentinel = IdentitySecurityEvent(user_id=None, event_type="RaceTestSentinel", severity="INFO", details={})
        session_b.add(sentinel)
        await session_b.flush()
        sentinel_id = sentinel.id

        with pytest.raises(IdempotencyRequestConflictError):
            await save_idempotent_response(session_b, endpoint, key, raw_body, 201, {"winner": False})

        # The conflict must discard this request's own earlier writes too,
        # not just the failed idempotency-key insert — otherwise a
        # "loser" whose domain write has no natural dedup of its own would
        # silently leave an orphaned duplicate behind.
        still_there = await session_b.execute(
            select(IdentitySecurityEvent).where(IdentitySecurityEvent.id == sentinel_id)
        )
        assert still_there.scalar_one_or_none() is None

        # The session must still be usable for a normal commit afterwards
        # (mirrors app.core.database.get_db's `except AppError: commit`
        # branch running right after this rollback).
        await session_b.commit()

    # Only the winner's row exists.
    async with session_factory() as session_c:
        rows = (
            (
                await session_c.execute(
                    select(IdempotencyKey).where(
                        IdempotencyKey.endpoint == endpoint, IdempotencyKey.idempotency_key == key
                    )
                )
            )
            .scalars()
            .all()
        )
    assert len(rows) == 1
    assert rows[0].response_body == {"winner": True}


async def test_get_idempotent_response_returns_winners_body_after_race(session_factory):
    endpoint = "test.race.retry"
    key = "race-key-2"
    raw_body = b'{"y": 2}'

    async with session_factory() as session_a:
        await save_idempotent_response(session_a, endpoint, key, raw_body, 200, {"result": "winner"})
        await session_a.commit()

    async with session_factory() as session_b:
        with pytest.raises(IdempotencyRequestConflictError):
            await save_idempotent_response(session_b, endpoint, key, raw_body, 200, {"result": "loser"})
        await session_b.commit()

    # A retry with the same key/body — exactly what a client should do
    # after receiving the 409 — replays the winner's response.
    async with session_factory() as session_c:
        cached = await get_idempotent_response(session_c, endpoint, key, raw_body)
    assert cached is not None
    assert cached.status == 200
    assert cached.body == {"result": "winner"}


def test_hash_request_body_is_deterministic():
    assert hash_request_body(b"abc") == hash_request_body(b"abc")
    assert hash_request_body(b"abc") != hash_request_body(b"abd")
