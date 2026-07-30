"""Pharmacies module integration for Orders (Orders spec section 22.5).

Real adapter constructed fresh per call site with the caller's session,
calling the Pharmacies module's own repositories directly — a real
module-to-real module call, no port/Protocol needed, same precedent
`app.modules.prescriptions.infrastructure.pharmacies_adapter.PharmaciesAdapter`
already set for calling directly into Pharmacies.

`get_active_offer` (Iteration 1-2) is the read-only validation checkout
needs. `reserve_stock`/`release_stock`/`commit_stock` (Iteration 3) and
`return_stock` (cancellation-after-payment compensation) are
now implemented too, directly against `pharmacy_inventory_balances` (a
real, working aggregate balance with `reserved_quantity` and a
`GENERATED` `available_quantity` column) plus `pharmacy_inventory_movements`
for audit — **not** against Pharmacies' `PharmacyInventoryReservation`/
`PharmacyInventoryReservationItem`/`PharmacyInventoryReservationAllocation`
models, which exist in `app.modules.pharmacies.domain.models` but have no
repository or service built for them (same unused-scaffolding situation
as `PharmacyOrder`/`MarketplaceCart` — see ORDERS_MODULE_HANDOFF.md).
Reservation here is aggregate-balance-level only, not FEFO batch-level —
which specific physical batch gets consumed is a fulfilment-time (picking)
concern, Iteration 5, not a checkout/payment-time one. `requestFulfilment`
(the rest of spec 22.5) still isn't implemented.

`product_snapshot` is taken directly from `PharmacyListing.catalogue_snapshot`
(what Pharmacies itself captured from the Medication Catalogue mock when
the listing was created) rather than calling
`app.shared.medication_catalogue.port` a second time independently. Spec
16.1 wants checkout to "resolve current classification server-side";
Pharmacies' own listing `status` (which becomes `RECALLED`/`SUSPENDED`/
etc. on a real catalogue change) is what actually gates sellability here,
so a second, redundant Catalogue call would add a dependency without
adding signal.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.pharmacies.domain.models import PharmacyInventoryMovement
from app.modules.pharmacies.infrastructure.repositories import (
    SqlAlchemyPharmacyBranchRepository,
    SqlAlchemyPharmacyInventoryBalanceRepository,
    SqlAlchemyPharmacyInventoryMovementRepository,
    SqlAlchemyPharmacyListingPriceRepository,
    SqlAlchemyPharmacyListingRepository,
    SqlAlchemyPharmacyRepository,
)

_INACTIVE_LISTING_STATUSES = {"DRAFT", "PENDING_REVIEW", "INACTIVE", "SUSPENDED", "RECALLED", "ARCHIVED"}
_SOURCE_TYPE = "ORDERS"


@dataclass(slots=True)
class OfferSnapshot:
    seller_id: uuid.UUID
    branch_id: uuid.UUID
    listing_id: uuid.UUID
    seller_sku: str
    medication_catalogue_item_id: uuid.UUID
    catalogue_version: int
    catalogue_snapshot: dict
    sale_unit_code: str
    units_per_sale_unit: Decimal
    prescription_classification: str
    prescription_required: bool
    maximum_quantity_per_order: Decimal | None
    unit_price: Decimal
    currency: str
    seller_name: str
    branch_name: str
    branch_country_code: str
    branch_timezone: str


class PharmaciesAdapter:
    def __init__(self, session: AsyncSession) -> None:
        self._pharmacies = SqlAlchemyPharmacyRepository(session)
        self._branches = SqlAlchemyPharmacyBranchRepository(session)
        self._listings = SqlAlchemyPharmacyListingRepository(session)
        self._prices = SqlAlchemyPharmacyListingPriceRepository(session)
        self._balances = SqlAlchemyPharmacyInventoryBalanceRepository(session)
        self._movements = SqlAlchemyPharmacyInventoryMovementRepository(session)

    async def get_active_offer(self, listing_id: uuid.UUID, *, currency: str) -> OfferSnapshot | None:
        """Returns the current sellable snapshot for a listing, or `None`
        if the listing, its branch, its pharmacy, or its current price in
        `currency` isn't eligible for a new checkout item right now.
        """
        listing = await self._listings.get_by_id(listing_id)
        if listing is None or listing.deleted_at is not None:
            return None
        if listing.status in _INACTIVE_LISTING_STATUSES or not listing.publicly_visible:
            return None

        branch = await self._branches.get_by_id(listing.branch_id)
        if branch is None or branch.status != "ACTIVE" or branch.deleted_at is not None:
            return None

        pharmacy = await self._pharmacies.get_by_id(listing.pharmacy_id)
        if pharmacy is None or pharmacy.operational_status != "ACTIVE":
            return None

        price = await self._prices.get_current(listing_id, currency)
        if price is None:
            return None

        return OfferSnapshot(
            seller_id=listing.pharmacy_id,
            branch_id=listing.branch_id,
            listing_id=listing.id,
            seller_sku=listing.seller_sku,
            medication_catalogue_item_id=listing.medication_catalogue_item_id,
            catalogue_version=listing.medication_catalogue_version,
            catalogue_snapshot=listing.catalogue_snapshot,
            sale_unit_code=listing.sale_unit_code,
            units_per_sale_unit=listing.units_per_sale_unit,
            prescription_classification=listing.prescription_classification,
            prescription_required=listing.prescription_classification != "OTC",
            maximum_quantity_per_order=listing.maximum_quantity_per_order,
            unit_price=price.amount,
            currency=price.currency,
            seller_name=pharmacy.trading_name,
            branch_name=branch.name,
            branch_country_code=branch.country_code,
            branch_timezone=branch.timezone,
        )

    async def reserve_stock(self, listing_id: uuid.UUID, *, quantity: Decimal, source_reference: str) -> bool:
        """Attempts to reserve `quantity` sale units against the listing's
        balance. Row-locks the balance first (`with_for_update`), so
        concurrent reservation attempts for the same listing serialise
        rather than both reading a stale `available_quantity` — this is
        what actually prevents overselling, not any check in Orders'
        own tables. Returns `False` (no side effect) if the listing has no
        balance row or insufficient stock is available; never raises for
        an ordinary insufficient-stock outcome.
        """
        balance = await self._balances.get_by_listing_for_update(listing_id)
        if balance is None or balance.available_quantity < quantity:
            return False
        balance.reserved_quantity = balance.reserved_quantity + quantity
        await self._movements.add(
            PharmacyInventoryMovement(
                pharmacy_id=balance.pharmacy_id,
                branch_id=balance.branch_id,
                listing_id=listing_id,
                movement_type="RESERVATION",
                reserved_delta=quantity,
                quantity_unit_code=balance.quantity_unit_code,
                source_type=_SOURCE_TYPE,
                source_reference=source_reference,
                reason_code="ORDER_CHECKOUT_RESERVATION",
            )
        )
        return True

    async def release_stock(self, listing_id: uuid.UUID, *, quantity: Decimal, source_reference: str) -> None:
        """Idempotent-in-effect: never drives `reserved_quantity` negative,
        so a duplicate release call (e.g. a retried cancellation) is safe.
        """
        balance = await self._balances.get_by_listing_for_update(listing_id)
        if balance is None:
            return
        released = min(quantity, balance.reserved_quantity)
        if released <= 0:
            return
        balance.reserved_quantity = balance.reserved_quantity - released
        await self._movements.add(
            PharmacyInventoryMovement(
                pharmacy_id=balance.pharmacy_id,
                branch_id=balance.branch_id,
                listing_id=listing_id,
                movement_type="RESERVATION_RELEASE",
                reserved_delta=-released,
                quantity_unit_code=balance.quantity_unit_code,
                source_type=_SOURCE_TYPE,
                source_reference=source_reference,
                reason_code="ORDER_RESERVATION_RELEASED",
            )
        )

    async def return_stock(self, listing_id: uuid.UUID, *, quantity: Decimal, source_reference: str) -> None:
        """Puts already-*committed* (sold) units back on hand — the
        compensation for cancelling a seller order after payment confirmed
        and `commit_stock` ran. Distinct from `release_stock`, which only
        undoes a reservation that was never converted into a sale: here
        `reserved_quantity` is already zero, so only `on_hand_quantity`
        moves.

        Recorded as Pharmacies' own `RETURN_TO_STOCK` movement type (already
        in its CHECK constraint) rather than a bare `ADJUSTMENT_IN`, so the
        audit trail says why the stock came back. Aggregate-balance-level,
        not FEFO batch-level — same limitation as the rest of this adapter,
        and a real pharmacist restocking a specific physical batch is a
        Pharmacies-side concern.
        """
        if quantity <= 0:
            return
        balance = await self._balances.get_by_listing_for_update(listing_id)
        if balance is None:
            return
        balance.on_hand_quantity = balance.on_hand_quantity + quantity
        await self._movements.add(
            PharmacyInventoryMovement(
                pharmacy_id=balance.pharmacy_id,
                branch_id=balance.branch_id,
                listing_id=listing_id,
                movement_type="RETURN_TO_STOCK",
                on_hand_delta=quantity,
                quantity_unit_code=balance.quantity_unit_code,
                source_type=_SOURCE_TYPE,
                source_reference=source_reference,
                reason_code="ORDER_CANCELLED_AFTER_PAYMENT",
            )
        )

    async def commit_stock(self, listing_id: uuid.UUID, *, quantity: Decimal, source_reference: str) -> None:
        """Converts a reservation into an actual sale: on-hand and reserved
        both decrease by `quantity`, preserving the
        `reserved <= on_hand` invariant. Not FEFO-batch-aware — see module
        docstring.
        """
        balance = await self._balances.get_by_listing_for_update(listing_id)
        if balance is None:
            return
        committed = min(quantity, balance.reserved_quantity, balance.on_hand_quantity)
        if committed <= 0:
            return
        balance.on_hand_quantity = balance.on_hand_quantity - committed
        balance.reserved_quantity = balance.reserved_quantity - committed
        await self._movements.add(
            PharmacyInventoryMovement(
                pharmacy_id=balance.pharmacy_id,
                branch_id=balance.branch_id,
                listing_id=listing_id,
                movement_type="SALE",
                on_hand_delta=-committed,
                reserved_delta=-committed,
                quantity_unit_code=balance.quantity_unit_code,
                source_type=_SOURCE_TYPE,
                source_reference=source_reference,
                reason_code="ORDER_PAYMENT_CONFIRMED",
            )
        )
