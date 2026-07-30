"""Nutrition module's outbox dispatcher. Thin wrapper around the shared
`OutboxDispatcher` (`app/core/outbox.py`), same shape as every other
module's (e.g. `app.modules.orders.application.outbox_dispatcher`).

No notification-bearing payloads are delivered yet — engagement/
assessment/goal/measurement events are audit/projection signals only,
same simplification Orders' own dispatcher documents. Still wired into
`app.main`'s lifespan from the start so the outbox table never silently
backs up once later iterations start enqueueing real notifications.
"""

from __future__ import annotations

from app.core.database import get_session_factory
from app.core.outbox import OutboxDispatcher
from app.modules.nutrition.domain.models import NutritionEventOutbox

_dispatcher: OutboxDispatcher | None = None


async def _deliver(row: NutritionEventOutbox, session) -> None:
    return None


def _get_dispatcher() -> OutboxDispatcher:
    global _dispatcher
    if _dispatcher is None:
        _dispatcher = OutboxDispatcher(
            name="nutrition", session_factory=get_session_factory(), model=NutritionEventOutbox, deliver=_deliver
        )
    return _dispatcher


async def dispatch_once() -> int:
    return await _get_dispatcher().dispatch_once()


async def run_polling_loop(interval_seconds: float = 2.0, stop_event=None) -> None:
    await _get_dispatcher().run_polling_loop(interval_seconds, stop_event)
