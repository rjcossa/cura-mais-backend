"""Screening Definitions module's outbox dispatcher (spec section 17).
Thin wrapper around the shared `OutboxDispatcher` (`app/core/outbox.py`),
same shape as every other module's.

Unlike every other module's dispatcher, `_deliver` has nothing to call
out to yet: this module has no `Notification` integration section in its
spec (unlike Appointments), and its two intended consumers — Agent 2
(`screening_runtime`) and Agent 3 (`screening`) — are separate,
not-yet-integrated sessions of the same overall Screening backend, not
live callers today. Events are still written and marked delivered for
real (never skipped), so nothing about the outbox table or its rows needs
to change once a real consumer exists; only `_deliver` gains a body.
"""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_session_factory
from app.core.outbox import OutboxDispatcher
from app.modules.screening_definitions.domain.models import EventOutbox

_dispatcher: OutboxDispatcher | None = None


async def _deliver(row: EventOutbox, session: AsyncSession) -> None:
    del row, session


def _get_dispatcher() -> OutboxDispatcher:
    global _dispatcher
    if _dispatcher is None:
        _dispatcher = OutboxDispatcher(
            name="screening_definitions", session_factory=get_session_factory(), model=EventOutbox, deliver=_deliver
        )
    return _dispatcher


async def dispatch_once() -> int:
    return await _get_dispatcher().dispatch_once()


async def run_polling_loop(interval_seconds: float = 2.0, stop_event=None) -> None:
    await _get_dispatcher().run_polling_loop(interval_seconds, stop_event)
