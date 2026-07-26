"""FastAPI dependency wiring for the Pharmacies module. Same rationale as
every other module's `api/deps.py`: each factory builds a fresh set of
repositories/adapters bound to the current request's `AsyncSession`.
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.exceptions import PermissionDeniedError
from app.modules.identity.api.deps import CurrentAuth
from app.modules.identity.application.identity_ports import IdentityQueryService
from app.modules.identity.infrastructure.repositories import (
    SqlAlchemyRoleRepository,
    SqlAlchemyUserRepository,
)
from app.modules.pharmacies.application.branch_service import BranchService
from app.modules.pharmacies.application.import_service import ImportService
from app.modules.pharmacies.application.inventory_service import InventoryService
from app.modules.pharmacies.application.listing_service import ListingService
from app.modules.pharmacies.application.marketplace_query_service import MarketplaceQueryService
from app.modules.pharmacies.application.pharmacy_profile_service import PharmacyProfileService
from app.modules.pharmacies.application.pricing_service import PricingService
from app.modules.pharmacies.application.staff_service import StaffService
from app.modules.pharmacies.domain.exceptions import PharmacyError
from app.modules.pharmacies.infrastructure.catalogue_adapter import CatalogueAdapter
from app.modules.pharmacies.infrastructure.documents_adapter import DocumentsAdapter
from app.modules.pharmacies.infrastructure.identity_adapter import IdentityAdapter
from app.modules.pharmacies.infrastructure.repositories import (
    SqlAlchemyOutboxRepository,
    SqlAlchemyPharmacyBranchRepository,
    SqlAlchemyPharmacyCatalogueImportJobRepository,
    SqlAlchemyPharmacyCatalogueImportRowRepository,
    SqlAlchemyPharmacyInventoryBalanceRepository,
    SqlAlchemyPharmacyInventoryBatchRepository,
    SqlAlchemyPharmacyInventoryMovementRepository,
    SqlAlchemyPharmacyListingPriceRepository,
    SqlAlchemyPharmacyListingRepository,
    SqlAlchemyPharmacyRepository,
    SqlAlchemyPharmacyStaffAssignmentRepository,
)
from app.shared.documents.port import get_document_adapter
from app.shared.medication_catalogue.port import get_medication_catalogue_adapter

DbSession = Annotated[AsyncSession, Depends(get_db)]


async def flush_and_refresh(db: AsyncSession, *objects) -> None:
    """Call after a route mutates an already-persistent entity (not a
    fresh `add()`) and is about to serialize it in the response. See
    `app.modules.providers.api.deps.flush_and_refresh`'s docstring for why
    this is a hard requirement under async SQLAlchemy — required here in
    particular for `PharmacyInventoryBalance`/`PharmacyInventoryBatch`,
    whose `available_quantity` is a database-computed column (never set in
    Python, never trustworthy until refreshed).
    """
    await db.flush()
    for obj in objects:
        await db.refresh(obj)


def _repos(db: AsyncSession) -> dict:
    return {
        "pharmacy": SqlAlchemyPharmacyRepository(db),
        "branch": SqlAlchemyPharmacyBranchRepository(db),
        "staff": SqlAlchemyPharmacyStaffAssignmentRepository(db),
        "listing": SqlAlchemyPharmacyListingRepository(db),
        "price": SqlAlchemyPharmacyListingPriceRepository(db),
        "balance": SqlAlchemyPharmacyInventoryBalanceRepository(db),
        "batch": SqlAlchemyPharmacyInventoryBatchRepository(db),
        "movement": SqlAlchemyPharmacyInventoryMovementRepository(db),
        "import_job": SqlAlchemyPharmacyCatalogueImportJobRepository(db),
        "import_row": SqlAlchemyPharmacyCatalogueImportRowRepository(db),
        "outbox": SqlAlchemyOutboxRepository(db),
    }


def _identity_adapter(db: AsyncSession) -> IdentityAdapter:
    return IdentityAdapter(IdentityQueryService(SqlAlchemyUserRepository(db), SqlAlchemyRoleRepository(db)))


def _catalogue_adapter() -> CatalogueAdapter:
    return CatalogueAdapter(get_medication_catalogue_adapter())


def _documents_adapter() -> DocumentsAdapter:
    return DocumentsAdapter(get_document_adapter())


def get_pharmacy_profile_service(db: DbSession) -> PharmacyProfileService:
    r = _repos(db)
    return PharmacyProfileService(r["pharmacy"], r["outbox"])


def get_branch_service(db: DbSession) -> BranchService:
    r = _repos(db)
    return BranchService(r["branch"], r["staff"], r["outbox"])


def get_staff_service(db: DbSession) -> StaffService:
    r = _repos(db)
    return StaffService(r["staff"], _identity_adapter(db), r["outbox"])


def get_listing_service(db: DbSession) -> ListingService:
    r = _repos(db)
    return ListingService(r["listing"], r["balance"], _catalogue_adapter(), r["outbox"])


def get_pricing_service(db: DbSession) -> PricingService:
    r = _repos(db)
    return PricingService(r["price"], r["listing"], r["outbox"])


def get_inventory_service(db: DbSession) -> InventoryService:
    r = _repos(db)
    return InventoryService(r["balance"], r["batch"], r["movement"], r["listing"], r["outbox"])


def get_import_service(db: DbSession) -> ImportService:
    r = _repos(db)
    return ImportService(r["import_job"], r["import_row"], _documents_adapter(), r["outbox"])


def get_marketplace_query_service(db: DbSession) -> MarketplaceQueryService:
    r = _repos(db)
    return MarketplaceQueryService(r["listing"], r["price"], r["balance"], r["pharmacy"], r["branch"])


async def require_pharmacy_staff(auth: CurrentAuth, db: DbSession) -> uuid.UUID:
    """Resolves the caller's own pharmacy from their active staff
    assignment — same "derive the scoped ID from the caller, don't trust a
    client-supplied one" idiom as
    `app.modules.appointments.api.deps.require_provider_id`.
    """
    staff_repo = SqlAlchemyPharmacyStaffAssignmentRepository(db)
    assignments = await staff_repo.list_for_user(auth.user.id, status="ACTIVE")
    if not assignments:
        raise PermissionDeniedError("No active pharmacy staff assignment exists for this account.")
    return assignments[0].pharmacy_id


CurrentPharmacyId = Annotated[uuid.UUID, Depends(require_pharmacy_staff)]


def require_permission(auth: CurrentAuth, code: str) -> None:
    if code not in auth.claims.permissions:
        raise PermissionDeniedError()


async def get_branch_scoped(branch_id: uuid.UUID, pharmacy_id: CurrentPharmacyId, db: DbSession):
    branch_repo = SqlAlchemyPharmacyBranchRepository(db)
    branch = await branch_repo.get_by_id(branch_id)
    if branch is None or branch.pharmacy_id != pharmacy_id:
        raise PharmacyError.for_code("PHARMACY_BRANCH_NOT_FOUND")
    return branch
