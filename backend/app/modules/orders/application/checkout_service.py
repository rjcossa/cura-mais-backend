"""Checkout creation, retrieval, and placement (Orders spec sections 8.1,
8.2, 10.1, 10.2, 10.8, 17.1, 17.2).

Scope for this build — see ORDERS_MODULE_HANDOFF.md for the full list of
deferred iterations:

- Both `checkoutMode`s are supported. `BEST_EFFORT` places whatever it can
  and records the rest as `REJECTED` seller orders; `ALL_OR_NOTHING` places
  the whole basket or none of it, failing with
  `ORDER_CHECKOUT_ALL_OR_NOTHING_UNAVAILABLE` and releasing every
  reservation it had taken. Stock reservation therefore runs for all branch
  groups *before* the first order row is written — see `_reserve_groups`.
- `fulfilmentMode` must be `COLLECTION`; `DELIVERY` is rejected (no
  Delivery integration exists yet).
- Every requested `listingId` must resolve to a currently sellable offer
  at *creation* time, or the whole request is rejected
  (`ORDER_OFFER_NOT_FOUND`) — unlike the full spec's per-item
  `UNAVAILABLE` checkout-item outcome, which would need a stable "unknown
  seller/branch" placeholder this build doesn't introduce.
- Prescription-required listings are accepted into the checkout flagged
  `ACTION_REQUIRED`, and stay excluded from placement **until the customer
  attaches a prescription** to that line (`attach_prescription`, Iteration
  4). Attaching validates the prescription against the Prescriptions module
  for real — ownership, dispensability, an active line authorising this
  exact catalogue item, remaining quantity, and unit agreement — and only
  then does the item become `VALID` and placeable. A prescription-required
  line with nothing attached still never places.
- No tax/promotion/delivery-fee calculation happens (all zero components
  besides `ITEM_BASE`) — no such module exists.
- Stock reservation (Iteration 3) now happens during submission, per
  branch group, against Pharmacies' real inventory balance (see
  `infrastructure/pharmacies_adapter.py`). Payment/confirmation is a
  separate step — see `application/payment_service.py` — so a placed
  seller order that reserved stock successfully lands in
  `AWAITING_PAYMENT` (inventory `RESERVED`) and stops there until payment
  is initiated and completed.
- At *submission* time (unlike creation time), a branch/pharmacy/listing
  that's no longer sellable, **or that fails stock reservation**, does
  **not** abort the whole request — that seller order is created with
  `commercial_status=REJECTED` instead, so the outcome stays visible on
  the parent order rather than silently disappearing (design principle
  11; matches the spec's own worked example in 8.2 — "Seller C REJECTED"
  alongside a sibling that succeeds). If *any* item in a branch group
  fails offer re-validation or reservation, the *whole* group is
  rejected rather than splitting into a partial acceptance — true
  partial-group splitting needs the change-request/required-action
  machinery Iteration 4+ builds. Any reservations already made for
  *other* items in the same failing group are released immediately
  (compensation), not left dangling.
- A successfully-placed group now also gets a `payment_deadline`, an open
  `PAYMENT_REQUIRED` required action (spec 6.7, 19.10) addressed to the
  customer, and an `INVENTORY_RESERVATION` external reference (spec 19.11).
  The deadline is what makes the reserved stock releasable by the
  "expire unpaid seller orders" scheduled job rather than held forever —
  before it existed, an abandoned checkout leaked reserved stock
  permanently.
- **A group containing any prescribed line places into `AWAITING_SELLER`,
  not `AWAITING_PAYMENT`** (Iteration 4). Stock is still reserved — the
  pharmacy is being asked whether it will dispense, and asking without
  holding the stock would make an acceptance meaningless — but nothing is
  payable until a pharmacist accepts. Such a group gets an
  `action_deadline` and a `SELLER_RESPONSE_REQUIRED` action addressed to
  the pharmacist instead of a `payment_deadline` and a payment action, plus
  one `order_prescription_allocations` row per prescribed line and a
  `DISPENSING` access grant into Prescriptions so the pharmacist can
  actually read the prescription they are being asked to review.
"""

from __future__ import annotations

import datetime
import uuid
from dataclasses import dataclass
from decimal import Decimal

from app.modules.orders.application.parent_status import derive_parent_status
from app.modules.orders.application.required_action_service import RequiredActionService
from app.modules.orders.domain.enums import (
    ActorType,
    CheckoutItemStatus,
    CheckoutMode,
    CheckoutStatus,
    ExternalReferenceType,
    ExternalSystem,
    FulfilmentMode,
    InventoryStatus,
    ItemStatus,
    PartyType,
    PrescriptionAllocationStatus,
    PrescriptionStatus,
    PricingComponentType,
    PricingEffect,
    SellerCommercialStatus,
    SellerType,
)
from app.modules.orders.domain.events import OrderEvent
from app.modules.orders.domain.exceptions import OrderError
from app.modules.orders.domain.models import (
    Order,
    OrderCheckoutItem,
    OrderCheckoutSession,
    OrderInventoryReservation,
    OrderItem,
    OrderParty,
    OrderPrescriptionAllocation,
    OrderPricingComponent,
    OrderStatusHistory,
    SellerOrder,
    SellerOrderStatusHistory,
)
from app.modules.orders.infrastructure.pharmacies_adapter import PharmaciesAdapter
from app.modules.orders.infrastructure.prescriptions_adapter import PrescriptionsAdapter

_MUTABLE_CHECKOUT_STATUSES = frozenset({CheckoutStatus.ACTION_REQUIRED.value, CheckoutStatus.READY.value})


@dataclass(slots=True)
class _GroupReservation:
    """One branch group's placement outcome, decided before any order row
    exists so ALL_OR_NOTHING can abort with nothing to unwind but stock."""

    offers_valid: bool
    inventory_ok: bool
    reserved: list[tuple[uuid.UUID, Decimal]]

    @property
    def group_valid(self) -> bool:
        return self.offers_valid and self.inventory_ok


class CheckoutService:
    def __init__(
        self,
        checkouts,
        checkout_items,
        orders,
        seller_orders,
        order_items,
        parties,
        pricing_components,
        history,
        outbox,
        pharmacies: PharmaciesAdapter,
        inventory_reservations,
        external_references,
        required_actions: RequiredActionService,
        prescriptions: PrescriptionsAdapter,
        prescription_allocations,
        settings,
    ) -> None:
        self._checkouts = checkouts
        self._checkout_items = checkout_items
        self._orders = orders
        self._seller_orders = seller_orders
        self._order_items = order_items
        self._parties = parties
        self._pricing_components = pricing_components
        self._history = history
        self._outbox = outbox
        self._pharmacies = pharmacies
        self._inventory_reservations = inventory_reservations
        self._external_references = external_references
        self._required_actions = required_actions
        self._prescriptions = prescriptions
        self._prescription_allocations = prescription_allocations
        self._checkout_ttl = datetime.timedelta(minutes=settings.order_checkout_ttl_minutes)
        self._payment_window = datetime.timedelta(minutes=settings.order_payment_deadline_minutes)
        self._seller_response_window = datetime.timedelta(minutes=settings.order_seller_response_deadline_minutes)

    async def create_checkout(
        self,
        *,
        customer_user_id: uuid.UUID,
        patient_id: uuid.UUID | None,
        country_code: str,
        currency: str,
        checkout_mode: str,
        items: list,
        now: datetime.datetime,
    ) -> OrderCheckoutSession:
        if checkout_mode not in {CheckoutMode.BEST_EFFORT.value, CheckoutMode.ALL_OR_NOTHING.value}:
            raise OrderError.for_code("ORDER_CHECKOUT_MODE_NOT_SUPPORTED", details={"checkoutMode": checkout_mode})

        checkout = OrderCheckoutSession(
            checkout_number=await self._checkouts.next_number(now=now),
            customer_user_id=customer_user_id,
            patient_id=patient_id or customer_user_id,
            source_type="DIRECT",
            country_code=country_code.upper(),
            currency=currency.upper(),
            checkout_mode=checkout_mode,
            status=CheckoutStatus.VALIDATING.value,
            expires_at=now + self._checkout_ttl,
        )
        await self._checkouts.add(checkout)

        lines: list[OrderCheckoutItem] = []
        subtotal = Decimal("0")
        action_required = False

        for requested in items:
            if requested.fulfilment_mode != FulfilmentMode.COLLECTION.value:
                raise OrderError.for_code(
                    "ORDER_FULFILMENT_MODE_NOT_SUPPORTED", details={"fulfilmentMode": requested.fulfilment_mode}
                )

            offer = await self._pharmacies.get_active_offer(requested.listing_id, currency=checkout.currency)
            if offer is None:
                raise OrderError.for_code("ORDER_OFFER_NOT_FOUND", details={"listingId": str(requested.listing_id)})

            status = CheckoutItemStatus.VALID.value
            if offer.prescription_required:
                status = CheckoutItemStatus.ACTION_REQUIRED.value
                action_required = True
            elif offer.maximum_quantity_per_order is not None and requested.quantity > offer.maximum_quantity_per_order:
                status = CheckoutItemStatus.INVALID.value
                action_required = True

            lines.append(
                OrderCheckoutItem(
                    checkout_id=checkout.id,
                    seller_id=offer.seller_id,
                    branch_id=offer.branch_id,
                    listing_id=offer.listing_id,
                    listing_version=offer.catalogue_version,
                    medication_catalogue_item_id=offer.medication_catalogue_item_id,
                    catalogue_version=offer.catalogue_version,
                    requested_quantity=requested.quantity,
                    sale_unit_code=offer.sale_unit_code,
                    prescription_classification=offer.prescription_classification,
                    prescription_required=offer.prescription_required,
                    fulfilment_mode=requested.fulfilment_mode,
                    unit_price=offer.unit_price,
                    currency=checkout.currency,
                    item_snapshot=offer.catalogue_snapshot,
                    offer_snapshot={
                        "sellerSku": offer.seller_sku,
                        "sellerName": offer.seller_name,
                        "branchName": offer.branch_name,
                        "branchCountryCode": offer.branch_country_code,
                        "branchTimezone": offer.branch_timezone,
                        "unitsPerSaleUnit": str(offer.units_per_sale_unit),
                    },
                    status=status,
                )
            )
            if status == CheckoutItemStatus.VALID.value:
                subtotal += offer.unit_price * requested.quantity

        await self._checkout_items.add_many(lines)

        checkout.calculated_subtotal = subtotal
        checkout.calculated_total = subtotal
        checkout.status = CheckoutStatus.ACTION_REQUIRED.value if action_required else CheckoutStatus.READY.value

        await self._outbox.enqueue(
            OrderEvent.CHECKOUT_CREATED,
            {"checkoutId": str(checkout.id), "customerUserId": str(customer_user_id)},
            aggregate_id=checkout.id,
            aggregate_type="OrderCheckoutSession",
        )
        return checkout

    async def get_checkout(self, checkout_id: uuid.UUID) -> tuple[OrderCheckoutSession, list[OrderCheckoutItem]]:
        checkout = await self._checkouts.get_by_id(checkout_id)
        if checkout is None:
            raise OrderError.for_code("ORDER_CHECKOUT_NOT_FOUND")
        items = await self._checkout_items.list_for_checkout(checkout_id)
        return checkout, items

    async def attach_prescription(
        self,
        checkout: OrderCheckoutSession,
        checkout_item_id: uuid.UUID,
        *,
        prescription_id: uuid.UUID,
        actor_user_id: uuid.UUID,
        now: datetime.datetime,
    ) -> OrderCheckoutItem:
        """Spec 10.5 / 16.1 — pins a prescribed checkout line to the exact
        prescription line that authorises it, moving the item from
        `ACTION_REQUIRED` to `VALID`.

        Every check here is against the *Prescriptions* module, not against
        anything the client sent: the caller supplies only a prescription id,
        and which of its lines applies is resolved server-side by matching
        the listing's `medication_catalogue_item_id`. A client naming its own
        `prescriptionItemId` could point a cheap listing at an expensive
        line's authorisation.

        The quantity check is deliberately made twice — here against the
        *current* remaining balance, and again for real at claim time inside
        `DispensingService` under a row lock. This one exists so the customer
        finds out at checkout rather than after paying; the one at claim time
        is the one that is actually safe under concurrency.
        """
        if checkout.customer_user_id != actor_user_id:
            raise OrderError.for_code("ORDER_CHECKOUT_NOT_FOUND")
        if checkout.status not in _MUTABLE_CHECKOUT_STATUSES:
            raise OrderError.for_code("ORDER_CHECKOUT_STATE_INVALID")
        if checkout.expires_at <= now:
            raise OrderError.for_code("ORDER_CHECKOUT_EXPIRED")

        items = await self._checkout_items.list_for_checkout(checkout.id)
        item = next((candidate for candidate in items if candidate.id == checkout_item_id), None)
        if item is None:
            raise OrderError.for_code("ORDER_ITEM_NOT_FOUND")
        if not item.prescription_required:
            raise OrderError.for_code("ORDER_PRESCRIPTION_NOT_REQUIRED")
        if item.prescription_id is not None:
            raise OrderError.for_code("ORDER_PRESCRIPTION_ALREADY_ATTACHED")

        prescription = await self._prescriptions.get_dispensable_prescription(
            prescription_id, patient_id=checkout.patient_id, now=now
        )
        line = prescription.line_for_medication(item.medication_catalogue_item_id)
        if line is None:
            raise OrderError.for_code(
                "ORDER_PRESCRIPTION_ITEM_NOT_FOUND",
                details={"medicationCatalogueItemId": str(item.medication_catalogue_item_id)},
            )
        if line.quantity_unit_code != item.sale_unit_code:
            # Orders has no unit-conversion table for medication quantities
            # (Pharmacies' `units_per_sale_unit` converts sale units to
            # inventory units, not to the clinical unit a prescriber wrote
            # in). Claiming across a unit boundary without one would be
            # guessing at a dose.
            raise OrderError.for_code(
                "ORDER_PRESCRIPTION_UNIT_MISMATCH",
                details={"prescribedUnit": line.quantity_unit_code, "saleUnit": item.sale_unit_code},
            )
        if line.available_quantity < Decimal(item.requested_quantity):
            raise OrderError.for_code(
                "ORDER_PRESCRIPTION_QUANTITY_EXCEEDED",
                details={
                    "requestedQuantity": str(item.requested_quantity),
                    "availableQuantity": str(line.available_quantity),
                },
            )

        item.prescription_id = prescription.prescription_id
        item.prescription_item_id = line.prescription_item_id
        item.validation_snapshot = {
            **(item.validation_snapshot or {}),
            "prescription": {
                "prescriptionNumber": prescription.prescription_number,
                "prescriptionItemId": str(line.prescription_item_id),
                "authorisedQuantity": str(line.authorised_quantity),
                "availableQuantityAtAttachment": str(line.available_quantity),
                "quantityUnitCode": line.quantity_unit_code,
                "attachedAt": now.isoformat(),
            },
        }
        item.status = CheckoutItemStatus.VALID.value

        remaining = await self._checkout_items.list_for_checkout(checkout.id)
        if all(candidate.status == CheckoutItemStatus.VALID.value for candidate in remaining):
            checkout.status = CheckoutStatus.READY.value
        checkout.calculated_subtotal = sum(
            (
                (candidate.unit_price or Decimal("0")) * Decimal(candidate.requested_quantity)
                for candidate in remaining
                if candidate.status == CheckoutItemStatus.VALID.value
            ),
            Decimal("0"),
        )
        checkout.calculated_total = checkout.calculated_subtotal

        await self._outbox.enqueue(
            OrderEvent.CHECKOUT_VALIDATED,
            {
                "checkoutId": str(checkout.id),
                "checkoutItemId": str(item.id),
                "prescriptionId": str(prescription.prescription_id),
            },
            aggregate_id=checkout.id,
            aggregate_type="OrderCheckoutSession",
        )
        return item

    async def submit_checkout(
        self,
        checkout: OrderCheckoutSession,
        *,
        actor_user_id: uuid.UUID,
        expected_version: int,
        now: datetime.datetime,
    ) -> Order:
        if checkout.customer_user_id != actor_user_id:
            raise OrderError.for_code("ORDER_ACCESS_DENIED")
        if checkout.version != expected_version:
            raise OrderError.for_code("ORDER_CHECKOUT_VERSION_CONFLICT")
        if checkout.expires_at <= now:
            checkout.status = CheckoutStatus.EXPIRED.value
            raise OrderError.for_code("ORDER_CHECKOUT_EXPIRED")
        if checkout.status not in {CheckoutStatus.ACTION_REQUIRED.value, CheckoutStatus.READY.value}:
            raise OrderError.for_code("ORDER_CHECKOUT_STATE_INVALID")

        items = await self._checkout_items.list_for_checkout(checkout.id)
        sellable = [i for i in items if i.status == CheckoutItemStatus.VALID.value]
        if not sellable:
            raise OrderError.for_code("ORDER_CHECKOUT_EMPTY")

        all_or_nothing = checkout.checkout_mode == CheckoutMode.ALL_OR_NOTHING.value
        if all_or_nothing and len(sellable) != len(items):
            # Placement otherwise silently drops every non-VALID line. Under
            # BEST_EFFORT that is the mode's whole point; under ALL_OR_NOTHING
            # it would deliver a partial basket to a customer who asked for
            # exactly the opposite. Nothing is reserved yet at this point, so
            # there is nothing to compensate.
            raise OrderError.for_code(
                "ORDER_CHECKOUT_ALL_OR_NOTHING_UNAVAILABLE",
                details={
                    "reason": "CHECKOUT_ITEM_NOT_PLACEABLE",
                    "checkoutItemIds": [str(i.id) for i in items if i.status != CheckoutItemStatus.VALID.value],
                },
            )

        groups: dict[uuid.UUID, list[tuple[OrderCheckoutItem, object]]] = {}
        for checkout_item in sellable:
            offer = await self._pharmacies.get_active_offer(checkout_item.listing_id, currency=checkout.currency)
            groups.setdefault(checkout_item.branch_id, []).append((checkout_item, offer))

        # Reservation runs for every group *before* any order row is written,
        # so that ALL_OR_NOTHING can still abort with nothing but released
        # reservations behind it. `get_db` commits rather than rolls back on
        # an `AppError` (services routinely stage side effects alongside an
        # expected rejection), so an abort cannot rely on a rollback to undo
        # a reservation — it has to release explicitly.
        reservations = await self._reserve_groups(checkout, groups)

        if all_or_nothing and not all(outcome.group_valid for outcome in reservations.values()):
            for outcome in reservations.values():
                await self._release_reserved(checkout, outcome.reserved)
            raise OrderError.for_code(
                "ORDER_CHECKOUT_ALL_OR_NOTHING_UNAVAILABLE",
                details={
                    "reason": "SELLER_GROUP_NOT_PLACEABLE",
                    "branchIds": [
                        str(branch_id) for branch_id, outcome in reservations.items() if not outcome.group_valid
                    ],
                },
            )

        order = Order(
            order_number=await self._orders.next_number(now=now),
            checkout_id=checkout.id,
            customer_user_id=checkout.customer_user_id,
            patient_id=checkout.patient_id,
            country_code=checkout.country_code,
            currency=checkout.currency,
            status=CheckoutStatus.PROCESSING.value,
            subtotal_amount=Decimal("0"),
            total_amount=Decimal("0"),
            seller_order_count=len(groups),
            active_seller_order_count=0,
            placement_snapshot={"checkoutNumber": checkout.checkout_number},
            policy_acceptance_snapshot={"termsAccepted": True, "cancellationPolicyAccepted": True},
            placed_at=now,
        )
        await self._orders.add(order)
        await self._parties.add_many(
            [
                OrderParty(
                    order_id=order.id, party_type=PartyType.PURCHASER.value, party_reference=checkout.customer_user_id
                )
            ]
        )

        order_subtotal = Decimal("0")
        active_count = 0
        seller_statuses: list[str] = []

        for branch_id, group in groups.items():
            first_item, _ = group[0]
            snapshot = first_item.offer_snapshot or {}

            seller_order_number = await self._seller_orders.next_number(now=now)

            outcome = reservations[branch_id]
            offers_valid = outcome.offers_valid
            reserved_so_far = outcome.reserved
            group_valid = outcome.group_valid
            # A group is a prescription group if *any* line in it is
            # prescribed: the pharmacist has to review the order before any
            # of it is payable, and splitting the OTC lines into a second
            # payable seller order would break the one-group-per-branch
            # invariant `ux_order_seller_branch` enforces.
            prescribed_items = [item for item, _ in group if item.prescription_required]
            is_prescription_group = group_valid and bool(prescribed_items)
            if group_valid:
                commercial_status = (
                    SellerCommercialStatus.AWAITING_SELLER.value
                    if is_prescription_group
                    else SellerCommercialStatus.AWAITING_PAYMENT.value
                )
            else:
                commercial_status = SellerCommercialStatus.REJECTED.value
            inventory_status = (
                InventoryStatus.RESERVED.value
                if group_valid
                else (InventoryStatus.FAILED.value if offers_valid else InventoryStatus.NOT_REQUESTED.value)
            )

            seller_order = SellerOrder(
                order_id=order.id,
                seller_order_number=seller_order_number,
                seller_type=SellerType.PHARMACY_BRANCH.value,
                seller_id=first_item.seller_id,
                branch_id=branch_id,
                fulfilment_group_key=f"{branch_id}:COLLECTION",
                currency=checkout.currency,
                fulfilment_mode=FulfilmentMode.COLLECTION.value,
                commercial_status=commercial_status,
                inventory_status=inventory_status,
                subtotal_amount=Decimal("0"),
                total_amount=Decimal("0"),
                seller_snapshot={"sellerName": snapshot.get("sellerName", "")},
                branch_snapshot={
                    "branchName": snapshot.get("branchName", ""),
                    "countryCode": snapshot.get("branchCountryCode", checkout.country_code),
                    "timezone": snapshot.get("branchTimezone", "UTC"),
                },
                pricing_snapshot={},
                tax_snapshot={"taxAmount": "0"},
                return_policy_snapshot={"note": "Return policy engine not built yet."},
                fulfilment_policy_snapshot={"mode": "COLLECTION"},
                cancellation_policy_snapshot={
                    "feePolicy": "NONE_AVAILABLE",
                    "note": (
                        "No cancellation-policy engine exists, so every eligible cancellation is fee-free. "
                        "Who may cancel from which status lives in application/cancellation_service.py."
                    ),
                },
                prescription_status=(
                    PrescriptionStatus.PENDING_REVIEW.value
                    if is_prescription_group
                    else PrescriptionStatus.NOT_REQUIRED.value
                ),
                # Set only for a group that actually reserved stock: this is
                # what the "expire unpaid seller orders" scheduled job keys
                # off (spec 24.1), and a rejected group holds no stock to
                # release, so giving it a deadline would just create work.
                # A prescription group isn't payable yet, so it gets an
                # `action_deadline` (the pharmacist's clock) instead, and
                # earns its `payment_deadline` at `accept`.
                payment_deadline=(now + self._payment_window if group_valid and not is_prescription_group else None),
                action_deadline=(now + self._seller_response_window if is_prescription_group else None),
                rejected_at=(now if not group_valid else None),
            )
            await self._seller_orders.add(seller_order)

            if offers_valid:
                reservation = OrderInventoryReservation(
                    seller_order_id=seller_order.id,
                    status=inventory_status,
                    requested_quantities={
                        str(checkout_item.listing_id): str(checkout_item.requested_quantity)
                        for checkout_item, _ in group
                    },
                    reserved_quantities=(
                        {str(listing_id): str(qty) for listing_id, qty in reserved_so_far} if group_valid else None
                    ),
                )
                await self._inventory_reservations.add(reservation)
                if group_valid:
                    await self._external_references.register(
                        order_id=order.id,
                        seller_order_id=seller_order.id,
                        reference_type=ExternalReferenceType.INVENTORY_RESERVATION.value,
                        external_system=ExternalSystem.PHARMACIES.value,
                        external_reference=str(reservation.reservation_reference),
                        status=inventory_status,
                        metadata={"branchId": str(branch_id)},
                    )

            group_subtotal = Decimal("0")
            line_items: list[OrderItem] = []
            for checkout_item, offer in group:
                unit_price = offer.unit_price if offer is not None else (checkout_item.unit_price or Decimal("0"))
                line_total = unit_price * checkout_item.requested_quantity
                units_per_sale_unit = offer.units_per_sale_unit if offer is not None else Decimal("1")
                item_snapshot = checkout_item.offer_snapshot or {}
                line_items.append(
                    OrderItem(
                        order_id=order.id,
                        seller_order_id=seller_order.id,
                        listing_id=checkout_item.listing_id,
                        listing_version=checkout_item.listing_version,
                        medication_catalogue_item_id=checkout_item.medication_catalogue_item_id,
                        catalogue_version=checkout_item.catalogue_version,
                        seller_sku=(
                            offer.seller_sku if offer is not None else item_snapshot.get("sellerSku", "UNKNOWN")
                        ),
                        status=(ItemStatus.APPROVED.value if group_valid else ItemStatus.REJECTED.value),
                        prescription_classification=checkout_item.prescription_classification,
                        prescription_required=checkout_item.prescription_required,
                        ordered_quantity=checkout_item.requested_quantity,
                        approved_quantity=(checkout_item.requested_quantity if group_valid else Decimal("0")),
                        rejected_quantity=(Decimal("0") if group_valid else checkout_item.requested_quantity),
                        sale_unit_code=checkout_item.sale_unit_code,
                        inventory_units_per_sale_unit=units_per_sale_unit,
                        inventory_unit_code=checkout_item.sale_unit_code,
                        unit_price=unit_price,
                        subtotal_amount=line_total,
                        total_amount=line_total,
                        currency=checkout.currency,
                        product_snapshot=checkout_item.item_snapshot,
                        offer_snapshot=checkout_item.offer_snapshot,
                        restriction_snapshot={},
                        unit_conversion_snapshot={"saleUnitCode": checkout_item.sale_unit_code},
                        price_snapshot={"unitPrice": str(unit_price), "currency": checkout.currency},
                    )
                )
                if group_valid:
                    group_subtotal += line_total

            await self._order_items.add_many(line_items)

            if is_prescription_group:
                # Built after `add_many` because an allocation is keyed by
                # `order_item_id`, which doesn't exist until the line items
                # are flushed. `line_items` is built in `group` order, so
                # zipping the two is positional, not a lookup by listing.
                await self._allocate_prescriptions(
                    order=order,
                    seller_order=seller_order,
                    group=group,
                    line_items=line_items,
                    now=now,
                )

            if group_valid:
                pricing_rows = [
                    OrderPricingComponent(
                        order_id=order.id,
                        seller_order_id=seller_order.id,
                        order_item_id=line_item.id,
                        component_type=PricingComponentType.ITEM_BASE.value,
                        effect=PricingEffect.ADD.value,
                        amount=line_item.total_amount,
                        currency=checkout.currency,
                    )
                    for line_item in line_items
                ]
                await self._pricing_components.add_many(pricing_rows)

            seller_order.subtotal_amount = group_subtotal
            seller_order.total_amount = group_subtotal

            if is_prescription_group:
                await self._required_actions.open_seller_response_required(
                    order_id=order.id,
                    seller_order_id=seller_order.id,
                    prescription_numbers=sorted(
                        {
                            (item.validation_snapshot or {}).get("prescription", {}).get("prescriptionNumber", "")
                            for item in prescribed_items
                        }
                        - {""}
                    ),
                    required_by=seller_order.action_deadline,
                )
            elif group_valid:
                # Opened here rather than earlier because the action payload
                # carries the amount due, which isn't known until the group's
                # line items have been priced.
                await self._required_actions.open_payment_required(
                    order_id=order.id,
                    seller_order_id=seller_order.id,
                    amount=group_subtotal,
                    currency=checkout.currency,
                    required_by=seller_order.payment_deadline,
                )

            await self._history.add_seller_order_status(
                SellerOrderStatusHistory(
                    seller_order_id=seller_order.id,
                    status_dimension="COMMERCIAL",
                    previous_status=None,
                    new_status=commercial_status,
                    actor_user_id=actor_user_id,
                    actor_type=ActorType.CUSTOMER.value,
                    source_type="CHECKOUT_SUBMIT",
                    source_reference=str(checkout.id),
                )
            )
            if offers_valid:
                await self._history.add_seller_order_status(
                    SellerOrderStatusHistory(
                        seller_order_id=seller_order.id,
                        status_dimension="INVENTORY",
                        previous_status=None,
                        new_status=inventory_status,
                        actor_user_id=actor_user_id,
                        actor_type=ActorType.CUSTOMER.value,
                        source_type="CHECKOUT_SUBMIT",
                        source_reference=str(checkout.id),
                    )
                )
            await self._outbox.enqueue(
                OrderEvent.SELLER_ORDER_CREATED if group_valid else OrderEvent.SELLER_ORDER_REJECTED,
                {"orderId": str(order.id), "sellerOrderId": str(seller_order.id), "branchId": str(branch_id)},
                aggregate_id=seller_order.id,
                aggregate_type="SellerOrder",
            )

            seller_statuses.append(commercial_status)
            order_subtotal += group_subtotal
            if group_valid:
                active_count += 1

        order.subtotal_amount = order_subtotal
        order.total_amount = order_subtotal
        order.active_seller_order_count = active_count
        order.status = derive_parent_status(seller_statuses)

        await self._history.add_order_status(
            OrderStatusHistory(
                order_id=order.id,
                previous_status=None,
                new_status=order.status,
                actor_user_id=actor_user_id,
                actor_type=ActorType.CUSTOMER.value,
                source_type="CHECKOUT_SUBMIT",
                source_reference=str(checkout.id),
            )
        )

        checkout.status = CheckoutStatus.COMPLETED.value
        checkout.submitted_at = now
        checkout.completed_at = now

        await self._outbox.enqueue(
            OrderEvent.ORDER_PLACED,
            {"orderId": str(order.id), "orderNumber": order.order_number, "customerUserId": str(actor_user_id)},
            aggregate_id=order.id,
            aggregate_type="Order",
        )
        return order

    async def _reserve_groups(
        self, checkout: OrderCheckoutSession, groups: dict[uuid.UUID, list[tuple[OrderCheckoutItem, object]]]
    ) -> dict[uuid.UUID, _GroupReservation]:
        """Re-validate offers and reserve stock for every branch group.

        A group is all-or-nothing *within itself* in both checkout modes —
        that predates ALL_OR_NOTHING and is unchanged: one line that cannot
        be reserved rejects its whole group and releases whatever that group
        had already taken, because partial-group splitting needs the
        change-request machinery Iteration 4+ owns.
        """
        outcomes: dict[uuid.UUID, _GroupReservation] = {}
        for branch_id, group in groups.items():
            offers_valid = all(offer is not None for _, offer in group)
            reserved: list[tuple[uuid.UUID, Decimal]] = []
            inventory_ok = offers_valid
            if offers_valid:
                for checkout_item, _offer in group:
                    ok = await self._pharmacies.reserve_stock(
                        checkout_item.listing_id,
                        quantity=checkout_item.requested_quantity,
                        source_reference=f"checkout:{checkout.id}",
                    )
                    if not ok:
                        inventory_ok = False
                        break
                    reserved.append((checkout_item.listing_id, checkout_item.requested_quantity))
                if not inventory_ok:
                    await self._release_reserved(checkout, reserved)
                    reserved = []
            outcomes[branch_id] = _GroupReservation(
                offers_valid=offers_valid, inventory_ok=inventory_ok, reserved=reserved
            )
        return outcomes

    async def _release_reserved(
        self, checkout: OrderCheckoutSession, reserved: list[tuple[uuid.UUID, Decimal]]
    ) -> None:
        for listing_id, quantity in reserved:
            await self._pharmacies.release_stock(
                listing_id, quantity=quantity, source_reference=f"checkout:{checkout.id}"
            )

    async def _allocate_prescriptions(
        self,
        *,
        order: Order,
        seller_order: SellerOrder,
        group: list,
        line_items: list[OrderItem],
        now: datetime.datetime,
    ) -> None:
        """Creates the `order_prescription_allocations` rows for a placed
        prescription group, plus the one `DISPENSING` access grant per
        distinct prescription that lets the pharmacist actually open it.

        The grant is created here, at placement, rather than at `accept`:
        the pharmacist needs to *read* the prescription in order to decide
        whether to accept, so a grant that only appeared on acceptance would
        arrive after the decision it exists to inform. One grant per
        prescription, not per line — a prescription with two lines on the
        same order is one thing being shared, once.
        """
        grants: dict[uuid.UUID, uuid.UUID] = {}
        allocations: list[OrderPrescriptionAllocation] = []

        for (checkout_item, _offer), line_item in zip(group, line_items, strict=True):
            if not checkout_item.prescription_required or checkout_item.prescription_id is None:
                continue
            prescription_id = checkout_item.prescription_id
            snapshot = (checkout_item.validation_snapshot or {}).get("prescription", {})

            if prescription_id not in grants:
                grants[prescription_id] = await self._prescriptions.grant_dispensing_access(
                    prescription_id,
                    patient_id=order.patient_id or order.customer_user_id,
                    pharmacy_id=seller_order.seller_id,
                    branch_id=seller_order.branch_id,
                    now=now,
                )
                await self._external_references.register(
                    order_id=order.id,
                    seller_order_id=seller_order.id,
                    reference_type=ExternalReferenceType.PRESCRIPTION.value,
                    external_system=ExternalSystem.PRESCRIPTIONS.value,
                    external_reference=str(prescription_id),
                    status=PrescriptionStatus.PENDING_REVIEW.value,
                    metadata={
                        "prescriptionNumber": snapshot.get("prescriptionNumber", ""),
                        "accessGrantId": str(grants[prescription_id]),
                    },
                )

            allocations.append(
                OrderPrescriptionAllocation(
                    order_id=order.id,
                    seller_order_id=seller_order.id,
                    order_item_id=line_item.id,
                    prescription_id=prescription_id,
                    prescription_item_id=checkout_item.prescription_item_id,
                    prescription_number=snapshot.get("prescriptionNumber", ""),
                    access_grant_id=grants[prescription_id],
                    status=PrescriptionAllocationStatus.PENDING_REVIEW.value,
                    allocated_quantity=checkout_item.requested_quantity,
                    quantity_unit_code=checkout_item.sale_unit_code,
                    prescription_snapshot=snapshot,
                )
            )

        if allocations:
            await self._prescription_allocations.add_many(allocations)
            await self._history.add_seller_order_status(
                SellerOrderStatusHistory(
                    seller_order_id=seller_order.id,
                    status_dimension="PRESCRIPTION",
                    previous_status=None,
                    new_status=PrescriptionStatus.PENDING_REVIEW.value,
                    actor_user_id=order.customer_user_id,
                    actor_type=ActorType.CUSTOMER.value,
                    source_type="CHECKOUT_SUBMIT",
                    source_reference=str(order.checkout_id),
                )
            )
            await self._outbox.enqueue(
                OrderEvent.PRESCRIPTION_REVIEW_REQUESTED,
                {
                    "orderId": str(order.id),
                    "sellerOrderId": str(seller_order.id),
                    "prescriptionIds": sorted({str(a.prescription_id) for a in allocations}),
                },
                aggregate_id=seller_order.id,
                aggregate_type="SellerOrder",
            )
