"""Pharmacy listing lifecycle (spec 12.1-12.7, 16.5, 16.6).

Catalogue classification is authoritative (spec 2.4): `prescription_classification`,
`controlled_medicine`, and `catalogue_snapshot` are always copied from the
Medication Catalogue port at creation/activation time, never accepted from
the request body — `schemas.CreateListingRequest`/`UpdateListingRequest`
have no field for them.
"""

from __future__ import annotations

import datetime
import uuid

from app.modules.pharmacies.domain.events import PharmacyEvent
from app.modules.pharmacies.domain.exceptions import PharmacyError
from app.modules.pharmacies.domain.models import Pharmacy, PharmacyBranch, PharmacyInventoryBalance, PharmacyListing
from app.modules.pharmacies.domain.repositories import (
    OutboxRepository,
    PharmacyInventoryBalanceRepository,
    PharmacyListingRepository,
)
from app.modules.pharmacies.infrastructure.catalogue_adapter import CatalogueAdapter

_EDITABLE_FIELDS = {
    "seller_sku",
    "maximum_quantity_per_order",
    "collection_enabled",
    "delivery_enabled",
    "pharmacy_notes",
}

# Classifications that need explicit moderation before going ACTIVE (spec
# 7.7). OTC/PHARMACIST_ONLY are moderation-exempt by default policy — a
# reasonable, documented choice where the spec leaves the exact trigger
# to platform configuration (12.6's "moderation is approved or not
# required").
_MODERATION_REQUIRED_CLASSIFICATIONS = {"PRESCRIPTION_ONLY", "CONTROLLED"}

# `app.shared.medication_catalogue.port`'s mock uses its own vocabulary
# (`OVER_THE_COUNTER`, confirmed by reading its `_default_medications()`)
# rather than this module's spec 9.1 classification enum
# (`OTC`/`PRESCRIPTION_ONLY`/`PHARMACIST_ONLY`/`CONTROLLED`/`NOT_FOR_MARKETPLACE`).
# A real Medication Catalogue module would need to speak this module's
# vocabulary directly (or this map moves to the port boundary); until
# then, translate explicitly rather than pass the raw value into a column
# with a CHECK constraint that doesn't know about it. Unrecognised values
# fail closed to NOT_FOR_MARKETPLACE rather than silently becoming OTC.
_CLASSIFICATION_MAP = {
    "OTC": "OTC",
    "OVER_THE_COUNTER": "OTC",
    "PRESCRIPTION_ONLY": "PRESCRIPTION_ONLY",
    "PHARMACIST_ONLY": "PHARMACIST_ONLY",
    "CONTROLLED": "CONTROLLED",
    "NOT_FOR_MARKETPLACE": "NOT_FOR_MARKETPLACE",
}


def _map_classification(raw: str) -> str:
    return _CLASSIFICATION_MAP.get(raw, "NOT_FOR_MARKETPLACE")


def _catalogue_snapshot(item) -> dict:
    return {
        "catalogueItemId": str(item.id),
        "catalogueVersion": item.catalogue_version,
        "brandName": item.brand_name,
        "genericName": item.generic_name,
        "dosageForm": item.dosage_form,
        "packageSize": item.package_size,
        "packageUnit": item.package_unit,
        "manufacturer": item.manufacturer,
    }


class ListingService:
    def __init__(
        self,
        listing_repo: PharmacyListingRepository,
        balance_repo: PharmacyInventoryBalanceRepository,
        catalogue: CatalogueAdapter,
        outbox_repo: OutboxRepository,
    ) -> None:
        self._listings = listing_repo
        self._balances = balance_repo
        self._catalogue = catalogue
        self._outbox = outbox_repo

    async def create_listing(
        self,
        branch: PharmacyBranch,
        pharmacy: Pharmacy,
        *,
        medication_catalogue_item_id: uuid.UUID,
        seller_sku: str,
        sale_unit_code: str,
        units_per_sale_unit: float,
        maximum_quantity_per_order: float | None,
        collection_enabled: bool,
        delivery_enabled: bool,
        pharmacy_notes: str | None,
        created_by: uuid.UUID,
    ) -> PharmacyListing:
        item = await self._catalogue.get_medication(medication_catalogue_item_id)
        if item is None:
            raise PharmacyError.for_code("PHARMACY_CATALOGUE_ITEM_NOT_FOUND")
        if not item.active or item.recalled:
            raise PharmacyError.for_code("PHARMACY_CATALOGUE_ITEM_NOT_ACTIVE")

        if await self._listings.get_by_sku(branch.id, seller_sku) is not None:
            raise PharmacyError.for_code("PHARMACY_LISTING_SKU_ALREADY_EXISTS")
        if (
            await self._listings.get_active_offer(
                branch.id, medication_catalogue_item_id, sale_unit_code, units_per_sale_unit
            )
            is not None
        ):
            raise PharmacyError.for_code("PHARMACY_LISTING_ALREADY_EXISTS")

        classification = _map_classification(item.prescription_classification)
        controlled = classification == "CONTROLLED"
        if controlled and not branch.controlled_medicine_capable:
            raise PharmacyError.for_code(
                "PHARMACY_LISTING_ACTIVATION_NOT_ALLOWED", "This branch is not authorised to sell controlled medicines."
            )

        listing = PharmacyListing(
            pharmacy_id=pharmacy.id,
            branch_id=branch.id,
            medication_catalogue_item_id=item.id,
            medication_catalogue_version=item.catalogue_version,
            seller_sku=seller_sku,
            sale_unit_code=sale_unit_code,
            units_per_sale_unit=units_per_sale_unit,
            prescription_classification=classification,
            controlled_medicine=controlled,
            status="DRAFT",
            moderation_status="PENDING" if classification in _MODERATION_REQUIRED_CLASSIFICATIONS else "NOT_REQUIRED",
            collection_enabled=collection_enabled,
            delivery_enabled=delivery_enabled,
            maximum_quantity_per_order=maximum_quantity_per_order,
            pharmacy_notes=pharmacy_notes,
            catalogue_snapshot=_catalogue_snapshot(item),
            created_by=created_by,
        )
        await self._listings.add(listing)
        await self._balances.add(
            PharmacyInventoryBalance(
                listing_id=listing.id, pharmacy_id=pharmacy.id, branch_id=branch.id, quantity_unit_code=sale_unit_code
            )
        )
        await self._outbox.enqueue(
            PharmacyEvent.LISTING_CREATED,
            {"listingId": str(listing.id), "branchId": str(branch.id)},
            aggregate_id=listing.id,
            aggregate_type="PharmacyListing",
        )
        return listing

    async def get_listing(self, listing_id: uuid.UUID) -> PharmacyListing:
        listing = await self._listings.get_by_id(listing_id)
        if listing is None:
            raise PharmacyError.for_code("PHARMACY_LISTING_NOT_FOUND")
        return listing

    async def update_listing(
        self, listing: PharmacyListing, *, updates: dict, expected_version: int, updated_by: uuid.UUID
    ) -> PharmacyListing:
        if listing.version != expected_version:
            raise PharmacyError.for_code("PHARMACY_LISTING_VERSION_CONFLICT")
        for field, value in updates.items():
            if field not in _EDITABLE_FIELDS or value is None:
                continue
            setattr(listing, field, value)
        listing.updated_by = updated_by
        await self._outbox.enqueue(
            PharmacyEvent.LISTING_UPDATED,
            {"listingId": str(listing.id)},
            aggregate_id=listing.id,
            aggregate_type="PharmacyListing",
        )
        return listing

    async def activate_listing(
        self,
        listing: PharmacyListing,
        branch: PharmacyBranch,
        pharmacy: Pharmacy,
        has_current_price: bool,
        *,
        now: datetime.datetime,
    ) -> PharmacyListing:
        if pharmacy.operational_status != "ACTIVE" or branch.status != "ACTIVE":
            raise PharmacyError.for_code(
                "PHARMACY_LISTING_ACTIVATION_NOT_ALLOWED", "The pharmacy and branch must both be active."
            )
        if not await self._catalogue.is_medication_active(listing.medication_catalogue_item_id):
            raise PharmacyError.for_code("PHARMACY_CATALOGUE_ITEM_NOT_ACTIVE")
        if listing.moderation_status not in {"APPROVED", "NOT_REQUIRED"}:
            raise PharmacyError.for_code("PHARMACY_LISTING_MODERATION_PENDING")
        if not has_current_price:
            raise PharmacyError.for_code(
                "PHARMACY_LISTING_ACTIVATION_NOT_ALLOWED", "A current price is required before activation."
            )

        listing.status = "ACTIVE"
        listing.publicly_visible = True
        listing.activated_at = now
        await self._outbox.enqueue(
            PharmacyEvent.LISTING_ACTIVATED,
            {"listingId": str(listing.id)},
            aggregate_id=listing.id,
            aggregate_type="PharmacyListing",
        )
        return listing

    async def deactivate_listing(self, listing: PharmacyListing, *, now: datetime.datetime) -> PharmacyListing:
        listing.status = "INACTIVE"
        listing.publicly_visible = False
        listing.deactivated_at = now
        await self._outbox.enqueue(
            PharmacyEvent.LISTING_DEACTIVATED,
            {"listingId": str(listing.id)},
            aggregate_id=listing.id,
            aggregate_type="PharmacyListing",
        )
        return listing

    async def moderate(
        self, listing: PharmacyListing, *, approved: bool, comments: str | None = None
    ) -> PharmacyListing:
        listing.moderation_status = "APPROVED" if approved else "REJECTED"
        await self._outbox.enqueue(
            PharmacyEvent.LISTING_MODERATION_APPROVED if approved else PharmacyEvent.LISTING_MODERATION_REJECTED,
            {"listingId": str(listing.id), "comments": comments},
            aggregate_id=listing.id,
            aggregate_type="PharmacyListing",
        )
        return listing

    async def list_for_branch(self, branch_id: uuid.UUID, **kwargs) -> tuple[list[PharmacyListing], int]:
        return await self._listings.list_for_branch(branch_id, **kwargs)

    async def search_public(self, **kwargs) -> tuple[list[PharmacyListing], int]:
        return await self._listings.search_public(**kwargs)

    async def search_back_office(self, **kwargs) -> tuple[list[PharmacyListing], int]:
        return await self._listings.search_back_office(**kwargs)
