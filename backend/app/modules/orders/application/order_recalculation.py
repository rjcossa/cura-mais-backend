"""Parent-order roll-up after a seller order changes (Orders spec 16.8,
24.2's "parent totals equal child totals" invariant).

Extracted so payment, cancellation, and fulfilment don't each keep their
own half-correct copy: before this existed, `PaymentService` recalculated
`status` and `captured_amount` but never `active_seller_order_count`,
which was correct only because nothing yet moved a seller order to a
terminal state after placement. Cancellation does, so the count has to be
recomputed from the children rather than nudged by a delta.

Money still moves by delta (`captured_delta`/`refunded_delta`) rather than
being summed from the children, because a seller order's
`captured_amount`/`refunded_amount` are themselves set by the same caller
in the same transaction and re-summing them would double-count a partial
capture. The scheduled reconciliation job (`application/scheduled_tasks.py`)
is what catches drift between the two.
"""

from __future__ import annotations

import uuid
from decimal import Decimal

from app.modules.orders.application.parent_status import derive_parent_status
from app.modules.orders.domain.enums import TERMINAL_SELLER_COMMERCIAL_STATUSES
from app.modules.orders.domain.models import Order

_TERMINAL_VALUES = frozenset(status.value for status in TERMINAL_SELLER_COMMERCIAL_STATUSES)


async def recalculate_order(
    orders,
    seller_orders,
    order_id: uuid.UUID,
    *,
    captured_delta: Decimal = Decimal("0"),
    refunded_delta: Decimal = Decimal("0"),
) -> Order | None:
    order = await orders.get_by_id_for_update(order_id)
    if order is None:
        return None

    children = await seller_orders.list_for_order(order_id)
    order.status = derive_parent_status([child.commercial_status for child in children])
    order.active_seller_order_count = sum(1 for child in children if child.commercial_status not in _TERMINAL_VALUES)
    if captured_delta:
        order.captured_amount = order.captured_amount + captured_delta
    if refunded_delta:
        order.refunded_amount = order.refunded_amount + refunded_delta
    return order
