"""Public medicine and pharmacy discovery (spec 13.1-13.4). Read-only
projections — checkout (section 14, not yet built) always revalidates
against the authoritative listing/price/inventory records rather than
trusting this projection (spec 13.4's closing line).

Public responses never expose exact stock counts (spec 23.8) — only the
`IN_STOCK`/`LOW_STOCK`/`OUT_OF_STOCK` bucket computed here.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from app.modules.pharmacies.domain.models import PharmacyListing
from app.modules.pharmacies.domain.repositories import (
    PharmacyBranchRepository,
    PharmacyInventoryBalanceRepository,
    PharmacyListingPriceRepository,
    PharmacyListingRepository,
    PharmacyRepository,
)

_DEFAULT_LOW_STOCK_THRESHOLD = 10


@dataclass(slots=True)
class OfferProjection:
    listing: PharmacyListing
    pharmacy_name: str
    pharmacy_verified: bool
    branch_name: str
    branch_city: str | None
    price_amount: float | None
    price_currency: str | None
    price_tax_included: bool | None
    availability: str


def _availability_bucket(available_quantity: float | None, reorder_level: float | None) -> str:
    if available_quantity is None or available_quantity <= 0:
        return "OUT_OF_STOCK"
    threshold = float(reorder_level) if reorder_level is not None else _DEFAULT_LOW_STOCK_THRESHOLD
    if available_quantity <= threshold:
        return "LOW_STOCK"
    return "IN_STOCK"


class MarketplaceQueryService:
    def __init__(
        self,
        listing_repo: PharmacyListingRepository,
        price_repo: PharmacyListingPriceRepository,
        balance_repo: PharmacyInventoryBalanceRepository,
        pharmacy_repo: PharmacyRepository,
        branch_repo: PharmacyBranchRepository,
    ) -> None:
        self._listings = listing_repo
        self._prices = price_repo
        self._balances = balance_repo
        self._pharmacies = pharmacy_repo
        self._branches = branch_repo

    async def _project(self, listing: PharmacyListing, *, currency: str | None) -> OfferProjection:
        pharmacy = await self._pharmacies.get_by_id(listing.pharmacy_id)
        branch = await self._branches.get_by_id(listing.branch_id)
        balance = await self._balances.get_by_listing(listing.id)

        price = None
        if currency:
            price = await self._prices.get_current(listing.id, currency)
        else:
            history = await self._prices.list_history(listing.id)
            price = next((p for p in history if p.is_current), None)

        return OfferProjection(
            listing=listing,
            pharmacy_name=pharmacy.trading_name if pharmacy else "",
            pharmacy_verified=pharmacy.verification_status == "VERIFIED" if pharmacy else False,
            branch_name=branch.name if branch else "",
            branch_city=branch.city if branch else None,
            price_amount=float(price.amount) if price else None,
            price_currency=price.currency if price else None,
            price_tax_included=price.tax_included if price else None,
            availability=_availability_bucket(
                float(balance.available_quantity) if balance else None,
                float(balance.reorder_level) if balance and balance.reorder_level is not None else None,
            ),
        )

    async def search_offers(
        self,
        *,
        query: str | None = None,
        prescription_required: bool | None = None,
        pharmacy_id: uuid.UUID | None = None,
        branch_id: uuid.UUID | None = None,
        catalogue_item_id: uuid.UUID | None = None,
        collection: bool | None = None,
        delivery: bool | None = None,
        currency: str | None = None,
        page: int = 0,
        size: int = 20,
    ) -> tuple[list[OfferProjection], int]:
        listings, total = await self._listings.search_public(
            query=query,
            prescription_required=prescription_required,
            pharmacy_id=pharmacy_id,
            branch_id=branch_id,
            catalogue_item_id=catalogue_item_id,
            collection=collection,
            delivery=delivery,
            page=page,
            size=size,
        )
        offers = [await self._project(listing, currency=currency) for listing in listings]
        return offers, total

    async def get_listing_detail(self, listing_id: uuid.UUID) -> OfferProjection | None:
        listing = await self._listings.get_by_id(listing_id)
        if listing is None or listing.status != "ACTIVE" or not listing.publicly_visible:
            return None
        return await self._project(listing, currency=None)

    async def compare_offers(self, catalogue_item_id: uuid.UUID) -> list[OfferProjection]:
        listings, _ = await self._listings.search_public(catalogue_item_id=catalogue_item_id, page=0, size=100)
        return [await self._project(listing, currency=None) for listing in listings]
