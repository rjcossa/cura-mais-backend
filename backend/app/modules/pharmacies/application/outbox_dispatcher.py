"""Pharmacies module's outbox dispatcher. Thin wrapper around the shared
`OutboxDispatcher` (`app/core/outbox.py`), same shape as every other
module's.

Sections 11-13 (pharmacy/branch/staff, listings/inventory, public
marketplace) don't enqueue any notification-bearing events yet — most of
their events are pure audit/projection signals (e.g. `PharmacyListingCreated`)
with nothing to deliver. This dispatcher is still wired into `app.main`'s
lifespan from the start so the outbox table never silently backs up once
order/fulfilment events (sections 14-16) start enqueueing real
notifications.
"""

from __future__ import annotations

from app.core.database import get_session_factory
from app.core.outbox import OutboxDispatcher
from app.modules.pharmacies.domain.models import EventOutbox

_dispatcher: OutboxDispatcher | None = None


async def _deliver(row: EventOutbox, session) -> None:
    # No notification-bearing payloads yet (see module docstring above) —
    # rows are simply marked PROCESSED, same as a pure audit event in any
    # other module's dispatcher.
    return None


def _get_dispatcher() -> OutboxDispatcher:
    global _dispatcher
    if _dispatcher is None:
        _dispatcher = OutboxDispatcher(
            name="pharmacies", session_factory=get_session_factory(), model=EventOutbox, deliver=_deliver
        )
    return _dispatcher


async def dispatch_once() -> int:
    return await _get_dispatcher().dispatch_once()


async def run_polling_loop(interval_seconds: float = 2.0, stop_event=None) -> None:
    await _get_dispatcher().run_polling_loop(interval_seconds, stop_event)
