"""Listing price management (spec 12.5, transaction boundary 20.2).

Only one current price may exist per listing and currency
(`ux_pharmacy_listing_current_price`) — `set_price` ends the prior current
price in the same transaction before inserting the new one.
"""

from __future__ import annotations

import datetime
import uuid

from app.modules.pharmacies.domain.events import PharmacyEvent
from app.modules.pharmacies.domain.exceptions import PharmacyError
from app.modules.pharmacies.domain.models import PharmacyListing, PharmacyListingPrice
from app.modules.pharmacies.domain.repositories import (
    OutboxRepository,
    PharmacyListingPriceRepository,
    PharmacyListingRepository,
)


class PricingService:
    def __init__(
        self,
        price_repo: PharmacyListingPriceRepository,
        listing_repo: PharmacyListingRepository,
        outbox_repo: OutboxRepository,
    ) -> None:
        self._prices = price_repo
        self._listings = listing_repo
        self._outbox = outbox_repo

    async def set_price(
        self,
        listing: PharmacyListing,
        *,
        amount: float,
        currency: str,
        tax_class_code: str | None,
        tax_included: bool,
        effective_from: datetime.datetime,
        reason_code: str,
        created_by: uuid.UUID,
    ) -> PharmacyListingPrice:
        if amount < 0:
            raise PharmacyError.for_code("PHARMACY_PRICE_INVALID")

        prior = await self._prices.get_current_for_update(listing.id, currency)
        if prior is not None:
            prior.is_current = False
            prior.effective_until = effective_from

        price = PharmacyListingPrice(
            listing_id=listing.id,
            amount=amount,
            currency=currency,
            tax_class_code=tax_class_code,
            tax_included=tax_included,
            effective_from=effective_from,
            is_current=True,
            reason_code=reason_code,
            created_by=created_by,
        )
        await self._prices.add(price)

        # Explicit touch to force an UPDATE on `pharmacy_listings` so its
        # `version_id_col` actually increments (spec 20.2 "Increment
        # listing version") — see the module handoff doc's SQLAlchemy
        # gotchas note: a version_id_col only bumps when the ORM emits an
        # UPDATE for that row, which setting an unrelated child row alone
        # never triggers.
        listing.updated_at = datetime.datetime.now(datetime.UTC)

        await self._outbox.enqueue(
            PharmacyEvent.LISTING_PRICE_CHANGED,
            {"listingId": str(listing.id), "amount": amount, "currency": currency},
            aggregate_id=listing.id,
            aggregate_type="PharmacyListing",
        )
        return price

    async def get_current(self, listing_id: uuid.UUID, currency: str) -> PharmacyListingPrice | None:
        return await self._prices.get_current(listing_id, currency)

    async def list_history(self, listing_id: uuid.UUID) -> list[PharmacyListingPrice]:
        return await self._prices.list_history(listing_id)
