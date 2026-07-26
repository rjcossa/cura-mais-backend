"""A minimal in-process rate limiter.

This is intentionally dependency-free (no Redis) so the whole backend runs
with nothing but PostgreSQL, which matches the "ready to run locally"
requirement for the MVP. It is correct for a single application process.

**Production note:** once the Identity module runs as more than one
instance/container, this must be swapped for a shared backend (Redis is
the natural choice, per the architecture doc's caching layer) so that
limits are enforced across instances rather than per-process. The
`RateLimiter` interface below is deliberately small so that swap is a
drop-in change — see `InMemoryRateLimiter` for the implementation to
replace.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from typing import Protocol

from app.core.exceptions import RateLimitedError

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class RateLimitPolicy:
    limit: int
    window_seconds: int


# Policy table transcribed from the Identity module spec, section 23.4.
POLICIES: dict[str, RateLimitPolicy] = {
    "login": RateLimitPolicy(limit=5, window_seconds=15 * 60),
    "registration": RateLimitPolicy(limit=5, window_seconds=60 * 60),
    "password_reset_request": RateLimitPolicy(limit=3, window_seconds=60 * 60),
    "email_verification_resend": RateLimitPolicy(limit=3, window_seconds=60 * 60),
    "mobile_otp_send": RateLimitPolicy(limit=3, window_seconds=15 * 60),
    "otp_verification": RateLimitPolicy(limit=5, window_seconds=5 * 60),
    "mfa_verification": RateLimitPolicy(limit=5, window_seconds=5 * 60),
    "refresh_token": RateLimitPolicy(limit=30, window_seconds=60 * 60),
    "social_login": RateLimitPolicy(limit=20, window_seconds=60 * 60),
    # Pharmacies module, spec section 29.1/33 — the public marketplace
    # search is the module's only unauthenticated, unbounded-query surface.
    "pharmacy_marketplace_search": RateLimitPolicy(limit=60, window_seconds=60),
}


# The longest window across every policy — a key is only ever safe to
# drop once every hit in it has aged out of the *widest* applicable
# window, so sweeping uses this rather than any single policy's window.
_MAX_WINDOW_SECONDS = max(policy.window_seconds for policy in POLICIES.values())


class RateLimiter(Protocol):
    async def enforce(self, operation: str, *identity_parts: str) -> None: ...


class InMemoryRateLimiter:
    def __init__(self) -> None:
        self._hits: dict[str, list[float]] = {}
        self._lock = asyncio.Lock()

    async def enforce(self, operation: str, *identity_parts: str) -> None:
        policy = POLICIES.get(operation)
        if policy is None:
            return  # Unthrottled operation.

        key = operation + ":" + "|".join(identity_parts)
        now = time.monotonic()
        window_start = now - policy.window_seconds

        async with self._lock:
            hits = [t for t in self._hits.get(key, []) if t >= window_start]
            if len(hits) >= policy.limit:
                self._hits[key] = hits
                raise RateLimitedError(
                    f"Too many '{operation}' attempts. Please try again later."
                )
            hits.append(now)
            self._hits[key] = hits

    async def sweep(self) -> int:
        """Drops every key whose hits have all aged out of the widest
        rate-limit window.

        `enforce()` only prunes (and never removes) the one key it was
        just called for, so an identity that's touched once and never
        again — e.g. a one-off IP address hitting `/login` — leaves a
        permanent dict entry; per-identity keys mean this is unbounded
        over the process lifetime without a separate sweep. Returns the
        number of keys dropped (used by tests and the poll loop's log
        line).
        """
        cutoff = time.monotonic() - _MAX_WINDOW_SECONDS
        async with self._lock:
            stale = [key for key, hits in self._hits.items() if not hits or max(hits) < cutoff]
            for key in stale:
                del self._hits[key]
        return len(stale)

    def reset(self) -> None:
        """Test helper: clears all recorded hits."""
        self._hits.clear()


_default_limiter = InMemoryRateLimiter()


def get_rate_limiter() -> RateLimiter:
    return _default_limiter


async def run_polling_loop(interval_seconds: float | None = None, stop_event: asyncio.Event | None = None) -> None:
    """Periodically sweeps the default in-process limiter's stale keys.
    Same `stop_event`-driven idiom as every module's own
    `scheduled_tasks.run_polling_loop` (see e.g.
    `app.modules.appointments.application.scheduled_tasks`)."""
    interval = interval_seconds if interval_seconds is not None else _MAX_WINDOW_SECONDS
    logger.info("Rate limiter sweep loop started (interval=%.0fs)", interval)
    while stop_event is None or not stop_event.is_set():
        try:
            dropped = await _default_limiter.sweep()
            if dropped:
                logger.info("Rate limiter sweep dropped %d stale key(s)", dropped)
        except Exception:  # noqa: BLE001 - never let the loop die
            logger.exception("Rate limiter sweep failed")
        try:
            if stop_event is not None:
                await asyncio.wait_for(stop_event.wait(), timeout=interval)
            else:
                await asyncio.sleep(interval)
        except TimeoutError:
            pass
