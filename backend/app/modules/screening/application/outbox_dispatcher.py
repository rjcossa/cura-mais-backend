"""Screening evaluation module's outbox dispatcher (spec section 19).
Thin wrapper around the shared `OutboxDispatcher` (`app/core/outbox.py`),
same shape as every other module's.

Per spec section 15: "No SMS or email should include detailed symptom
answers" — every event payload enqueued by `application/*_service.py`
carries only IDs, codes, and priority/eligibility labels, so there is
nothing to strip here; `_deliver_notification` simply forwards whatever
non-routing keys the payload already has as template parameters.
"""

from __future__ import annotations

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_session_factory
from app.core.notifications import get_email_adapter, get_sms_adapter
from app.core.outbox import OutboxDispatcher
from app.modules.identity.infrastructure.repositories import SqlAlchemyUserRepository
from app.modules.screening.domain.models import EventOutbox

_dispatcher: OutboxDispatcher | None = None

_ROUTING_KEYS = frozenset({"notificationCommand", "channel", "recipientUserId"})


async def _deliver_notification(session: AsyncSession, payload: dict) -> None:
    command = payload.get("notificationCommand")
    if not command:
        return  # Pure audit/event row — nothing patient/provider-facing to deliver.
    recipient_user_id = payload.get("recipientUserId")
    if recipient_user_id is None:
        return
    user = await SqlAlchemyUserRepository(session).get_by_id(uuid.UUID(recipient_user_id))
    if user is None:
        return

    parameters = {k: v for k, v in payload.items() if k not in _ROUTING_KEYS}
    channel = payload.get("channel", "EMAIL")
    if channel == "SMS" and user.mobile_number:
        await get_sms_adapter().send(destination=user.mobile_number, template_code=command, parameters=parameters)
    elif user.email:
        await get_email_adapter().send(destination=user.email, template_code=command, parameters=parameters)


async def _deliver(row: EventOutbox, session: AsyncSession) -> None:
    await _deliver_notification(session, row.payload or {})


def _get_dispatcher() -> OutboxDispatcher:
    global _dispatcher
    if _dispatcher is None:
        _dispatcher = OutboxDispatcher(
            name="screening", session_factory=get_session_factory(), model=EventOutbox, deliver=_deliver
        )
    return _dispatcher


async def dispatch_once() -> int:
    return await _get_dispatcher().dispatch_once()


async def run_polling_loop(interval_seconds: float = 2.0, stop_event=None) -> None:
    await _get_dispatcher().run_polling_loop(interval_seconds, stop_event)
