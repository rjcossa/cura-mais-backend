"""Repository ports (protocols) the Pharmacies application layer depends
on. Same rationale as every other module's `domain/repositories.py`:
services depend on these Protocols, never on `infrastructure.repositories`
directly, so unit tests can substitute fakes/mocks for the database.

Scoped so far to sections 11-13 (pharmacy/branch/staff, listings/prices/
inventory/import, public marketplace read models). Cart/order/fulfilment
repository protocols are added once those services are built.
"""

from __future__ import annotations

import datetime
import uuid
from typing import Protocol

from app.modules.pharmacies.domain.models import (
    Pharmacy,
    PharmacyBranch,
    PharmacyCatalogueImportJob,
    PharmacyCatalogueImportRow,
    PharmacyInventoryBalance,
    PharmacyInventoryBatch,
    PharmacyInventoryMovement,
    PharmacyListing,
    PharmacyListingPrice,
    PharmacyProcessedEvent,
    PharmacyStaffAssignment,
)


class PharmacyRepository(Protocol):
    async def add(self, pharmacy: Pharmacy) -> None: ...
    async def get_by_id(self, pharmacy_id: uuid.UUID) -> Pharmacy | None: ...
    async def get_by_id_for_update(self, pharmacy_id: uuid.UUID) -> Pharmacy | None: ...
    async def get_by_onboarding_application_id(self, application_id: uuid.UUID) -> Pharmacy | None: ...
    async def search(
        self,
        *,
        verification_status: str | None = None,
        operational_status: str | None = None,
        marketplace_status: str | None = None,
        country_code: str | None = None,
        name: str | None = None,
        page: int = 0,
        size: int = 20,
    ) -> tuple[list[Pharmacy], int]: ...


class PharmacyBranchRepository(Protocol):
    async def add(self, branch: PharmacyBranch) -> None: ...
    async def get_by_id(self, branch_id: uuid.UUID) -> PharmacyBranch | None: ...
    async def get_by_id_for_update(self, branch_id: uuid.UUID) -> PharmacyBranch | None: ...
    async def get_by_code(self, pharmacy_id: uuid.UUID, branch_code: str) -> PharmacyBranch | None: ...
    async def list_for_pharmacy(self, pharmacy_id: uuid.UUID) -> list[PharmacyBranch]: ...


class PharmacyStaffAssignmentRepository(Protocol):
    async def add(self, assignment: PharmacyStaffAssignment) -> None: ...
    async def get_by_id(self, assignment_id: uuid.UUID) -> PharmacyStaffAssignment | None: ...
    async def get_by_id_for_update(self, assignment_id: uuid.UUID) -> PharmacyStaffAssignment | None: ...
    async def list_for_pharmacy(
        self, pharmacy_id: uuid.UUID, *, status: str | None = None
    ) -> list[PharmacyStaffAssignment]: ...
    async def list_for_user(
        self, user_id: uuid.UUID, *, status: str | None = None
    ) -> list[PharmacyStaffAssignment]: ...
    async def get_active_for_branch(
        self, user_id: uuid.UUID, *, pharmacy_id: uuid.UUID, branch_id: uuid.UUID | None
    ) -> PharmacyStaffAssignment | None: ...


class PharmacyListingRepository(Protocol):
    async def add(self, listing: PharmacyListing) -> None: ...
    async def get_by_id(self, listing_id: uuid.UUID) -> PharmacyListing | None: ...
    async def get_by_id_for_update(self, listing_id: uuid.UUID) -> PharmacyListing | None: ...
    async def get_by_sku(self, branch_id: uuid.UUID, seller_sku: str) -> PharmacyListing | None: ...
    async def get_active_offer(
        self, branch_id: uuid.UUID, catalogue_item_id: uuid.UUID, sale_unit_code: str, units_per_sale_unit: float
    ) -> PharmacyListing | None: ...
    async def list_for_branch(
        self,
        branch_id: uuid.UUID,
        *,
        status: str | None = None,
        catalogue_item_id: uuid.UUID | None = None,
        page: int = 0,
        size: int = 50,
    ) -> tuple[list[PharmacyListing], int]: ...
    async def search_public(
        self,
        *,
        query: str | None = None,
        prescription_required: bool | None = None,
        pharmacy_id: uuid.UUID | None = None,
        branch_id: uuid.UUID | None = None,
        catalogue_item_id: uuid.UUID | None = None,
        collection: bool | None = None,
        delivery: bool | None = None,
        page: int = 0,
        size: int = 20,
    ) -> tuple[list[PharmacyListing], int]: ...
    async def search_back_office(
        self,
        *,
        pharmacy_id: uuid.UUID | None = None,
        branch_id: uuid.UUID | None = None,
        catalogue_item_id: uuid.UUID | None = None,
        status: str | None = None,
        moderation_status: str | None = None,
        page: int = 0,
        size: int = 50,
    ) -> tuple[list[PharmacyListing], int]: ...


class PharmacyListingPriceRepository(Protocol):
    async def add(self, price: PharmacyListingPrice) -> None: ...
    async def get_current(self, listing_id: uuid.UUID, currency: str) -> PharmacyListingPrice | None: ...
    async def get_current_for_update(self, listing_id: uuid.UUID, currency: str) -> PharmacyListingPrice | None: ...
    async def list_history(self, listing_id: uuid.UUID) -> list[PharmacyListingPrice]: ...


class PharmacyInventoryBalanceRepository(Protocol):
    async def add(self, balance: PharmacyInventoryBalance) -> None: ...
    async def get_by_listing(self, listing_id: uuid.UUID) -> PharmacyInventoryBalance | None: ...
    async def get_by_listing_for_update(self, listing_id: uuid.UUID) -> PharmacyInventoryBalance | None: ...
    async def list_for_branch(
        self, branch_id: uuid.UUID, *, low_stock: bool = False, page: int = 0, size: int = 50
    ) -> tuple[list[PharmacyInventoryBalance], int]: ...


class PharmacyInventoryBatchRepository(Protocol):
    async def add(self, batch: PharmacyInventoryBatch) -> None: ...
    async def get_by_id(self, batch_id: uuid.UUID) -> PharmacyInventoryBatch | None: ...
    async def get_by_id_for_update(self, batch_id: uuid.UUID) -> PharmacyInventoryBatch | None: ...
    async def get_by_number(
        self, listing_id: uuid.UUID, batch_number: str, expiry_date: datetime.date
    ) -> PharmacyInventoryBatch | None: ...
    async def list_fefo_eligible(self, listing_id: uuid.UUID) -> list[PharmacyInventoryBatch]: ...
    async def list_for_listing(
        self, listing_id: uuid.UUID, *, status: str | None = None, expiring_before: datetime.date | None = None
    ) -> list[PharmacyInventoryBatch]: ...


class PharmacyInventoryMovementRepository(Protocol):
    async def add(self, movement: PharmacyInventoryMovement) -> None: ...
    async def list_for_listing(
        self, listing_id: uuid.UUID, *, page: int = 0, size: int = 50
    ) -> tuple[list[PharmacyInventoryMovement], int]: ...


class PharmacyCatalogueImportJobRepository(Protocol):
    async def add(self, job: PharmacyCatalogueImportJob) -> None: ...
    async def get_by_id(self, job_id: uuid.UUID) -> PharmacyCatalogueImportJob | None: ...
    async def get_by_id_for_update(self, job_id: uuid.UUID) -> PharmacyCatalogueImportJob | None: ...
    async def get_by_idempotency_key(self, submitted_by: uuid.UUID, key: str) -> PharmacyCatalogueImportJob | None: ...


class PharmacyCatalogueImportRowRepository(Protocol):
    async def add(self, row: PharmacyCatalogueImportRow) -> None: ...
    async def add_many(self, rows: list[PharmacyCatalogueImportRow]) -> None: ...
    async def list_for_job(
        self, job_id: uuid.UUID, *, validation_status: str | None = None
    ) -> list[PharmacyCatalogueImportRow]: ...


class PharmacyProcessedEventRepository(Protocol):
    async def has_processed(self, event_id: uuid.UUID) -> PharmacyProcessedEvent | None: ...
    async def mark_processed(
        self, event_id: uuid.UUID, event_type: str, *, aggregate_id: uuid.UUID | None, payload_hash: str | None
    ) -> None: ...


class OutboxRepository(Protocol):
    async def enqueue(
        self,
        event_type: str,
        payload: dict,
        *,
        aggregate_id: uuid.UUID | None = None,
        aggregate_type: str = "PharmacyOrder",
    ) -> None: ...
