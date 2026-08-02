"""Periodic processing for Orders (spec section 24.1), one consolidated
background loop per tick — same idiom as every other module's
`scheduled_tasks.py`.

Iteration 3 introduced real, finite resources that a customer can abandon
mid-flow — reserved stock and a pending payment — and nothing reclaimed
them: an unpaid seller order sat in `AWAITING_PAYMENT` forever, holding
someone else's stock out of `available_quantity`. That leak is the reason
this loop exists, and "expire unpaid seller orders" is its most important
job.

Implemented (of the spec's 23-job list):

1. **Expire checkout sessions** — non-terminal checkouts past `expires_at`.
   Previously only caught reactively, on the next `submit` attempt.
2. **Expire unpaid seller orders** — `AWAITING_PAYMENT` past
   `payment_deadline`; releases the reservation, cancels the open
   `PAYMENT_REQUIRED` action, re-derives parent status.
3. **Expire unanswered prescription orders** (Iteration 4) —
   `AWAITING_SELLER` past `action_deadline`; the same leak as (2) one state
   earlier, for a dispensary that never looked at the order at all.
4. **Expire unresolved required actions** — anything past `required_by`.
   Runs after (2) and (3) so an action a seller-order expiry just cancelled
   isn't also expired; they are mutually exclusive by status anyway.
5. **Reconcile parent status and totals** — recomputes `status` and
   `active_seller_order_count` from the children for orders whose derived
   status has drifted. This is a genuine safety net rather than
   busy-work: every write path calls `recalculate_order`, but a
   partially-failed request or a direct DB fix can still leave a parent
   disagreeing with its children.

Not implemented, because their subject matter doesn't exist yet: saga and
compensation retries, refund retries, cancellation escalation, fulfilment
projection reconciliation, delivery/return/dispute deadlines, settlement
eligibility, inbox processing, dead-letter retries, archival. Prescription
*claim* expiry is genuinely handled — but by Prescriptions' own scheduled
task, which owns the claim aggregate; Orders would be a second writer to
the same balances (see `application/scheduled_tasks.py` there). Outbox publishing is `outbox_dispatcher.py`'s own loop,
as in every other module. Idempotency-record purging is the shared
`app.core.idempotency` table's concern, not this module's.

Every job claims its batch with `FOR UPDATE SKIP LOCKED` and is bounded by
`order_scheduled_task_batch_size`, per spec 24.1's "safe under multiple
workers" and "bounded by batch size" requirements.
"""

from __future__ import annotations

import asyncio
import datetime
import logging

from sqlalchemy import select
from sqlalchemy.exc import DBAPIError

from app.core.config import get_settings
from app.core.database import get_session_factory
from app.modules.orders.application.fulfilment_service import FulfilmentService
from app.modules.orders.application.parent_status import derive_parent_status
from app.modules.orders.application.payment_service import PaymentService
from app.modules.orders.application.required_action_service import RequiredActionService
from app.modules.orders.domain.enums import TERMINAL_SELLER_COMMERCIAL_STATUSES, CheckoutStatus
from app.modules.orders.domain.events import OrderEvent
from app.modules.orders.domain.models import Order
from app.modules.orders.infrastructure.pharmacies_adapter import PharmaciesAdapter
from app.modules.orders.infrastructure.prescriptions_adapter import PrescriptionsAdapter
from app.modules.orders.infrastructure.repositories import (
    SqlAlchemyOrderCheckoutSessionRepository,
    SqlAlchemyOrderExternalReferenceRepository,
    SqlAlchemyOrderHistoryRepository,
    SqlAlchemyOrderInventoryReservationRepository,
    SqlAlchemyOrderItemRepository,
    SqlAlchemyOrderPaymentAllocationRepository,
    SqlAlchemyOrderPrescriptionAllocationRepository,
    SqlAlchemyOrderProcessedEventRepository,
    SqlAlchemyOrderRepository,
    SqlAlchemyOrderRequiredActionRepository,
    SqlAlchemyOutboxRepository,
    SqlAlchemySellerOrderRepository,
)
from app.shared.payments.port import get_payment_adapter

logger = logging.getLogger(__name__)

_UNDEFINED_TABLE_SQLSTATE = "42P01"
_TERMINAL_VALUES = frozenset(status.value for status in TERMINAL_SELLER_COMMERCIAL_STATUSES)


async def run_once() -> dict[str, int]:
    """Returns per-job counts, so tests can assert a tick did the work
    rather than inferring it from side effects alone.
    """
    settings = get_settings()
    batch_size = settings.order_scheduled_task_batch_size
    counts = {
        "checkouts_expired": 0,
        "seller_orders_expired": 0,
        "unanswered_seller_orders_expired": 0,
        "actions_expired": 0,
        "orders_reconciled": 0,
    }

    session_factory = get_session_factory()
    async with session_factory() as session:
        try:
            now = datetime.datetime.now(datetime.UTC)

            checkouts = SqlAlchemyOrderCheckoutSessionRepository(session)
            orders = SqlAlchemyOrderRepository(session)
            seller_orders = SqlAlchemySellerOrderRepository(session)
            order_items = SqlAlchemyOrderItemRepository(session)
            actions_repo = SqlAlchemyOrderRequiredActionRepository(session)
            outbox = SqlAlchemyOutboxRepository(session)
            required_actions = RequiredActionService(actions_repo, outbox)

            # 1. Checkout expiry.
            for checkout in await checkouts.list_expired_candidates(now=now, limit=batch_size):
                checkout.status = CheckoutStatus.EXPIRED.value
                await outbox.enqueue(
                    OrderEvent.CHECKOUT_EXPIRED,
                    {"checkoutId": str(checkout.id), "customerUserId": str(checkout.customer_user_id)},
                    aggregate_id=checkout.id,
                    aggregate_type="OrderCheckoutSession",
                )
                counts["checkouts_expired"] += 1

            # 2. Unpaid seller-order expiry (releases reserved stock).
            payments = PaymentService(
                orders,
                seller_orders,
                order_items,
                SqlAlchemyOrderPaymentAllocationRepository(session),
                SqlAlchemyOrderInventoryReservationRepository(session),
                SqlAlchemyOrderProcessedEventRepository(session),
                SqlAlchemyOrderHistoryRepository(session),
                outbox,
                PharmaciesAdapter(session),
                get_payment_adapter(),
                SqlAlchemyOrderExternalReferenceRepository(session),
                required_actions,
            )
            for seller_order in await seller_orders.list_payment_expired_candidates(now=now, limit=batch_size):
                await payments.expire_unpaid(seller_order, now=now)
                counts["seller_orders_expired"] += 1

            # 3. Unanswered prescription-order expiry (also releases stock).
            fulfilment = FulfilmentService(
                orders,
                seller_orders,
                order_items,
                SqlAlchemyOrderInventoryReservationRepository(session),
                SqlAlchemyOrderHistoryRepository(session),
                outbox,
                PharmaciesAdapter(session),
                required_actions,
                PrescriptionsAdapter(session, settings),
                SqlAlchemyOrderPrescriptionAllocationRepository(session),
                SqlAlchemyOrderExternalReferenceRepository(session),
                settings,
            )
            for seller_order in await seller_orders.list_seller_response_expired_candidates(now=now, limit=batch_size):
                await fulfilment.expire_unanswered(seller_order, now=now)
                counts["unanswered_seller_orders_expired"] += 1

            # 4. Required-action expiry.
            for action in await actions_repo.list_overdue(now=now, limit=batch_size):
                await required_actions.expire(action, now=now)
                counts["actions_expired"] += 1

            # 5. Parent status/count reconciliation.
            counts["orders_reconciled"] = await _reconcile_parent_status(session, seller_orders, limit=batch_size)

            await session.commit()
        except DBAPIError as exc:
            if getattr(exc.orig, "sqlstate", None) == _UNDEFINED_TABLE_SQLSTATE:
                await session.rollback()
                return counts  # Schema not migrated yet — same tolerance as the outbox dispatcher.
            raise
    return counts


async def _reconcile_parent_status(session, seller_orders, *, limit: int) -> int:
    """Recomputes non-closed parents' derived status and active-child count.

    Scoped to orders that aren't already in a settled end state, and capped
    at `limit`, so this never degenerates into a full-table scan as the
    orders table grows. Only writes when a value actually differs, so an
    idle tick produces no UPDATEs and no spurious `version` bumps on
    healthy rows.
    """
    stmt = (
        select(Order)
        .where(Order.status.notin_(["CLOSED", "CANCELLED", "FULFILLED"]))
        .order_by(Order.updated_at)
        .limit(limit)
        .with_for_update(skip_locked=True)
    )
    reconciled = 0
    for order in (await session.execute(stmt)).scalars().all():
        children = await seller_orders.list_for_order(order.id)
        if not children:
            continue
        derived = derive_parent_status([child.commercial_status for child in children])
        active = sum(1 for child in children if child.commercial_status not in _TERMINAL_VALUES)
        if order.status != derived or order.active_seller_order_count != active:
            logger.info(
                "Orders reconciliation corrected order %s: status %s -> %s, active %d -> %d",
                order.id,
                order.status,
                derived,
                order.active_seller_order_count,
                active,
            )
            order.status = derived
            order.active_seller_order_count = active
            reconciled += 1
    return reconciled


async def run_polling_loop(interval_seconds: float | None = None, stop_event: asyncio.Event | None = None) -> None:
    interval = (
        interval_seconds if interval_seconds is not None else get_settings().order_scheduled_task_interval_seconds
    )
    logger.info("Orders scheduled-task loop started (interval=%.0fs)", interval)
    while stop_event is None or not stop_event.is_set():
        try:
            await run_once()
        except Exception:  # noqa: BLE001 - never let the loop die
            logger.exception("Orders scheduled task run failed")
        try:
            if stop_event is not None:
                await asyncio.wait_for(stop_event.wait(), timeout=interval)
            else:
                await asyncio.sleep(interval)
        except TimeoutError:
            pass
