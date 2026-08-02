"""OTC payment initiation and event handling (Orders spec sections 11.5,
17.6, 22.8, 23.5).

Uses the existing shared Payments mock (`app.shared.payments.port`) —
the same one `app.modules.appointments.application.payment_event_service`
already uses — rather than inventing a second mock. Its interface is
typed for Appointments (`request_payment(appointment_id=...)`); the
parameter is passed the seller order's id, which works functionally
(it's just an opaque UUID reference to the mock) but is a real naming
wart worth fixing if this port is ever generalised or replaced.

Since the mock never calls back on its own (no real gateway exists to
call a webhook), `handle_payment_completed`/`handle_payment_failed` are
invoked directly — by tests, or by the back-office "simulate payment
outcome" endpoint — standing in for the missing webhook exactly the way
`app.modules.appointments.api.backoffice_routes.simulate_payment_event`
already does for Appointments. Both handlers are idempotent via
`OrderProcessedEventRepository`, mirroring
`PaymentEventService.handle_payment_completed`'s own event-id dedup.

One allocation row per seller order, `allocation_type=CAPTURE` created
directly at initiation (no separate `AUTHORISATION` step) — this MVP
does immediate authorise-and-capture for OTC, per the spec's own
recommended-MVP note in section 36 ("Rx capture after pharmacist
approval and final pricing" implies OTC can capture immediately).

`expire_unpaid` is the counterpart the first payment session was missing:
without it, a customer who placed an order and walked away held reserved
stock forever. It is driven by `application/scheduled_tasks.py` off the
`payment_deadline` placement now stamps on every reserved seller order.
"""

from __future__ import annotations

import datetime
import uuid
from decimal import Decimal

from app.modules.orders.application.order_recalculation import recalculate_order
from app.modules.orders.application.required_action_service import RequiredActionService
from app.modules.orders.domain.enums import (
    ActorType,
    ExternalReferenceType,
    ExternalSystem,
    InventoryStatus,
    ItemStatus,
    PaymentStatus,
    RequiredActionType,
    SellerCommercialStatus,
)
from app.modules.orders.domain.events import OrderEvent
from app.modules.orders.domain.exceptions import OrderError
from app.modules.orders.domain.models import Order, OrderPaymentAllocation, SellerOrder, SellerOrderStatusHistory
from app.modules.orders.infrastructure.pharmacies_adapter import PharmaciesAdapter
from app.shared.payments.port import PaymentPort


class PaymentService:
    def __init__(
        self,
        orders,
        seller_orders,
        order_items,
        payment_allocations,
        inventory_reservations,
        processed_events,
        history,
        outbox,
        pharmacies: PharmaciesAdapter,
        payment_adapter: PaymentPort,
        external_references,
        required_actions: RequiredActionService,
    ) -> None:
        self._orders = orders
        self._seller_orders = seller_orders
        self._order_items = order_items
        self._payment_allocations = payment_allocations
        self._inventory_reservations = inventory_reservations
        self._processed_events = processed_events
        self._history = history
        self._outbox = outbox
        self._pharmacies = pharmacies
        self._payment_adapter = payment_adapter
        self._external_references = external_references
        self._required_actions = required_actions

    async def initiate_payment(
        self,
        order: Order,
        *,
        seller_order_ids: list[uuid.UUID],
        actor_user_id: uuid.UUID,
        now: datetime.datetime,
    ) -> list[SellerOrder]:
        touched: list[SellerOrder] = []
        for seller_order_id in seller_order_ids:
            seller_order = await self._seller_orders.get_by_id_for_update(seller_order_id)
            if seller_order is None or seller_order.order_id != order.id:
                raise OrderError.for_code("SELLER_ORDER_NOT_FOUND")
            if seller_order.commercial_status != SellerCommercialStatus.AWAITING_PAYMENT.value:
                raise OrderError.for_code("ORDER_PAYMENT_REQUIRED")
            if seller_order.inventory_status != InventoryStatus.RESERVED.value:
                raise OrderError.for_code("ORDER_PAYMENT_NOT_RESERVED")

            # The seller order's own `payment_deadline` (set at placement,
            # and what the expiry job keys off) is the authoritative deadline
            # — passing anything else here would let the gateway's window and
            # ours disagree about when the reservation may be released.
            result = await self._payment_adapter.request_payment(
                appointment_id=seller_order.id,
                payer_user_id=actor_user_id,
                amount=float(seller_order.total_amount),
                currency=seller_order.currency,
                deadline=seller_order.payment_deadline or now,
                idempotency_reference=str(seller_order.id),
            )
            await self._payment_allocations.add(
                OrderPaymentAllocation(
                    order_id=order.id,
                    seller_order_id=seller_order.id,
                    payment_reference=result.payment_reference,
                    allocation_type="CAPTURE",
                    status="PENDING",
                    amount=seller_order.total_amount,
                    currency=seller_order.currency,
                )
            )
            await self._external_references.register(
                order_id=order.id,
                seller_order_id=seller_order.id,
                reference_type=ExternalReferenceType.PAYMENT_INTENT.value,
                external_system=ExternalSystem.PAYMENTS.value,
                external_reference=result.payment_reference,
                status="PENDING",
                metadata={"amount": str(seller_order.total_amount), "currency": seller_order.currency},
            )
            previous = seller_order.payment_status
            seller_order.payment_status = PaymentStatus.PENDING.value
            await self._history.add_seller_order_status(
                SellerOrderStatusHistory(
                    seller_order_id=seller_order.id,
                    status_dimension="PAYMENT",
                    previous_status=previous,
                    new_status=seller_order.payment_status,
                    actor_user_id=actor_user_id,
                    actor_type=ActorType.CUSTOMER.value,
                    source_type="PAYMENT_INITIATE",
                    source_reference=result.payment_reference,
                )
            )
            await self._outbox.enqueue(
                OrderEvent.PAYMENT_REQUESTED,
                {
                    "orderId": str(order.id),
                    "sellerOrderId": str(seller_order.id),
                    "paymentReference": result.payment_reference,
                },
                aggregate_id=seller_order.id,
                aggregate_type="SellerOrder",
            )
            touched.append(seller_order)
        return touched

    async def handle_payment_completed(
        self,
        seller_order_id: uuid.UUID,
        *,
        payment_reference: str,
        amount: Decimal,
        currency: str,
        event_id: uuid.UUID,
        actor_user_id: uuid.UUID | None,
        now: datetime.datetime,
    ) -> SellerOrder:
        if await self._processed_events.has_processed(event_id):
            return await self._require_seller_order(seller_order_id)

        seller_order = await self._seller_orders.get_by_id_for_update(seller_order_id)
        if seller_order is None:
            raise OrderError.for_code("SELLER_ORDER_NOT_FOUND")

        allocation = await self._payment_allocations.get_by_seller_order(seller_order_id)
        if allocation is None or allocation.payment_reference != payment_reference:
            await self._processed_events.mark_processed(event_id, "PaymentCompleted")
            raise OrderError.for_code("ORDER_PAYMENT_REFERENCE_MISMATCH")
        if amount != seller_order.total_amount:
            await self._processed_events.mark_processed(event_id, "PaymentCompleted")
            raise OrderError.for_code("ORDER_PAYMENT_AMOUNT_MISMATCH")
        if currency != seller_order.currency:
            await self._processed_events.mark_processed(event_id, "PaymentCompleted")
            raise OrderError.for_code("ORDER_PAYMENT_CURRENCY_MISMATCH")

        if seller_order.commercial_status == SellerCommercialStatus.CONFIRMED.value:
            await self._processed_events.mark_processed(event_id, "PaymentCompleted")
            return seller_order  # already applied — safe replay
        if seller_order.commercial_status != SellerCommercialStatus.AWAITING_PAYMENT.value:
            await self._processed_events.mark_processed(event_id, "PaymentCompleted")
            raise OrderError.for_code("ORDER_STATE_INVALID")

        items = await self._order_items.list_for_seller_order(seller_order_id)
        for item in items:
            if item.status == ItemStatus.APPROVED.value:
                await self._pharmacies.commit_stock(
                    item.listing_id, quantity=item.approved_quantity, source_reference=f"payment:{payment_reference}"
                )

        reservation = await self._inventory_reservations.get_by_seller_order_for_update(seller_order_id)
        if reservation is not None:
            reservation.status = InventoryStatus.COMMITTED.value

        allocation.status = "COMPLETED"
        previous_commercial = seller_order.commercial_status
        previous_inventory = seller_order.inventory_status
        seller_order.commercial_status = SellerCommercialStatus.CONFIRMED.value
        seller_order.payment_status = PaymentStatus.PAID.value
        # The seller order's own inventory dimension has to move too, not
        # just the reservation projection's: it is what every later reader
        # (cancellation compensation, reconciliation, the seller DTO) uses to
        # decide whether stock is still merely *held* or has actually been
        # *sold*. Leaving it at `RESERVED` made a post-payment cancellation
        # try to release a reservation that no longer existed — a no-op —
        # instead of returning the sold units to on-hand.
        seller_order.inventory_status = InventoryStatus.COMMITTED.value
        seller_order.captured_amount = seller_order.total_amount
        seller_order.confirmed_at = now

        await self._history.add_seller_order_status(
            SellerOrderStatusHistory(
                seller_order_id=seller_order.id,
                status_dimension="INVENTORY",
                previous_status=previous_inventory,
                new_status=seller_order.inventory_status,
                actor_user_id=actor_user_id,
                actor_type=ActorType.SYSTEM.value,
                source_type="PAYMENT_COMPLETED",
                source_reference=payment_reference,
            )
        )
        await self._history.add_seller_order_status(
            SellerOrderStatusHistory(
                seller_order_id=seller_order.id,
                status_dimension="PAYMENT",
                previous_status="PENDING",
                new_status=PaymentStatus.PAID.value,
                actor_user_id=actor_user_id,
                actor_type=ActorType.SYSTEM.value,
                source_type="PAYMENT_COMPLETED",
                source_reference=payment_reference,
            )
        )
        await self._history.add_seller_order_status(
            SellerOrderStatusHistory(
                seller_order_id=seller_order.id,
                status_dimension="COMMERCIAL",
                previous_status=previous_commercial,
                new_status=seller_order.commercial_status,
                actor_user_id=actor_user_id,
                actor_type=ActorType.SYSTEM.value,
                source_type="PAYMENT_COMPLETED",
                source_reference=payment_reference,
            )
        )
        await self._required_actions.resolve_for_seller_order(
            seller_order.id,
            action_type=RequiredActionType.PAYMENT_REQUIRED.value,
            resolved_by=actor_user_id,
            resolution_payload={"paymentReference": payment_reference, "amount": str(amount)},
            now=now,
        )
        await self._external_references.register(
            order_id=seller_order.order_id,
            seller_order_id=seller_order.id,
            reference_type=ExternalReferenceType.PAYMENT_CAPTURE.value,
            external_system=ExternalSystem.PAYMENTS.value,
            external_reference=payment_reference,
            status="COMPLETED",
            metadata={"amount": str(amount), "currency": currency},
        )
        await self._processed_events.mark_processed(event_id, "PaymentCompleted")
        await self._outbox.enqueue(
            OrderEvent.SELLER_ORDER_CONFIRMED,
            {"sellerOrderId": str(seller_order.id), "paymentReference": payment_reference},
            aggregate_id=seller_order.id,
            aggregate_type="SellerOrder",
        )

        await recalculate_order(
            self._orders, self._seller_orders, seller_order.order_id, captured_delta=seller_order.total_amount
        )
        return seller_order

    async def handle_payment_failed(
        self,
        seller_order_id: uuid.UUID,
        *,
        payment_reference: str,
        reason: str | None,
        event_id: uuid.UUID,
        actor_user_id: uuid.UUID | None,
        now: datetime.datetime,
    ) -> SellerOrder:
        if await self._processed_events.has_processed(event_id):
            return await self._require_seller_order(seller_order_id)

        seller_order = await self._seller_orders.get_by_id_for_update(seller_order_id)
        if seller_order is None:
            raise OrderError.for_code("SELLER_ORDER_NOT_FOUND")

        allocation = await self._payment_allocations.get_by_seller_order(seller_order_id)
        if allocation is not None and allocation.payment_reference == payment_reference:
            allocation.status = "FAILED"

        if seller_order.commercial_status == SellerCommercialStatus.AWAITING_PAYMENT.value:
            items = await self._order_items.list_for_seller_order(seller_order_id)
            for item in items:
                if item.status == ItemStatus.APPROVED.value:
                    await self._pharmacies.release_stock(
                        item.listing_id,
                        quantity=item.approved_quantity,
                        source_reference=f"payment_failed:{payment_reference}",
                    )
            reservation = await self._inventory_reservations.get_by_seller_order_for_update(seller_order_id)
            if reservation is not None:
                reservation.status = InventoryStatus.RELEASED.value

            previous_commercial = seller_order.commercial_status
            seller_order.commercial_status = SellerCommercialStatus.CANCELLED.value
            seller_order.payment_status = PaymentStatus.FAILED.value
            # Kept in step with the reservation projection for the same
            # reason `handle_payment_completed` does — see the comment there.
            seller_order.inventory_status = InventoryStatus.RELEASED.value
            seller_order.cancelled_at = now

            await self._history.add_seller_order_status(
                SellerOrderStatusHistory(
                    seller_order_id=seller_order.id,
                    status_dimension="COMMERCIAL",
                    previous_status=previous_commercial,
                    new_status=seller_order.commercial_status,
                    actor_user_id=actor_user_id,
                    actor_type=ActorType.SYSTEM.value,
                    source_type="PAYMENT_FAILED",
                    source_reference=payment_reference,
                    reason_code=reason,
                )
            )
            await self._required_actions.cancel_for_seller_order(
                seller_order.id, reason=f"PAYMENT_FAILED:{reason or 'UNKNOWN'}", now=now
            )
            await self._outbox.enqueue(
                OrderEvent.PAYMENT_FAILED,
                {"sellerOrderId": str(seller_order.id), "paymentReference": payment_reference, "reason": reason},
                aggregate_id=seller_order.id,
                aggregate_type="SellerOrder",
            )
            await recalculate_order(self._orders, self._seller_orders, seller_order.order_id)

        await self._processed_events.mark_processed(event_id, "PaymentFailed")
        return seller_order

    async def expire_unpaid(self, seller_order: SellerOrder, *, now: datetime.datetime) -> SellerOrder:
        """Releases the reservation and expires a seller order whose payment
        deadline passed (spec 24.1's "expire unpaid seller orders").

        Takes an already-locked `SellerOrder` rather than an id: the caller
        (`application/scheduled_tasks.py`) claims a batch with
        `FOR UPDATE SKIP LOCKED`, and re-fetching here would either
        double-lock or silently pick a row another worker holds. The
        precondition is re-asserted anyway so a stray direct call can't
        expire a paid order.
        """
        if seller_order.commercial_status != SellerCommercialStatus.AWAITING_PAYMENT.value:
            return seller_order

        items = await self._order_items.list_for_seller_order(seller_order.id)
        for item in items:
            if item.status == ItemStatus.APPROVED.value:
                await self._pharmacies.release_stock(
                    item.listing_id,
                    quantity=item.approved_quantity,
                    source_reference=f"payment_expiry:{seller_order.id}",
                )
        reservation = await self._inventory_reservations.get_by_seller_order_for_update(seller_order.id)
        if reservation is not None:
            reservation.status = InventoryStatus.RELEASED.value

        allocation = await self._payment_allocations.get_by_seller_order(seller_order.id)
        if allocation is not None and allocation.status == "PENDING":
            allocation.status = "CANCELLED"

        previous_commercial = seller_order.commercial_status
        seller_order.commercial_status = SellerCommercialStatus.EXPIRED.value
        seller_order.inventory_status = InventoryStatus.RELEASED.value
        seller_order.expired_at = now
        if seller_order.payment_status == PaymentStatus.PENDING.value:
            seller_order.payment_status = PaymentStatus.FAILED.value

        await self._required_actions.cancel_for_seller_order(seller_order.id, reason="PAYMENT_DEADLINE_PASSED", now=now)
        await self._history.add_seller_order_status(
            SellerOrderStatusHistory(
                seller_order_id=seller_order.id,
                status_dimension="COMMERCIAL",
                previous_status=previous_commercial,
                new_status=seller_order.commercial_status,
                actor_type=ActorType.SYSTEM.value,
                source_type="PAYMENT_EXPIRY",
                source_reference=str(seller_order.id),
                reason_code="PAYMENT_DEADLINE_PASSED",
            )
        )
        await self._outbox.enqueue(
            OrderEvent.SELLER_ORDER_EXPIRED,
            {"orderId": str(seller_order.order_id), "sellerOrderId": str(seller_order.id)},
            aggregate_id=seller_order.id,
            aggregate_type="SellerOrder",
        )
        await recalculate_order(self._orders, self._seller_orders, seller_order.order_id)
        return seller_order

    async def _require_seller_order(self, seller_order_id: uuid.UUID) -> SellerOrder:
        seller_order = await self._seller_orders.get_by_id(seller_order_id)
        if seller_order is None:
            raise OrderError.for_code("SELLER_ORDER_NOT_FOUND")
        return seller_order
