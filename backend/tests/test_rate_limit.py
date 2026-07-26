"""In-process rate limiter: enforcement plus the stale-key sweep that
bounds `InMemoryRateLimiter._hits`'s memory over the process lifetime
(app/core/rate_limit.py)."""

from __future__ import annotations

import time

import pytest

from app.core.exceptions import RateLimitedError
from app.core.rate_limit import InMemoryRateLimiter


async def test_enforce_allows_up_to_the_limit_then_raises():
    limiter = InMemoryRateLimiter()
    for _ in range(5):
        await limiter.enforce("login", "1.2.3.4")
    with pytest.raises(RateLimitedError):
        await limiter.enforce("login", "1.2.3.4")


async def test_enforce_is_unthrottled_for_unknown_operation():
    limiter = InMemoryRateLimiter()
    for _ in range(100):
        await limiter.enforce("not_a_real_operation", "1.2.3.4")


async def test_sweep_drops_keys_whose_hits_are_all_outside_the_max_window():
    limiter = InMemoryRateLimiter()
    await limiter.enforce("login", "one-off-ip")
    # Backdate the recorded hit past every policy's window so it reads as
    # long-idle, without waiting an hour in a test.
    key = next(iter(limiter._hits))
    limiter._hits[key] = [time.monotonic() - 999_999]

    dropped = await limiter.sweep()

    assert dropped == 1
    assert key not in limiter._hits


async def test_sweep_keeps_keys_with_recent_hits():
    limiter = InMemoryRateLimiter()
    await limiter.enforce("login", "active-ip")

    dropped = await limiter.sweep()

    assert dropped == 0
    assert len(limiter._hits) == 1


async def test_sweep_is_a_safe_noop_on_an_empty_limiter():
    limiter = InMemoryRateLimiter()
    assert await limiter.sweep() == 0
