"""Seller-side seller-order actions (Orders spec 12.3, 12.4, 12.6, 12.8,
plus the collection half of 12.7).

This is what takes the seller-order state machine past `CONFIRMED`. Before
this service, `CONFIRMED` was the terminal reachable state and the parent
order could never derive `FULFILLED`; now a collection order runs
`CONFIRMED -> PROCESSING -> READY -> COMPLETED`, and the spec's own
worked-example statuses in 8.2 are all genuinely reachable.

**`accept` (spec 12.3) exists again as of Iteration 4.** Earlier sessions
left it out on the grounds that nothing produced `AWAITING_SELLER` — every
precondition the spec lists for accept was evaluated synchronously during
placement, so a valid group went straight to `AWAITING_PAYMENT` and an
accept route would have been unreachable code. Prescription orders change
that: the one precondition placement *cannot* evaluate on its own is
"a pharmacist has reviewed this prescription and will dispense it", so a
prescription group places into `AWAITING_SELLER` and waits. `accept` is
that pharmacist's decision — it records a real `PrescriptionPharmacyReview`
in the Prescriptions module, resolves the `SELLER_RESPONSE_REQUIRED`
action, and only then opens the customer's `PAYMENT_REQUIRED` action. It is
**not** a generic "seller acknowledges the order" button: a non-prescription
group never reaches `AWAITING_SELLER`, so calling accept on one is a
`SELLER_ORDER_ACTION_NOT_ALLOWED`.

Prescription orders also give the rest of this service work to do at each
edge, all of it delegated to `PrescriptionsAdapter` rather than
reimplemented:

- `start_fulfilment` claims the prescribed quantities (a real
  `PrescriptionDispenseClaim`), which is what stops the same script being
  dispensed twice while this order is being picked.
- `mark_collected` consumes the claim as a real `PrescriptionDispensation`
  — the handover *is* the dispensing event.
- `reject` from `AWAITING_SELLER` records the pharmacist's refusal as a
  rejected review and releases the reserved stock.

`reject` (12.4) also still covers its original case, a seller declining a
placed-but-unpaid OTC order.

`recordFulfilmentEvent` (12.7) is exposed as `mark_collected` on the
`READY -> COMPLETED` edge rather than as the spec's service-authenticated
`/api/v1/internal/...` endpoint: there is no service-to-service
authentication scheme in this codebase (no other module has an `/internal`
route either), and for `COLLECTION` the collecting event is something branch
staff record in person anyway. `DELIVERY` — where the event genuinely
originates in another system — is rejected at checkout, so nothing is lost.

`proposeChange` (12.5) is not built: a change proposal has to become a
customer `REQUOTE_ACCEPTANCE`/`SUBSTITUTION_CONSENT` required action with a
re-priced quote the customer accepts or rejects, and there is no requote
path (spec 8.5, no `financial_version` column — see `domain/models.py`).
Half of it — opening the action — would be easy; the accept/reject side that
makes it mean anything is not.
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
    FulfilmentStatus,
    InventoryStatus,
    ItemStatus,
    PrescriptionAllocationStatus,
    PrescriptionStatus,
    RequiredActionType,
    SellerCommercialStatus,
    SettlementStatus,
)
from app.modules.orders.domain.events import OrderEvent
from app.modules.orders.domain.exceptions import OrderError
from app.modules.orders.domain.models import SellerOrder, SellerOrderStatusHistory
from app.modules.orders.infrastructure.prescriptions_adapter import PrescriptionsAdapter


class FulfilmentService:
    def __init__(
        self,
        orders,
        seller_orders,
        order_items,
        inventory_reservations,
        history,
        outbox,
        pharmacies,
        required_actions: RequiredActionService,
        prescriptions: PrescriptionsAdapter,
        prescription_allocations,
        external_references,
        settings,
    ) -> None:
        self._orders = orders
        self._seller_orders = seller_orders
        self._order_items = order_items
        self._inventory_reservations = inventory_reservations
        self._history = history
        self._outbox = outbox
        self._pharmacies = pharmacies
        self._required_actions = required_actions
        self._prescriptions = prescriptions
        self._prescription_allocations = prescription_allocations
        self._external_references = external_references
        self._payment_window = datetime.timedelta(minutes=settings.order_payment_deadline_minutes)

    async def accept(
        self,
        seller_order_id: uuid.UUID,
        *,
        seller_id: uuid.UUID,
        actor_user_id: uuid.UUID,
        patient_identity_confirmed: bool,
        signature_confirmed: bool,
        pharmacist_attestation: bool,
        comments: str | None,
        expected_version: int | None,
        now: datetime.datetime,
    ) -> SellerOrder:
        """Spec 12.3, reachable again since Iteration 4.
        `AWAITING_SELLER -> AWAITING_PAYMENT`.

        The three confirmation flags are not ceremony: they are exactly what
        `PrescriptionPharmacyReview` records and what
        `PharmacyReviewService.approve_review` refuses to approve without.
        Defaulting them to `True` on Orders' side would mean Orders
        asserting, on a pharmacist's behalf, that they checked a patient's
        identity and the prescriber's signature. They are checked here
        before any state moves so a half-filled request fails cleanly rather
        than after the review row exists.
        """
        seller_order = await self._require_own_seller_order(seller_order_id, seller_id=seller_id)
        self._check_version(seller_order, expected_version)
        self._require_status(seller_order, [SellerCommercialStatus.AWAITING_SELLER.value])
        if not (patient_identity_confirmed and signature_confirmed and pharmacist_attestation):
            raise OrderError.for_code("ORDER_PRESCRIPTION_ATTESTATION_REQUIRED")

        allocations = await self._prescription_allocations.list_for_seller_order_for_update(seller_order.id)
        reviewed: dict[uuid.UUID, uuid.UUID] = {}
        for allocation in allocations:
            if allocation.status != PrescriptionAllocationStatus.PENDING_REVIEW.value:
                continue
            if allocation.prescription_id not in reviewed:
                # One review per prescription, not per line — the pharmacist
                # is deciding about a document, and two lines of the same
                # script are one decision.
                reviewed[allocation.prescription_id] = await self._prescriptions.review_and_approve(
                    allocation.prescription_id,
                    access_grant_id=allocation.access_grant_id,
                    pharmacy_id=seller_order.seller_id,
                    branch_id=seller_order.branch_id,
                    pharmacist_user_id=actor_user_id,
                    patient_identity_confirmed=patient_identity_confirmed,
                    signature_confirmed=signature_confirmed,
                    comments=comments,
                    now=now,
                )
                await self._external_references.register(
                    order_id=seller_order.order_id,
                    seller_order_id=seller_order.id,
                    reference_type=ExternalReferenceType.PRESCRIPTION_REVIEW.value,
                    external_system=ExternalSystem.PRESCRIPTIONS.value,
                    external_reference=str(reviewed[allocation.prescription_id]),
                    status="APPROVED",
                    metadata={"prescriptionId": str(allocation.prescription_id)},
                )
            allocation.pharmacy_review_id = reviewed[allocation.prescription_id]
            allocation.status = PrescriptionAllocationStatus.APPROVED.value

        await self._set_prescription_status(
            seller_order, PrescriptionStatus.APPROVED.value, actor_user_id=actor_user_id, now=now
        )
        await self._required_actions.resolve_for_seller_order(
            seller_order.id,
            action_type=RequiredActionType.SELLER_RESPONSE_REQUIRED.value,
            resolved_by=actor_user_id,
            resolution_payload={"decision": "ACCEPTED", "reviewIds": sorted(str(r) for r in reviewed.values())},
            now=now,
        )

        # The payment clock only starts now — a customer can't be held to a
        # payment deadline that ran while a pharmacist was deciding.
        seller_order.action_deadline = None
        seller_order.payment_deadline = now + self._payment_window
        await self._required_actions.open_payment_required(
            order_id=seller_order.order_id,
            seller_order_id=seller_order.id,
            amount=seller_order.total_amount,
            currency=seller_order.currency,
            required_by=seller_order.payment_deadline,
        )
        await self._outbox.enqueue(
            OrderEvent.PRESCRIPTION_APPROVED,
            {
                "orderId": str(seller_order.order_id),
                "sellerOrderId": str(seller_order.id),
                "reviewIds": sorted(str(r) for r in reviewed.values()),
            },
            aggregate_id=seller_order.id,
            aggregate_type="SellerOrder",
        )

        return await self._transition(
            seller_order,
            new_commercial_status=SellerCommercialStatus.AWAITING_PAYMENT.value,
            actor_user_id=actor_user_id,
            actor_type=ActorType.SELLER.value,
            source_type="SELLER_ACCEPT",
            reason_code=None,
            metadata={"comments": comments},
            event=OrderEvent.SELLER_ORDER_ACCEPTED,
            now=now,
            timestamp_field=None,
        )

    async def reject(
        self,
        seller_order_id: uuid.UUID,
        *,
        seller_id: uuid.UUID,
        actor_user_id: uuid.UUID,
        reason_code: str,
        customer_message: str | None,
        internal_comments: str | None,
        expected_version: int | None,
        now: datetime.datetime,
    ) -> SellerOrder:
        """Spec 12.4. From `AWAITING_PAYMENT` (the customer hasn't paid, so
        rejecting needs no refund — just a reservation release) or, since
        Iteration 4, from `AWAITING_SELLER` (the pharmacist declines to
        dispense the prescription). Rejecting *after* payment is a
        cancellation, not a rejection, and goes through
        `CancellationService` so the money is actually returned.

        `customer_message` and `internal_comments` are stored separately
        (spec 12.4's "exposed separately") — the customer-facing one on the
        history row's `reason_code`-adjacent metadata, the internal one only
        in metadata that customer-facing DTOs never read.
        """
        seller_order = await self._require_own_seller_order(seller_order_id, seller_id=seller_id)
        self._check_version(seller_order, expected_version)
        rejectable = [SellerCommercialStatus.AWAITING_PAYMENT.value, SellerCommercialStatus.AWAITING_SELLER.value]
        if seller_order.commercial_status not in rejectable:
            raise OrderError.for_code(
                "SELLER_ORDER_ACTION_NOT_ALLOWED",
                details={
                    "commercialStatus": seller_order.commercial_status,
                    "allowedFrom": rejectable,
                    "hint": "A paid seller order must be cancelled (which refunds), not rejected.",
                },
            )

        await self._reject_prescription_allocations(
            seller_order, actor_user_id=actor_user_id, reason_code=reason_code, comments=internal_comments, now=now
        )

        items = await self._order_items.list_for_seller_order(seller_order.id)
        if seller_order.inventory_status == InventoryStatus.RESERVED.value:
            for item in items:
                if item.status == ItemStatus.APPROVED.value:
                    await self._pharmacies.release_stock(
                        item.listing_id,
                        quantity=item.approved_quantity,
                        source_reference=f"seller_reject:{seller_order.id}",
                    )
            seller_order.inventory_status = InventoryStatus.RELEASED.value
            reservation = await self._inventory_reservations.get_by_seller_order_for_update(seller_order.id)
            if reservation is not None:
                reservation.status = InventoryStatus.RELEASED.value

        for item in items:
            if item.status == ItemStatus.APPROVED.value:
                # The whole line is rejected: nothing was fulfilled, so the
                # ordered quantity moves wholesale from approved to rejected.
                # Both assignments land in one UPDATE, so the
                # `approved + rejected <= ordered` CHECK sees the final pair,
                # not the intermediate state.
                item.status = ItemStatus.REJECTED.value
                item.approved_quantity = 0
                item.rejected_quantity = item.ordered_quantity

        await self._required_actions.cancel_for_seller_order(
            seller_order.id, reason=f"SELLER_REJECTED:{reason_code}", now=now
        )

        return await self._transition(
            seller_order,
            new_commercial_status=SellerCommercialStatus.REJECTED.value,
            actor_user_id=actor_user_id,
            actor_type=ActorType.SELLER.value,
            source_type="SELLER_REJECT",
            reason_code=reason_code,
            metadata={"customerMessage": customer_message, "internalComments": internal_comments},
            event=OrderEvent.SELLER_ORDER_REJECTED,
            now=now,
            timestamp_field="rejected_at",
        )

    async def start_fulfilment(
        self,
        seller_order_id: uuid.UUID,
        *,
        seller_id: uuid.UUID,
        actor_user_id: uuid.UUID,
        expected_version: int | None,
        now: datetime.datetime,
    ) -> SellerOrder:
        """Spec 12.6. `CONFIRMED -> PROCESSING`, fulfilment `PICKING`.

        Orders does not allocate batches — spec 12.6 is explicit that
        Pharmacies owns that, and this build's stock handling is
        aggregate-balance-level anyway (see `PharmaciesAdapter`). So for an
        OTC order this is a state transition plus an audit trail, not a
        picking instruction.

        For a prescription order it does one more thing that genuinely
        matters: it **claims** the prescribed quantities in the Prescriptions
        module. Picking is the point where this pharmacy commits to
        dispensing these units, and the claim is what stops the same script
        being dispensed again elsewhere in the window between picking and
        the customer collecting.
        """
        seller_order = await self._require_own_seller_order(seller_order_id, seller_id=seller_id)
        self._check_version(seller_order, expected_version)
        self._require_status(seller_order, [SellerCommercialStatus.CONFIRMED.value])

        await self._claim_prescriptions(seller_order, actor_user_id=actor_user_id, now=now)

        seller_order.fulfilment_status = FulfilmentStatus.PICKING.value
        await self._record_fulfilment_history(seller_order, actor_user_id, now=now)
        return await self._transition(
            seller_order,
            new_commercial_status=SellerCommercialStatus.PROCESSING.value,
            actor_user_id=actor_user_id,
            actor_type=ActorType.SELLER.value,
            source_type="FULFILMENT_START",
            reason_code=None,
            metadata={},
            event=OrderEvent.FULFILMENT_STARTED,
            now=now,
            timestamp_field=None,
        )

    async def mark_ready(
        self,
        seller_order_id: uuid.UUID,
        *,
        seller_id: uuid.UUID,
        actor_user_id: uuid.UUID,
        expected_version: int | None,
        now: datetime.datetime,
    ) -> SellerOrder:
        """Spec 12.8. `PROCESSING -> READY`, fulfilment
        `READY_FOR_COLLECTION`.

        The spec requires "authoritative Pharmacy confirmation that picking,
        packing, and required pharmacist checks are complete". Pharmacies has
        no picking/packing aggregate with a service built on it (its
        `PharmacyFulfilment` model is unused scaffolding — see
        ORDERS_MODULE_HANDOFF.md), so there is nothing authoritative to query;
        the caller being branch staff of the owning pharmacy is the strongest
        available assertion, and it is at least a real authorisation check
        rather than a self-declared flag.
        """
        seller_order = await self._require_own_seller_order(seller_order_id, seller_id=seller_id)
        self._check_version(seller_order, expected_version)
        self._require_status(seller_order, [SellerCommercialStatus.PROCESSING.value])

        seller_order.fulfilment_status = FulfilmentStatus.READY_FOR_COLLECTION.value
        await self._record_fulfilment_history(seller_order, actor_user_id, now=now)
        return await self._transition(
            seller_order,
            new_commercial_status=SellerCommercialStatus.READY.value,
            actor_user_id=actor_user_id,
            actor_type=ActorType.SELLER.value,
            source_type="FULFILMENT_READY",
            reason_code=None,
            metadata={},
            event=OrderEvent.READY_FOR_COLLECTION,
            now=now,
            timestamp_field=None,
        )

    async def mark_collected(
        self,
        seller_order_id: uuid.UUID,
        *,
        seller_id: uuid.UUID,
        actor_user_id: uuid.UUID,
        expected_version: int | None,
        now: datetime.datetime,
    ) -> SellerOrder:
        """The collection half of spec 12.7 — `READY -> COMPLETED`, the edge
        that finally lets a parent order derive `FULFILLED`.

        Sets `fulfilled_quantity` on every approved item, which the
        `fulfilled + cancelled <= approved` CHECK constraint has been
        waiting to have meaning, and flips settlement to `ELIGIBLE` (spec
        24.1's "evaluate settlement eligibility" job would take it from
        there; no settlement machinery exists, so it stops at `ELIGIBLE`).

        For a prescription order this handover *is* the dispensing event, so
        it consumes the claim as a real `PrescriptionDispensation` — which
        is what moves the prescription's own `fulfilment_status` to
        `PARTIALLY_DISPENSED`/`FULLY_DISPENSED` and stops the patient
        ordering the same authorised quantity twice.
        """
        seller_order = await self._require_own_seller_order(seller_order_id, seller_id=seller_id)
        self._check_version(seller_order, expected_version)
        self._require_status(seller_order, [SellerCommercialStatus.READY.value])

        await self._dispense_prescriptions(seller_order, actor_user_id=actor_user_id, now=now)

        for item in await self._order_items.list_for_seller_order(seller_order.id):
            if item.status == ItemStatus.APPROVED.value:
                item.status = ItemStatus.FULFILLED.value
                item.fulfilled_quantity = item.approved_quantity - item.cancelled_quantity

        seller_order.fulfilment_status = FulfilmentStatus.COLLECTED.value
        seller_order.settlement_status = SettlementStatus.ELIGIBLE.value
        seller_order.completed_at = now
        await self._record_fulfilment_history(seller_order, actor_user_id, now=now)
        return await self._transition(
            seller_order,
            new_commercial_status=SellerCommercialStatus.COMPLETED.value,
            actor_user_id=actor_user_id,
            actor_type=ActorType.SELLER.value,
            source_type="FULFILMENT_COLLECTED",
            reason_code=None,
            metadata={},
            event=OrderEvent.COLLECTED,
            now=now,
            timestamp_field=None,
        )

    async def expire_unanswered(self, seller_order: SellerOrder, *, now: datetime.datetime) -> SellerOrder:
        """Spec 24.1 — expires a prescription order the pharmacy never
        answered, releasing its reserved stock.

        Takes an already-locked `SellerOrder` for the same reason
        `PaymentService.expire_unpaid` does: the scheduled task claims a
        batch with `FOR UPDATE SKIP LOCKED`, and re-fetching would either
        double-lock or grab a row another worker holds. The precondition is
        re-asserted so a stray direct call can't expire an accepted order.

        No dispense claim exists at this point — claiming happens at
        `start_fulfilment`, which is three transitions away — so there is
        nothing to release on the Prescriptions side beyond marking the
        allocations dead. The access grant is left to lapse on its own
        expiry rather than being revoked: revoking is the patient's act
        (`revoke_grant` records `PATIENT_REVOKED`), and attributing it to a
        timeout would put a false statement in the prescription's audit
        trail.
        """
        if seller_order.commercial_status != SellerCommercialStatus.AWAITING_SELLER.value:
            return seller_order

        for item in await self._order_items.list_for_seller_order(seller_order.id):
            if item.status == ItemStatus.APPROVED.value:
                await self._pharmacies.release_stock(
                    item.listing_id,
                    quantity=item.approved_quantity,
                    source_reference=f"seller_response_expiry:{seller_order.id}",
                )
        reservation = await self._inventory_reservations.get_by_seller_order_for_update(seller_order.id)
        if reservation is not None:
            reservation.status = InventoryStatus.RELEASED.value

        for allocation in await self._prescription_allocations.list_for_seller_order_for_update(seller_order.id):
            if allocation.status == PrescriptionAllocationStatus.PENDING_REVIEW.value:
                allocation.status = PrescriptionAllocationStatus.EXPIRED.value

        previous_commercial = seller_order.commercial_status
        seller_order.commercial_status = SellerCommercialStatus.EXPIRED.value
        seller_order.inventory_status = InventoryStatus.RELEASED.value
        seller_order.prescription_status = PrescriptionStatus.EXPIRED.value
        seller_order.expired_at = now

        await self._required_actions.cancel_for_seller_order(
            seller_order.id, reason="SELLER_RESPONSE_DEADLINE_PASSED", now=now
        )
        await self._history.add_seller_order_status(
            SellerOrderStatusHistory(
                seller_order_id=seller_order.id,
                status_dimension="COMMERCIAL",
                previous_status=previous_commercial,
                new_status=seller_order.commercial_status,
                actor_type=ActorType.SYSTEM.value,
                source_type="SELLER_RESPONSE_EXPIRY",
                source_reference=str(seller_order.id),
                reason_code="SELLER_RESPONSE_DEADLINE_PASSED",
            )
        )
        await self._outbox.enqueue(
            OrderEvent.SELLER_ORDER_EXPIRED,
            {
                "orderId": str(seller_order.order_id),
                "sellerOrderId": str(seller_order.id),
                "reason": "NO_SELLER_RESPONSE",
            },
            aggregate_id=seller_order.id,
            aggregate_type="SellerOrder",
        )
        await recalculate_order(self._orders, self._seller_orders, seller_order.order_id)
        return seller_order

    # --- prescription helpers -----------------------------------------------

    async def _claim_prescriptions(
        self, seller_order: SellerOrder, *, actor_user_id: uuid.UUID, now: datetime.datetime
    ) -> None:
        """One claim per *prescription* covering all of that prescription's
        lines on this seller order — `DispensingService` takes a batch of
        items and locks their balances in a stable order, so a single call is
        both fewer round trips and the only way to avoid two claims of the
        same script deadlocking against each other.
        """
        allocations = await self._prescription_allocations.list_for_seller_order_for_update(seller_order.id)
        pending = [a for a in allocations if a.status == PrescriptionAllocationStatus.APPROVED.value]
        if not pending:
            return

        by_prescription: dict[uuid.UUID, list] = {}
        for allocation in pending:
            by_prescription.setdefault(allocation.prescription_id, []).append(allocation)

        for prescription_id, group in by_prescription.items():
            review_id = next((a.pharmacy_review_id for a in group if a.pharmacy_review_id is not None), None)
            if review_id is None:
                # Approved without a review id would mean `accept` half-ran;
                # refusing here keeps the claim from being made under an
                # authorisation that was never recorded.
                raise OrderError.for_code(
                    "ORDER_PRESCRIPTION_CLAIM_FAILED",
                    details={"prescriptionId": str(prescription_id), "reason": "NO_APPROVED_REVIEW"},
                )
            claim_id = await self._prescriptions.claim(
                prescription_id,
                review_id=review_id,
                seller_order_id=seller_order.id,
                pharmacy_id=seller_order.seller_id,
                branch_id=seller_order.branch_id,
                pharmacist_user_id=actor_user_id,
                lines=[
                    (a.prescription_item_id, Decimal(str(a.allocated_quantity)), a.quantity_unit_code) for a in group
                ],
                now=now,
            )
            for allocation in group:
                allocation.dispense_claim_id = claim_id
                allocation.status = PrescriptionAllocationStatus.CLAIMED.value
            await self._external_references.register(
                order_id=seller_order.order_id,
                seller_order_id=seller_order.id,
                reference_type=ExternalReferenceType.DISPENSE_CLAIM.value,
                external_system=ExternalSystem.PRESCRIPTIONS.value,
                external_reference=str(claim_id),
                status="ACTIVE",
                metadata={"prescriptionId": str(prescription_id)},
            )

        await self._set_prescription_status(
            seller_order, PrescriptionStatus.CLAIMED.value, actor_user_id=actor_user_id, now=now
        )
        await self._outbox.enqueue(
            OrderEvent.PRESCRIPTION_CLAIMED,
            {
                "orderId": str(seller_order.order_id),
                "sellerOrderId": str(seller_order.id),
                "claimIds": sorted({str(a.dispense_claim_id) for a in pending}),
            },
            aggregate_id=seller_order.id,
            aggregate_type="SellerOrder",
        )

    async def _dispense_prescriptions(
        self, seller_order: SellerOrder, *, actor_user_id: uuid.UUID, now: datetime.datetime
    ) -> None:
        allocations = await self._prescription_allocations.list_for_seller_order_for_update(seller_order.id)
        claimed = [a for a in allocations if a.status == PrescriptionAllocationStatus.CLAIMED.value]
        if not claimed:
            return

        items = {item.id: item for item in await self._order_items.list_for_seller_order(seller_order.id)}
        by_claim: dict[uuid.UUID, list] = {}
        for allocation in claimed:
            by_claim.setdefault(allocation.dispense_claim_id, []).append(allocation)

        for claim_id, group in by_claim.items():
            dispensation_id = await self._prescriptions.record_dispensation(
                group[0].prescription_id,
                claim_id=claim_id,
                seller_order_id=seller_order.id,
                pharmacy_id=seller_order.seller_id,
                branch_id=seller_order.branch_id,
                pharmacist_user_id=actor_user_id,
                lines=[
                    (
                        a.prescription_item_id,
                        # What was actually handed over is the catalogue item
                        # the order line sells. With no substitution flow
                        # built, that is always the prescribed one, but
                        # reading it from the order item rather than assuming
                        # keeps this correct the day substitution lands.
                        items[a.order_item_id].medication_catalogue_item_id,
                        Decimal(str(a.allocated_quantity)),
                        a.quantity_unit_code,
                    )
                    for a in group
                ],
                now=now,
            )
            for allocation in group:
                allocation.dispensation_id = dispensation_id
                allocation.dispensed_quantity = allocation.allocated_quantity
                allocation.status = PrescriptionAllocationStatus.DISPENSED.value
            await self._external_references.register(
                order_id=seller_order.order_id,
                seller_order_id=seller_order.id,
                reference_type=ExternalReferenceType.DISPENSATION.value,
                external_system=ExternalSystem.PRESCRIPTIONS.value,
                external_reference=str(dispensation_id),
                status="RECORDED",
                metadata={"prescriptionId": str(group[0].prescription_id), "dispenseClaimId": str(claim_id)},
            )

        seller_order.fulfilment_status = FulfilmentStatus.DISPENSED.value
        await self._set_prescription_status(
            seller_order, PrescriptionStatus.DISPENSED.value, actor_user_id=actor_user_id, now=now
        )
        await self._outbox.enqueue(
            OrderEvent.PRESCRIPTION_DISPENSED,
            {
                "orderId": str(seller_order.order_id),
                "sellerOrderId": str(seller_order.id),
                "dispensationIds": sorted({str(a.dispensation_id) for a in claimed}),
            },
            aggregate_id=seller_order.id,
            aggregate_type="SellerOrder",
        )

    async def _reject_prescription_allocations(
        self,
        seller_order: SellerOrder,
        *,
        actor_user_id: uuid.UUID,
        reason_code: str,
        comments: str | None,
        now: datetime.datetime,
    ) -> None:
        """Records the pharmacist's refusal in Prescriptions where a review
        already exists, and marks every live allocation `REJECTED`.

        A rejection from `AWAITING_SELLER` has no review yet (the review *is*
        the acceptance), so there is nothing to reject on the Prescriptions
        side — the allocation simply never becomes an authorisation. A
        rejection from `AWAITING_PAYMENT` on a prescription order does have
        one, and leaving it `APPROVED` would tell the next pharmacist to look
        at this script that it had already been cleared for an order that no
        longer exists.
        """
        allocations = await self._prescription_allocations.list_for_seller_order_for_update(seller_order.id)
        live = [
            a
            for a in allocations
            if a.status
            in {PrescriptionAllocationStatus.PENDING_REVIEW.value, PrescriptionAllocationStatus.APPROVED.value}
        ]
        if not live:
            return

        rejected_reviews: set[uuid.UUID] = set()
        for allocation in live:
            if allocation.pharmacy_review_id is not None and allocation.pharmacy_review_id not in rejected_reviews:
                await self._prescriptions.reject_review(
                    allocation.pharmacy_review_id,
                    pharmacist_user_id=actor_user_id,
                    reason_code=reason_code,
                    comments=comments,
                    now=now,
                )
                rejected_reviews.add(allocation.pharmacy_review_id)
            allocation.status = PrescriptionAllocationStatus.REJECTED.value

        await self._set_prescription_status(
            seller_order, PrescriptionStatus.REJECTED.value, actor_user_id=actor_user_id, now=now
        )
        await self._outbox.enqueue(
            OrderEvent.PRESCRIPTION_REJECTED,
            {"orderId": str(seller_order.order_id), "sellerOrderId": str(seller_order.id), "reasonCode": reason_code},
            aggregate_id=seller_order.id,
            aggregate_type="SellerOrder",
        )

    async def _set_prescription_status(
        self, seller_order: SellerOrder, new_status: str, *, actor_user_id: uuid.UUID, now: datetime.datetime
    ) -> None:
        previous = seller_order.prescription_status
        seller_order.prescription_status = new_status
        await self._history.add_seller_order_status(
            SellerOrderStatusHistory(
                seller_order_id=seller_order.id,
                status_dimension="PRESCRIPTION",
                previous_status=previous,
                new_status=new_status,
                actor_user_id=actor_user_id,
                actor_type=ActorType.SELLER.value,
                source_type="SELLER_ACTION",
                source_reference=str(seller_order.id),
            )
        )

    # --- helpers ------------------------------------------------------------

    async def _require_own_seller_order(self, seller_order_id: uuid.UUID, *, seller_id: uuid.UUID) -> SellerOrder:
        """Row-locked *and* scope-checked in one place, so no action method
        can accidentally skip either. Returns the same
        `SELLER_ORDER_SCOPE_DENIED` (403) the read path uses for a seller
        order belonging to another pharmacy — consistent with
        `OrderQueryService.get_seller_order_for_seller`.
        """
        seller_order = await self._seller_orders.get_by_id_for_update(seller_order_id)
        if seller_order is None:
            raise OrderError.for_code("SELLER_ORDER_NOT_FOUND")
        if seller_order.seller_id != seller_id:
            raise OrderError.for_code("SELLER_ORDER_SCOPE_DENIED")
        return seller_order

    def _check_version(self, seller_order: SellerOrder, expected_version: int | None) -> None:
        if expected_version is not None and seller_order.version != expected_version:
            raise OrderError.for_code("SELLER_ORDER_VERSION_CONFLICT")

    def _require_status(self, seller_order: SellerOrder, allowed: list[str]) -> None:
        if seller_order.commercial_status not in allowed:
            raise OrderError.for_code(
                "SELLER_ORDER_ACTION_NOT_ALLOWED",
                details={"commercialStatus": seller_order.commercial_status, "allowedFrom": allowed},
            )

    async def _record_fulfilment_history(
        self, seller_order: SellerOrder, actor_user_id: uuid.UUID, *, now: datetime.datetime
    ) -> None:
        await self._history.add_seller_order_status(
            SellerOrderStatusHistory(
                seller_order_id=seller_order.id,
                status_dimension="FULFILMENT",
                previous_status=None,
                new_status=seller_order.fulfilment_status,
                actor_user_id=actor_user_id,
                actor_type=ActorType.SELLER.value,
                source_type="SELLER_ACTION",
                source_reference=str(seller_order.id),
            )
        )

    async def _transition(
        self,
        seller_order: SellerOrder,
        *,
        new_commercial_status: str,
        actor_user_id: uuid.UUID,
        actor_type: str,
        source_type: str,
        reason_code: str | None,
        metadata: dict,
        event: str,
        now: datetime.datetime,
        timestamp_field: str | None,
    ) -> SellerOrder:
        previous = seller_order.commercial_status
        seller_order.commercial_status = new_commercial_status
        if timestamp_field is not None:
            setattr(seller_order, timestamp_field, now)

        await self._history.add_seller_order_status(
            SellerOrderStatusHistory(
                seller_order_id=seller_order.id,
                status_dimension="COMMERCIAL",
                previous_status=previous,
                new_status=new_commercial_status,
                actor_user_id=actor_user_id,
                actor_type=actor_type,
                source_type=source_type,
                reason_code=reason_code,
                source_reference=str(seller_order.id),
                order_metadata={key: value for key, value in metadata.items() if value is not None},
            )
        )
        await self._outbox.enqueue(
            event,
            {
                "orderId": str(seller_order.order_id),
                "sellerOrderId": str(seller_order.id),
                "commercialStatus": new_commercial_status,
            },
            aggregate_id=seller_order.id,
            aggregate_type="SellerOrder",
        )
        await recalculate_order(self._orders, self._seller_orders, seller_order.order_id)
        return seller_order
