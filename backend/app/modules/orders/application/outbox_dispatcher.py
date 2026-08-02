"""Orders module's outbox dispatcher (Orders spec section 15.1). Thin
wrapper around the shared `OutboxDispatcher` (`app/core/outbox.py`), same
shape as every other module's, and the same delivery pattern as
`app.modules.appointments.application.outbox_dispatcher` — which this
follows deliberately, since Appointments is the module with the closest
notification surface.

Until 2026-08-01 `_deliver` was `return None`: every row was marked
`PROCESSED` without anything happening, so **no customer was ever notified
of order placement, payment, confirmation, readiness, cancellation or
refund**. The rows were written correctly; only delivery was missing.

What gets delivered
-------------------
`_CUSTOMER_NOTIFICATIONS` maps event types to a notification template code
and channel. Only customer-facing transitions appear there; the rest
(`CHECKOUT_CREATED`, `CHECKOUT_VALIDATED`, `SELLER_ORDER_CREATED`,
`REQUIRED_ACTION_RESOLVED`, `PRESCRIPTION_REVIEW_REQUESTED`, the
reconciliation signals, ...) are audit/projection rows or seller-side
workflow signals with no customer to tell, and are intentionally silent
rather than absent — a row reaching `_deliver` and matching nothing is a
successful no-op, not an error.

A payload may override the mapping with its own `notificationCommand` and
`channel`, exactly as Appointments' payloads do, so a later iteration can
choose a more specific template without touching this table.

SMS is used for the two time-critical, act-now transitions (order ready
for collection, and an action blocking the order); everything else is
email. Note `get_sms_adapter()` is still a mock that prints to stdout —
see `app/core/notifications.py` — so this wiring makes the module
*correct*, not yet *delivering to real phones*.

Recipient resolution
--------------------
Payload shapes vary by service: some carry `customerUserId`, most carry
only `orderId` or `sellerOrderId`. `_resolve_customer_user_id` walks
whichever is present down to `orders.customer_user_id`, so services do not
have to remember to denormalise the recipient into every payload.

Seller-facing notifications are **not** delivered here. A seller is a
pharmacy/institution reached through its own staff records rather than a
single `users` row, and picking the right recipient among them is a
design decision this port does not carry — see ORDERS_MODULE_HANDOFF.md.
"""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_session_factory
from app.core.notifications import get_email_adapter, get_sms_adapter
from app.core.outbox import OutboxDispatcher
from app.modules.identity.infrastructure.repositories import SqlAlchemyUserRepository
from app.modules.orders.domain.events import OrderEvent
from app.modules.orders.domain.models import EventOutbox, Order, SellerOrder

_dispatcher: OutboxDispatcher | None = None

_EMAIL = "EMAIL"
_SMS = "SMS"

# event type -> (template code, channel)
_CUSTOMER_NOTIFICATIONS: dict[str, tuple[str, str]] = {
    OrderEvent.ORDER_PLACED: ("ORDER_PLACED", _EMAIL),
    OrderEvent.CHECKOUT_EXPIRED: ("ORDER_CHECKOUT_EXPIRED", _EMAIL),
    OrderEvent.PAYMENT_REQUESTED: ("ORDER_PAYMENT_REQUESTED", _EMAIL),
    OrderEvent.PAYMENT_FAILED: ("ORDER_PAYMENT_FAILED", _EMAIL),
    OrderEvent.SELLER_ORDER_CONFIRMED: ("ORDER_CONFIRMED", _EMAIL),
    OrderEvent.SELLER_ORDER_ACCEPTED: ("ORDER_ACCEPTED", _EMAIL),
    OrderEvent.SELLER_ORDER_REJECTED: ("ORDER_REJECTED", _EMAIL),
    OrderEvent.SELLER_ORDER_EXPIRED: ("ORDER_EXPIRED", _EMAIL),
    OrderEvent.FULFILMENT_STARTED: ("ORDER_FULFILMENT_STARTED", _EMAIL),
    OrderEvent.READY_FOR_COLLECTION: ("ORDER_READY_FOR_COLLECTION", _SMS),
    OrderEvent.COLLECTED: ("ORDER_COLLECTED", _EMAIL),
    OrderEvent.CANCELLATION_REQUESTED: ("ORDER_CANCELLATION_REQUESTED", _EMAIL),
    OrderEvent.CANCELLATION_COMPLETED: ("ORDER_CANCELLED", _EMAIL),
    OrderEvent.CANCELLATION_PARTIALLY_COMPLETED: ("ORDER_PARTIALLY_CANCELLED", _EMAIL),
    OrderEvent.REFUND_COMPLETED: ("ORDER_REFUND_COMPLETED", _EMAIL),
    OrderEvent.REQUIRED_ACTION_OPENED: ("ORDER_ACTION_REQUIRED", _SMS),
    OrderEvent.PRESCRIPTION_REJECTED: ("ORDER_PRESCRIPTION_REJECTED", _EMAIL),
    OrderEvent.PRESCRIPTION_APPROVED: ("ORDER_PRESCRIPTION_APPROVED", _EMAIL),
    OrderEvent.PRESCRIPTION_DISPENSED: ("ORDER_PRESCRIPTION_DISPENSED", _EMAIL),
}

_NON_PARAMETER_KEYS = frozenset({"notificationCommand", "channel", "customerUserId"})


async def _resolve_customer_user_id(session: AsyncSession, payload: dict) -> uuid.UUID | None:
    explicit = payload.get("customerUserId")
    if explicit:
        return uuid.UUID(explicit)

    order_id = payload.get("orderId")
    if order_id is None:
        seller_order_id = payload.get("sellerOrderId")
        if seller_order_id is None:
            return None
        stmt = select(SellerOrder.order_id).where(SellerOrder.id == uuid.UUID(seller_order_id))
        order_id = (await session.execute(stmt)).scalar_one_or_none()
        if order_id is None:
            return None

    stmt = select(Order.customer_user_id).where(Order.id == uuid.UUID(str(order_id)))
    return (await session.execute(stmt)).scalar_one_or_none()


async def _deliver_customer_notification(session: AsyncSession, row: EventOutbox, payload: dict) -> None:
    mapped = _CUSTOMER_NOTIFICATIONS.get(row.event_type)
    command = payload.get("notificationCommand") or (mapped[0] if mapped else None)
    if command is None:
        return  # Audit/projection row, or a seller-side signal — nothing to send.

    channel = payload.get("channel") or (mapped[1] if mapped else _EMAIL)

    customer_user_id = await _resolve_customer_user_id(session, payload)
    if customer_user_id is None:
        return
    user = await SqlAlchemyUserRepository(session).get_by_id(customer_user_id)
    if user is None:
        return

    parameters = {k: v for k, v in payload.items() if k not in _NON_PARAMETER_KEYS}

    # Fall back to email when SMS is requested but the account has no mobile
    # number, rather than dropping a time-critical message entirely.
    if channel == _SMS and user.mobile_number:
        await get_sms_adapter().send(destination=user.mobile_number, template_code=command, parameters=parameters)
    elif user.email:
        await get_email_adapter().send(destination=user.email, template_code=command, parameters=parameters)


async def _deliver(row: EventOutbox, session: AsyncSession) -> None:
    await _deliver_customer_notification(session, row, row.payload or {})


def _get_dispatcher() -> OutboxDispatcher:
    global _dispatcher
    if _dispatcher is None:
        _dispatcher = OutboxDispatcher(
            name="orders", session_factory=get_session_factory(), model=EventOutbox, deliver=_deliver
        )
    return _dispatcher


async def dispatch_once() -> int:
    return await _get_dispatcher().dispatch_once()


async def run_polling_loop(interval_seconds: float = 2.0, stop_event=None) -> None:
    await _get_dispatcher().run_polling_loop(interval_seconds, stop_event)
