"""Required-action lifecycle (Orders spec 6.7, 19.10, 11.4).

A required action is the durable, resolvable answer to "what is this order
waiting on, from whom, and by when". Earlier iterations expressed the one
case they could reach (`prescription_required`) as a flag on
`order_checkout_items.status`, which can't carry a deadline, an audience,
or a resolution — so nothing could expire it or report on it.

This service owns open/resolve/cancel/expire so the three writers
(placement, payment, cancellation) can't drift on the bookkeeping — every
transition stamps its own timestamp column *and* enqueues the matching
outbox event, and `_close` is the single place that decides which is
which.

Scope note: `PAYMENT_REQUIRED` (audience `CUSTOMER`) and — since Iteration
4 — `SELLER_RESPONSE_REQUIRED` (audience `PHARMACIST`) are opened by this
build. The latter is what a placed prescription order waits on: placement
puts such a group in `AWAITING_SELLER` and opens this action against the
fulfilling branch's pharmacist, `accept`/`reject` resolve it, and the
scheduled expiry job releases the held stock if nobody ever answers. The
remaining seven action types in the spec's vocabulary need iterations that
don't exist yet.
"""

from __future__ import annotations

import datetime
import uuid

from app.modules.orders.domain.enums import (
    UNRESOLVED_REQUIRED_ACTION_STATUSES,
    RequiredActionAudience,
    RequiredActionStatus,
    RequiredActionType,
)
from app.modules.orders.domain.events import OrderEvent
from app.modules.orders.domain.exceptions import OrderError
from app.modules.orders.domain.models import OrderRequiredAction


class RequiredActionService:
    def __init__(self, actions, outbox) -> None:
        self._actions = actions
        self._outbox = outbox

    async def open_payment_required(
        self,
        *,
        order_id: uuid.UUID,
        seller_order_id: uuid.UUID,
        amount,
        currency: str,
        required_by: datetime.datetime | None,
    ) -> OrderRequiredAction:
        return await self._open(
            order_id=order_id,
            seller_order_id=seller_order_id,
            action_type=RequiredActionType.PAYMENT_REQUIRED.value,
            audience=RequiredActionAudience.CUSTOMER.value,
            required_by=required_by,
            action_payload={"amount": str(amount), "currency": currency},
        )

    async def open_seller_response_required(
        self,
        *,
        order_id: uuid.UUID,
        seller_order_id: uuid.UUID,
        prescription_numbers: list[str],
        required_by: datetime.datetime | None,
    ) -> OrderRequiredAction:
        """Spec 6.7 / 12.3. Audience is `PHARMACIST`, not `SELLER`: the
        decision this action is waiting for is a prescription review, which
        only a pharmacist assigned to the branch may make (enforced for real
        by `PrescriptionsAdapter`, which requires the `PHARMACIST` staff
        role). Addressing it to `SELLER` would put it in the queue of every
        branch operator who cannot legally resolve it.
        """
        return await self._open(
            order_id=order_id,
            seller_order_id=seller_order_id,
            action_type=RequiredActionType.SELLER_RESPONSE_REQUIRED.value,
            audience=RequiredActionAudience.PHARMACIST.value,
            required_by=required_by,
            action_payload={"reason": "PRESCRIPTION_REVIEW", "prescriptionNumbers": prescription_numbers},
        )

    async def _open(
        self,
        *,
        order_id: uuid.UUID,
        seller_order_id: uuid.UUID | None,
        action_type: str,
        audience: str,
        required_by: datetime.datetime | None,
        action_payload: dict,
        order_item_id: uuid.UUID | None = None,
    ) -> OrderRequiredAction:
        action = OrderRequiredAction(
            order_id=order_id,
            seller_order_id=seller_order_id,
            order_item_id=order_item_id,
            action_type=action_type,
            audience=audience,
            status=RequiredActionStatus.OPEN.value,
            action_payload=action_payload,
            required_by=required_by,
        )
        await self._actions.add(action)
        await self._outbox.enqueue(
            OrderEvent.REQUIRED_ACTION_OPENED,
            {
                "orderId": str(order_id),
                "sellerOrderId": str(seller_order_id) if seller_order_id else None,
                "actionId": str(action.id),
                "actionType": action_type,
                "audience": audience,
                "requiredBy": required_by.isoformat() if required_by else None,
            },
            aggregate_id=action.id,
            aggregate_type="OrderRequiredAction",
        )
        return action

    async def resolve(
        self,
        action: OrderRequiredAction,
        *,
        resolved_by: uuid.UUID | None,
        resolution_payload: dict,
        now: datetime.datetime,
    ) -> OrderRequiredAction:
        if action.status not in UNRESOLVED_REQUIRED_ACTION_STATUSES:
            raise OrderError.for_code("ORDER_REQUIRED_ACTION_NOT_OPEN")
        return await self._close(
            action,
            new_status=RequiredActionStatus.RESOLVED.value,
            now=now,
            resolved_by=resolved_by,
            resolution_payload=resolution_payload,
        )

    async def resolve_for_seller_order(
        self,
        seller_order_id: uuid.UUID,
        *,
        action_type: str,
        resolved_by: uuid.UUID | None,
        resolution_payload: dict,
        now: datetime.datetime,
    ) -> int:
        """Resolves every unresolved action of `action_type` on a seller
        order. Returns how many were closed — zero is a normal outcome (a
        replayed payment event whose action is already resolved), never an
        error, which is why this doesn't reuse `resolve`'s strict check.
        """
        actions = await self._actions.list_unresolved_for_seller_order(seller_order_id, action_type=action_type)
        for action in actions:
            await self._close(
                action,
                new_status=RequiredActionStatus.RESOLVED.value,
                now=now,
                resolved_by=resolved_by,
                resolution_payload=resolution_payload,
            )
        return len(actions)

    async def cancel_for_seller_order(
        self, seller_order_id: uuid.UUID, *, reason: str, now: datetime.datetime
    ) -> int:
        """Closes every open action on a seller order that has itself gone
        terminal (rejected/cancelled/expired). Without this, a cancelled
        seller order leaves a permanently-open "pay for this" action on the
        customer's action list.
        """
        actions = await self._actions.list_unresolved_for_seller_order(seller_order_id)
        for action in actions:
            await self._close(
                action,
                new_status=RequiredActionStatus.CANCELLED.value,
                now=now,
                resolved_by=None,
                resolution_payload={"reason": reason},
            )
        return len(actions)

    async def expire(self, action: OrderRequiredAction, *, now: datetime.datetime) -> OrderRequiredAction:
        return await self._close(
            action,
            new_status=RequiredActionStatus.EXPIRED.value,
            now=now,
            resolved_by=None,
            resolution_payload={"reason": "DEADLINE_PASSED"},
        )

    async def _close(
        self,
        action: OrderRequiredAction,
        *,
        new_status: str,
        now: datetime.datetime,
        resolved_by: uuid.UUID | None,
        resolution_payload: dict,
    ) -> OrderRequiredAction:
        action.status = new_status
        action.resolution_payload = resolution_payload
        if new_status == RequiredActionStatus.RESOLVED.value:
            action.resolved_at = now
            action.resolved_by = resolved_by
        elif new_status == RequiredActionStatus.EXPIRED.value:
            action.expired_at = now
        else:
            action.cancelled_at = now
        await self._outbox.enqueue(
            OrderEvent.REQUIRED_ACTION_RESOLVED,
            {
                "orderId": str(action.order_id),
                "actionId": str(action.id),
                "actionType": action.action_type,
                "status": new_status,
            },
            aggregate_id=action.id,
            aggregate_type="OrderRequiredAction",
        )
        return action

    async def list_for_order(self, order_id: uuid.UUID, *, unresolved_only: bool) -> list[OrderRequiredAction]:
        return await self._actions.list_for_order(order_id, unresolved_only=unresolved_only)

    async def get_for_order(self, order_id: uuid.UUID, action_id: uuid.UUID) -> OrderRequiredAction:
        """Nested-id verification against the resolved parent, same BOLA
        rule `OrderQueryService` applies to seller orders: an action fetched
        under the wrong order id is indistinguishable from a nonexistent one.
        """
        action = await self._actions.get_by_id(action_id)
        if action is None or action.order_id != order_id:
            raise OrderError.for_code("ORDER_REQUIRED_ACTION_NOT_FOUND")
        return action
