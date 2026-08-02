"""Cancellation with real compensation (Orders spec 6.9, 11.6-11.8, 12.9,
13.5, 17.7, 19.17).

Cancellation is where this build's Iteration-3 work finally has something
to compensate: a seller order can hold *reserved* stock (pre-payment) or
*committed* stock plus captured money (post-payment), and both have to be
unwound. The compensation primitives already existed
(`PharmaciesAdapter.release_stock` from Iteration 3, plus `return_stock`
added alongside this service, and the Payments mock's `request_refund`);
this service is what wires them into a policy-checked flow.

Deliberate simplifications, all documented in ORDERS_MODULE_HANDOFF.md:

- **No saga.** Spec 17.7 runs cancellation as an orchestrated saga with
  retryable compensation steps (`order_saga_instances`/`_steps`, spec
  19.25-19.26). None of that exists. Compensation here runs inline in the
  request transaction, so it is atomic — stock, money, and status either
  all move or none do — at the cost of no retry if the *external* refund
  call fails. That failure is surfaced as `ORDER_REFUND_FAILED` (502) with
  the cancellation row left `FAILED` rather than silently swallowed, which
  is the honest behaviour without a retry queue. `order_cancellations` is
  deliberately written *before* compensation runs so a failed attempt
  leaves a record.
- **No cancellation fee.** `cancellation_fee` is always zero — there is no
  policy engine to compute one (`seller_orders.cancellation_policy_snapshot`
  is a placeholder note, not a rule set). `refundable_amount` is the whole
  captured amount.
- **No separate refund aggregate.** A refund is an
  `order_payment_allocations` row (`allocation_type=REFUND`) plus a
  `REFUND` external reference, not an `order_refund_requests` row (spec
  19.18) — nothing needs a refund to have its own multi-step lifecycle yet.
- **Partial (per-item) cancellation is not supported.** The unit of
  cancellation is a whole seller order. Per-item cancellation needs the
  requote/change-proposal machinery (spec 12.5) that isn't built, and
  partially cancelling a group would leave a price that no longer matches
  any accepted quote.

Eligibility (`_ELIGIBLE_BY_REQUESTER`) is the real authorisation content
here, and it differs by *who* is asking rather than being one shared list:
a customer loses the right to cancel unilaterally once the pharmacy has
started picking (`PROCESSING`/`READY`), while the seller and back office do
not. That asymmetry is the point — spec 12.9 requires a seller reason and
compensation plan precisely because seller-initiated cancellation of work
already underway is a different act from a customer changing their mind.
"""

from __future__ import annotations

import datetime
import uuid
from decimal import Decimal

from app.modules.orders.application.order_recalculation import recalculate_order
from app.modules.orders.application.required_action_service import RequiredActionService
from app.modules.orders.domain.enums import (
    ACTIVE_PRESCRIPTION_ALLOCATION_STATUSES,
    ActorType,
    CancellationRequesterType,
    CancellationStatus,
    ExternalReferenceType,
    ExternalSystem,
    FulfilmentStatus,
    InventoryStatus,
    ItemStatus,
    PaymentStatus,
    PrescriptionAllocationStatus,
    PrescriptionStatus,
    RefundStatus,
    SellerCommercialStatus,
)
from app.modules.orders.domain.events import OrderEvent
from app.modules.orders.domain.exceptions import OrderError
from app.modules.orders.domain.models import (
    Order,
    OrderCancellation,
    OrderPaymentAllocation,
    SellerOrder,
    SellerOrderStatusHistory,
)
from app.modules.orders.infrastructure.pharmacies_adapter import PharmaciesAdapter
from app.modules.orders.infrastructure.prescriptions_adapter import PrescriptionsAdapter
from app.shared.payments.port import PaymentPort

# Which seller-order commercial statuses each requester may cancel from.
# A customer cannot unilaterally cancel once fulfilment has started; the
# seller and back office can (with a reason), because they are the ones who
# can actually stop the work.
#
# `AWAITING_SELLER` (Iteration 4) is cancellable by everyone including the
# customer: nothing has been paid and no pharmacist has committed to
# anything, so a customer who changes their mind while waiting for a
# prescription review is in the weakest-commitment state there is.
_ELIGIBLE_BY_REQUESTER: dict[str, frozenset[str]] = {
    CancellationRequesterType.CUSTOMER.value: frozenset(
        {
            SellerCommercialStatus.AWAITING_SELLER.value,
            SellerCommercialStatus.AWAITING_PAYMENT.value,
            SellerCommercialStatus.CONFIRMED.value,
        }
    ),
    CancellationRequesterType.SELLER.value: frozenset(
        {
            SellerCommercialStatus.AWAITING_SELLER.value,
            SellerCommercialStatus.AWAITING_PAYMENT.value,
            SellerCommercialStatus.CONFIRMED.value,
            SellerCommercialStatus.PROCESSING.value,
            SellerCommercialStatus.READY.value,
        }
    ),
    CancellationRequesterType.BACK_OFFICE.value: frozenset(
        {
            SellerCommercialStatus.AWAITING_SELLER.value,
            SellerCommercialStatus.AWAITING_PAYMENT.value,
            SellerCommercialStatus.CONFIRMED.value,
            SellerCommercialStatus.PROCESSING.value,
            SellerCommercialStatus.READY.value,
            SellerCommercialStatus.ON_HOLD.value,
        }
    ),
    CancellationRequesterType.SYSTEM.value: frozenset(
        {
            SellerCommercialStatus.AWAITING_SELLER.value,
            SellerCommercialStatus.AWAITING_PAYMENT.value,
            SellerCommercialStatus.CONFIRMED.value,
        }
    ),
}

_REQUESTER_TO_ACTOR = {
    CancellationRequesterType.CUSTOMER.value: ActorType.CUSTOMER.value,
    CancellationRequesterType.SELLER.value: ActorType.SELLER.value,
    CancellationRequesterType.BACK_OFFICE.value: ActorType.BACK_OFFICE.value,
    CancellationRequesterType.SYSTEM.value: ActorType.SYSTEM.value,
}


class CancellationService:
    def __init__(
        self,
        orders,
        seller_orders,
        order_items,
        payment_allocations,
        inventory_reservations,
        cancellations,
        external_references,
        history,
        outbox,
        pharmacies: PharmaciesAdapter,
        payment_adapter: PaymentPort,
        required_actions: RequiredActionService,
        prescriptions: PrescriptionsAdapter,
        prescription_allocations,
    ) -> None:
        self._orders = orders
        self._seller_orders = seller_orders
        self._order_items = order_items
        self._payment_allocations = payment_allocations
        self._inventory_reservations = inventory_reservations
        self._cancellations = cancellations
        self._external_references = external_references
        self._history = history
        self._outbox = outbox
        self._pharmacies = pharmacies
        self._payment_adapter = payment_adapter
        self._required_actions = required_actions
        self._prescriptions = prescriptions
        self._prescription_allocations = prescription_allocations

    # --- public API ---------------------------------------------------------

    async def cancel_seller_order(
        self,
        order: Order,
        seller_order_id: uuid.UUID,
        *,
        requester_type: str,
        requested_by_user_id: uuid.UUID | None,
        reason_code: str,
        customer_comments: str | None = None,
        internal_comments: str | None = None,
        expected_version: int | None = None,
        now: datetime.datetime,
    ) -> tuple[OrderCancellation, SellerOrder]:
        """Spec 11.6 / 12.9 / 13.5 — one seller order, all three
        requester types.
        """
        seller_order = await self._seller_orders.get_by_id_for_update(seller_order_id)
        if seller_order is None or seller_order.order_id != order.id:
            raise OrderError.for_code("SELLER_ORDER_NOT_FOUND")
        if expected_version is not None and seller_order.version != expected_version:
            raise OrderError.for_code("SELLER_ORDER_VERSION_CONFLICT")

        eligible = _ELIGIBLE_BY_REQUESTER[requester_type]
        if seller_order.commercial_status not in eligible:
            raise OrderError.for_code(
                "ORDER_CANCELLATION_NOT_ALLOWED",
                details={
                    "commercialStatus": seller_order.commercial_status,
                    "cancellableFrom": sorted(eligible),
                    "requesterType": requester_type,
                },
            )

        cancellation = OrderCancellation(
            order_id=order.id,
            seller_order_id=seller_order.id,
            requested_by_user_id=requested_by_user_id,
            requester_type=requester_type,
            status=CancellationStatus.COMPENSATING.value,
            reason_code=reason_code,
            customer_comments=customer_comments,
            internal_comments=internal_comments,
            requested_scope={"scope": "SELLER_ORDER", "sellerOrderIds": [str(seller_order.id)]},
            policy_result={
                "eligible": True,
                "fromStatus": seller_order.commercial_status,
                "feePolicy": "NONE_AVAILABLE",
                "note": "No cancellation-policy engine exists; every eligible cancellation is fee-free.",
            },
            currency=seller_order.currency,
        )
        await self._cancellations.add(cancellation)
        await self._outbox.enqueue(
            OrderEvent.CANCELLATION_REQUESTED,
            {
                "orderId": str(order.id),
                "sellerOrderId": str(seller_order.id),
                "cancellationId": str(cancellation.id),
                "requesterType": requester_type,
                "reasonCode": reason_code,
            },
            aggregate_id=cancellation.id,
            aggregate_type="OrderCancellation",
        )

        compensations = await self._compensate(order, seller_order, cancellation, now=now)

        cancellation.compensation_plan = {"steps": compensations}
        cancellation.status = CancellationStatus.COMPLETED.value
        cancellation.completed_at = now

        await recalculate_order(
            self._orders, self._seller_orders, order.id, refunded_delta=Decimal(cancellation.refundable_amount)
        )
        await self._outbox.enqueue(
            OrderEvent.CANCELLATION_COMPLETED,
            {
                "orderId": str(order.id),
                "sellerOrderId": str(seller_order.id),
                "cancellationId": str(cancellation.id),
                "refundedAmount": str(cancellation.refundable_amount),
            },
            aggregate_id=cancellation.id,
            aggregate_type="OrderCancellation",
        )
        return cancellation, seller_order

    async def cancel_order(
        self,
        order: Order,
        *,
        requester_type: str,
        requested_by_user_id: uuid.UUID | None,
        reason_code: str,
        customer_comments: str | None = None,
        internal_comments: str | None = None,
        now: datetime.datetime,
    ) -> tuple[OrderCancellation, list[dict]]:
        """Spec 11.7 — "requests cancellation of every eligible seller order
        and returns per-seller outcomes".

        Ineligible siblings are reported, not fatal: a parent cancel where
        one seller order is already `COMPLETED` still cancels the rest. Only
        a request where *nothing* is eligible is an error, since otherwise
        the caller gets a 200 that changed nothing.
        """
        children = await self._seller_orders.list_for_order(order.id)
        eligible = _ELIGIBLE_BY_REQUESTER[requester_type]
        targets = [child for child in children if child.commercial_status in eligible]
        if not targets:
            raise OrderError.for_code(
                "ORDER_CANCELLATION_NOTHING_ELIGIBLE",
                details={"sellerOrderStatuses": sorted({child.commercial_status for child in children})},
            )
        target_ids = {child.id for child in targets}

        cancellation = OrderCancellation(
            order_id=order.id,
            seller_order_id=None,
            requested_by_user_id=requested_by_user_id,
            requester_type=requester_type,
            status=CancellationStatus.COMPENSATING.value,
            reason_code=reason_code,
            customer_comments=customer_comments,
            internal_comments=internal_comments,
            requested_scope={"scope": "ORDER", "sellerOrderIds": [str(child.id) for child in targets]},
            policy_result={
                "eligible": True,
                "skipped": [
                    {"sellerOrderId": str(child.id), "commercialStatus": child.commercial_status}
                    for child in children
                    if child.id not in target_ids
                ],
                "feePolicy": "NONE_AVAILABLE",
            },
            currency=order.currency,
        )
        await self._cancellations.add(cancellation)
        await self._outbox.enqueue(
            OrderEvent.CANCELLATION_REQUESTED,
            {"orderId": str(order.id), "cancellationId": str(cancellation.id), "requesterType": requester_type},
            aggregate_id=cancellation.id,
            aggregate_type="OrderCancellation",
        )

        outcomes: list[dict] = []
        for child in targets:
            # Re-read under a row lock: `list_for_order` is an unlocked read,
            # and a concurrent payment could otherwise move a child between
            # the eligibility check and the compensation. `_compensate`
            # accumulates each child's refund into
            # `cancellation.refundable_amount`, so the parent row ends up
            # holding the total.
            locked = await self._seller_orders.get_by_id_for_update(child.id)
            if locked is None or locked.commercial_status not in eligible:
                outcomes.append(
                    {
                        "sellerOrderId": str(child.id),
                        "outcome": "SKIPPED",
                        "commercialStatus": locked.commercial_status if locked else None,
                    }
                )
                continue
            steps = await self._compensate(order, locked, cancellation, now=now)
            outcomes.append(
                {
                    "sellerOrderId": str(locked.id),
                    "outcome": "CANCELLED",
                    "commercialStatus": locked.commercial_status,
                    "steps": steps,
                }
            )

        cancellation.compensation_plan = {"sellerOrders": outcomes}
        cancellation.status = (
            CancellationStatus.COMPLETED.value
            if all(outcome["outcome"] == "CANCELLED" for outcome in outcomes)
            else CancellationStatus.PARTIALLY_COMPLETED.value
        )
        cancellation.completed_at = now

        await recalculate_order(
            self._orders, self._seller_orders, order.id, refunded_delta=Decimal(cancellation.refundable_amount)
        )
        await self._outbox.enqueue(
            OrderEvent.CANCELLATION_COMPLETED
            if cancellation.status == CancellationStatus.COMPLETED.value
            else OrderEvent.CANCELLATION_PARTIALLY_COMPLETED,
            {"orderId": str(order.id), "cancellationId": str(cancellation.id), "sellerOrders": outcomes},
            aggregate_id=cancellation.id,
            aggregate_type="OrderCancellation",
        )
        return cancellation, outcomes

    async def get_cancellation(self, order: Order, cancellation_id: uuid.UUID) -> OrderCancellation:
        """Spec 11.8. Nested-id verification against the resolved parent,
        same BOLA rule the rest of the module applies.
        """
        cancellation = await self._cancellations.get_by_id(cancellation_id)
        if cancellation is None or cancellation.order_id != order.id:
            raise OrderError.for_code("ORDER_CANCELLATION_NOT_FOUND")
        return cancellation

    async def list_cancellations(self, order_id: uuid.UUID) -> list[OrderCancellation]:
        return await self._cancellations.list_for_order(order_id)

    # --- compensation ------------------------------------------------------

    async def _compensate(
        self, order: Order, seller_order: SellerOrder, cancellation: OrderCancellation, *, now: datetime.datetime
    ) -> list[dict]:
        """Unwinds stock and money for one seller order, then moves it to
        `CANCELLED`. Accumulates `cancellation.refundable_amount` so a
        parent-scope cancellation ends up with the total across children.
        """
        steps: list[dict] = []
        items = await self._order_items.list_for_seller_order(seller_order.id)
        cancellable_items = [item for item in items if item.status == ItemStatus.APPROVED.value]

        steps.append(await self._unwind_inventory(seller_order, cancellable_items, now=now))
        prescription_step = await self._unwind_prescriptions(seller_order, cancellation, now=now)
        if prescription_step is not None:
            steps.append(prescription_step)
        refund_step = await self._unwind_payment(order, seller_order, cancellation, now=now)
        if refund_step is not None:
            steps.append(refund_step)

        for item in cancellable_items:
            item.status = ItemStatus.CANCELLED.value
            # The `fulfilled + cancelled <= approved` CHECK constraint means
            # only the not-yet-fulfilled remainder may be marked cancelled.
            item.cancelled_quantity = item.approved_quantity - item.fulfilled_quantity

        closed_actions = await self._required_actions.cancel_for_seller_order(
            seller_order.id, reason=f"SELLER_ORDER_CANCELLED:{cancellation.reason_code}", now=now
        )
        if closed_actions:
            steps.append({"step": "CANCEL_REQUIRED_ACTIONS", "outcome": "DONE", "count": closed_actions})

        previous_commercial = seller_order.commercial_status
        seller_order.commercial_status = SellerCommercialStatus.CANCELLED.value
        seller_order.cancelled_at = now
        if seller_order.fulfilment_status != FulfilmentStatus.NOT_STARTED.value:
            seller_order.fulfilment_status = FulfilmentStatus.CANCELLED.value
        seller_order.settlement_status = "NOT_ELIGIBLE"

        await self._history.add_seller_order_status(
            SellerOrderStatusHistory(
                seller_order_id=seller_order.id,
                status_dimension="COMMERCIAL",
                previous_status=previous_commercial,
                new_status=seller_order.commercial_status,
                actor_user_id=cancellation.requested_by_user_id,
                actor_type=_REQUESTER_TO_ACTOR[cancellation.requester_type],
                source_type="CANCELLATION",
                source_reference=str(cancellation.id),
                reason_code=cancellation.reason_code,
            )
        )
        return steps

    async def _unwind_inventory(self, seller_order: SellerOrder, items, *, now: datetime.datetime) -> dict:
        """`RESERVED` stock is released (the reservation is undone);
        `COMMITTED` stock is returned to on-hand (the sale is reversed).
        These are genuinely different inventory movements in Pharmacies —
        see `PharmaciesAdapter.release_stock` vs. `return_stock`.
        """
        reservation = await self._inventory_reservations.get_by_seller_order_for_update(seller_order.id)
        source_reference = f"cancellation:{seller_order.id}"

        if seller_order.inventory_status == InventoryStatus.RESERVED.value:
            for item in items:
                await self._pharmacies.release_stock(
                    item.listing_id, quantity=item.approved_quantity, source_reference=source_reference
                )
            seller_order.inventory_status = InventoryStatus.RELEASED.value
            if reservation is not None:
                reservation.status = InventoryStatus.RELEASED.value
            await self._record_inventory_history(seller_order, InventoryStatus.RELEASED.value, now=now)
            return {"step": "RELEASE_RESERVATION", "outcome": "DONE"}

        if seller_order.inventory_status == InventoryStatus.COMMITTED.value:
            for item in items:
                await self._pharmacies.return_stock(
                    item.listing_id,
                    quantity=item.approved_quantity - item.fulfilled_quantity,
                    source_reference=source_reference,
                )
            # `INVALIDATED`, not `RELEASED`: the reservation was already
            # converted into a sale, so what happened here is that a
            # completed allocation was reversed, not that a pending hold was
            # dropped. The distinction matters to the reconciliation job.
            seller_order.inventory_status = InventoryStatus.INVALIDATED.value
            if reservation is not None:
                reservation.status = InventoryStatus.INVALIDATED.value
            await self._record_inventory_history(seller_order, InventoryStatus.INVALIDATED.value, now=now)
            return {"step": "RETURN_COMMITTED_STOCK", "outcome": "DONE"}

        return {"step": "INVENTORY", "outcome": "NOTHING_TO_UNWIND", "inventoryStatus": seller_order.inventory_status}

    async def _unwind_prescriptions(
        self, seller_order: SellerOrder, cancellation: OrderCancellation, *, now: datetime.datetime
    ) -> dict | None:
        """Releases any live dispense claim back to the prescription's
        available balance (Iteration 4).

        This is the prescription analogue of releasing reserved stock, and
        it matters for the same reason: a claim that outlives its order
        silently subtracts from what the patient may still be dispensed
        elsewhere, and nothing else would ever give it back except the
        claim's own expiry — which is set to hours, not minutes, precisely
        because it has to survive picking.

        An **already-dispensed** allocation is deliberately left alone. The
        medicine has physically changed hands; cancelling the commercial
        order refunds the money and returns the stock, but it cannot un-take
        a dose, and reversing the dispensation would tell the prescription it
        may be filled again. Reversal is Prescriptions' own explicit,
        pharmacist-attested act (`reverse_dispensation`), not a side effect
        of an Orders cancellation.
        """
        allocations = await self._prescription_allocations.list_for_seller_order_for_update(seller_order.id)
        if not allocations:
            return None

        released: list[str] = []
        seen_claims: set[uuid.UUID] = set()
        for allocation in allocations:
            if allocation.status not in ACTIVE_PRESCRIPTION_ALLOCATION_STATUSES:
                continue
            if allocation.dispense_claim_id not in seen_claims:
                seen_claims.add(allocation.dispense_claim_id)
                if await self._prescriptions.release_claim(
                    allocation.dispense_claim_id, pharmacy_id=seller_order.seller_id, now=now
                ):
                    released.append(str(allocation.dispense_claim_id))
            allocation.status = PrescriptionAllocationStatus.RELEASED.value

        dispensed = any(a.status == PrescriptionAllocationStatus.DISPENSED.value for a in allocations)
        if not dispensed:
            previous = seller_order.prescription_status
            seller_order.prescription_status = PrescriptionStatus.RELEASED.value
            await self._history.add_seller_order_status(
                SellerOrderStatusHistory(
                    seller_order_id=seller_order.id,
                    status_dimension="PRESCRIPTION",
                    previous_status=previous,
                    new_status=seller_order.prescription_status,
                    actor_user_id=cancellation.requested_by_user_id,
                    actor_type=_REQUESTER_TO_ACTOR[cancellation.requester_type],
                    source_type="CANCELLATION",
                    source_reference=str(cancellation.id),
                    reason_code=cancellation.reason_code,
                )
            )

        if released:
            return {"step": "RELEASE_PRESCRIPTION_CLAIM", "outcome": "DONE", "claimIds": released}
        return {
            "step": "PRESCRIPTION",
            "outcome": "ALREADY_DISPENSED" if dispensed else "NOTHING_TO_UNWIND",
            "prescriptionStatus": seller_order.prescription_status,
        }

    async def _unwind_payment(
        self, order: Order, seller_order: SellerOrder, cancellation: OrderCancellation, *, now: datetime.datetime
    ) -> dict | None:
        if seller_order.payment_status != PaymentStatus.PAID.value or seller_order.captured_amount <= 0:
            return None

        allocation = await self._payment_allocations.get_by_seller_order(seller_order.id)
        if allocation is None:
            # Paid with no allocation row is a data-integrity problem, not a
            # cancellation problem: flag it for reconciliation instead of
            # silently skipping the refund.
            seller_order.payment_status = PaymentStatus.RECONCILIATION_REQUIRED.value
            await self._outbox.enqueue(
                OrderEvent.PAYMENT_RECONCILIATION_REQUIRED,
                {"orderId": str(order.id), "sellerOrderId": str(seller_order.id), "reason": "MISSING_ALLOCATION"},
                aggregate_id=seller_order.id,
                aggregate_type="SellerOrder",
            )
            return {"step": "REFUND", "outcome": "RECONCILIATION_REQUIRED"}

        refund_amount = Decimal(seller_order.captured_amount) - Decimal(cancellation.cancellation_fee)
        try:
            refund_reference = await self._payment_adapter.request_refund(
                payment_reference=allocation.payment_reference,
                amount=float(refund_amount),
                reason=cancellation.reason_code,
            )
        except Exception as exc:  # noqa: BLE001 — surfaced, not swallowed; see module docstring
            cancellation.status = CancellationStatus.FAILED.value
            cancellation.failed_at = now
            raise OrderError.for_code("ORDER_REFUND_FAILED", details={"cause": str(exc)[:200]}) from exc

        await self._payment_allocations.add(
            OrderPaymentAllocation(
                order_id=order.id,
                seller_order_id=seller_order.id,
                payment_reference=refund_reference,
                allocation_type="REFUND",
                status="COMPLETED",
                amount=refund_amount,
                currency=seller_order.currency,
            )
        )
        await self._external_references.register(
            order_id=order.id,
            seller_order_id=seller_order.id,
            reference_type=ExternalReferenceType.REFUND.value,
            external_system=ExternalSystem.PAYMENTS.value,
            external_reference=refund_reference,
            status="COMPLETED",
            metadata={
                "amount": str(refund_amount),
                "currency": seller_order.currency,
                "reason": cancellation.reason_code,
            },
        )

        previous_payment = seller_order.payment_status
        seller_order.refunded_amount = Decimal(seller_order.refunded_amount) + refund_amount
        seller_order.payment_status = (
            PaymentStatus.REFUNDED.value
            if seller_order.refunded_amount >= seller_order.captured_amount
            else PaymentStatus.PARTIALLY_REFUNDED.value
        )
        seller_order.refund_status = RefundStatus.COMPLETED.value
        cancellation.refundable_amount = Decimal(cancellation.refundable_amount) + refund_amount

        await self._history.add_seller_order_status(
            SellerOrderStatusHistory(
                seller_order_id=seller_order.id,
                status_dimension="PAYMENT",
                previous_status=previous_payment,
                new_status=seller_order.payment_status,
                actor_user_id=cancellation.requested_by_user_id,
                actor_type=_REQUESTER_TO_ACTOR[cancellation.requester_type],
                source_type="CANCELLATION_REFUND",
                source_reference=refund_reference,
                reason_code=cancellation.reason_code,
            )
        )
        await self._outbox.enqueue(
            OrderEvent.REFUND_COMPLETED,
            {
                "orderId": str(order.id),
                "sellerOrderId": str(seller_order.id),
                "refundReference": refund_reference,
                "amount": str(refund_amount),
            },
            aggregate_id=seller_order.id,
            aggregate_type="SellerOrder",
        )
        return {"step": "REFUND", "outcome": "DONE", "amount": str(refund_amount), "reference": refund_reference}

    async def _record_inventory_history(
        self, seller_order: SellerOrder, new_status: str, *, now: datetime.datetime
    ) -> None:
        await self._history.add_seller_order_status(
            SellerOrderStatusHistory(
                seller_order_id=seller_order.id,
                status_dimension="INVENTORY",
                previous_status=None,
                new_status=new_status,
                actor_type=ActorType.SYSTEM.value,
                source_type="CANCELLATION",
                source_reference=str(seller_order.id),
            )
        )
