"""SQLAlchemy implementations of the repository ports declared in
`domain/repositories.py`. Same conventions as
`app.modules.appointments.infrastructure.repositories`.
"""

from __future__ import annotations

import datetime
import uuid

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.pharmacies.domain.models import (
    EventOutbox,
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


class SqlAlchemyPharmacyRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, pharmacy: Pharmacy) -> None:
        self._session.add(pharmacy)
        await self._session.flush()

    async def get_by_id(self, pharmacy_id: uuid.UUID) -> Pharmacy | None:
        stmt = select(Pharmacy).where(Pharmacy.id == pharmacy_id, Pharmacy.deleted_at.is_(None))
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_by_id_for_update(self, pharmacy_id: uuid.UUID) -> Pharmacy | None:
        stmt = select(Pharmacy).where(Pharmacy.id == pharmacy_id, Pharmacy.deleted_at.is_(None)).with_for_update()
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_by_onboarding_application_id(self, application_id: uuid.UUID) -> Pharmacy | None:
        stmt = select(Pharmacy).where(Pharmacy.onboarding_application_id == application_id)
        return (await self._session.execute(stmt)).scalar_one_or_none()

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
    ) -> tuple[list[Pharmacy], int]:
        conditions = [Pharmacy.deleted_at.is_(None)]
        if verification_status:
            conditions.append(Pharmacy.verification_status == verification_status)
        if operational_status:
            conditions.append(Pharmacy.operational_status == operational_status)
        if marketplace_status:
            conditions.append(Pharmacy.marketplace_status == marketplace_status)
        if country_code:
            conditions.append(Pharmacy.country_code == country_code)
        if name:
            like = f"%{name}%"
            conditions.append((Pharmacy.trading_name.ilike(like)) | (Pharmacy.legal_name.ilike(like)))

        count_stmt = select(func.count()).select_from(Pharmacy).where(*conditions)
        total = (await self._session.execute(count_stmt)).scalar_one()

        stmt = select(Pharmacy).where(*conditions).order_by(Pharmacy.trading_name).offset(page * size).limit(size)
        rows = list((await self._session.execute(stmt)).scalars().all())
        return rows, total


class SqlAlchemyPharmacyBranchRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, branch: PharmacyBranch) -> None:
        self._session.add(branch)
        await self._session.flush()

    async def get_by_id(self, branch_id: uuid.UUID) -> PharmacyBranch | None:
        stmt = select(PharmacyBranch).where(PharmacyBranch.id == branch_id, PharmacyBranch.deleted_at.is_(None))
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_by_id_for_update(self, branch_id: uuid.UUID) -> PharmacyBranch | None:
        stmt = (
            select(PharmacyBranch)
            .where(PharmacyBranch.id == branch_id, PharmacyBranch.deleted_at.is_(None))
            .with_for_update()
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_by_code(self, pharmacy_id: uuid.UUID, branch_code: str) -> PharmacyBranch | None:
        stmt = select(PharmacyBranch).where(
            PharmacyBranch.pharmacy_id == pharmacy_id,
            PharmacyBranch.branch_code == branch_code,
            PharmacyBranch.deleted_at.is_(None),
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def list_for_pharmacy(self, pharmacy_id: uuid.UUID) -> list[PharmacyBranch]:
        stmt = (
            select(PharmacyBranch)
            .where(PharmacyBranch.pharmacy_id == pharmacy_id, PharmacyBranch.deleted_at.is_(None))
            .order_by(PharmacyBranch.created_at)
        )
        return list((await self._session.execute(stmt)).scalars().all())


class SqlAlchemyPharmacyStaffAssignmentRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, assignment: PharmacyStaffAssignment) -> None:
        self._session.add(assignment)
        await self._session.flush()

    async def get_by_id(self, assignment_id: uuid.UUID) -> PharmacyStaffAssignment | None:
        stmt = select(PharmacyStaffAssignment).where(PharmacyStaffAssignment.id == assignment_id)
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_by_id_for_update(self, assignment_id: uuid.UUID) -> PharmacyStaffAssignment | None:
        stmt = select(PharmacyStaffAssignment).where(PharmacyStaffAssignment.id == assignment_id).with_for_update()
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def list_for_pharmacy(
        self, pharmacy_id: uuid.UUID, *, status: str | None = None
    ) -> list[PharmacyStaffAssignment]:
        conditions = [PharmacyStaffAssignment.pharmacy_id == pharmacy_id]
        if status:
            conditions.append(PharmacyStaffAssignment.status == status)
        stmt = select(PharmacyStaffAssignment).where(*conditions).order_by(PharmacyStaffAssignment.assigned_at)
        return list((await self._session.execute(stmt)).scalars().all())

    async def list_for_user(self, user_id: uuid.UUID, *, status: str | None = None) -> list[PharmacyStaffAssignment]:
        conditions = [PharmacyStaffAssignment.user_id == user_id]
        if status:
            conditions.append(PharmacyStaffAssignment.status == status)
        stmt = select(PharmacyStaffAssignment).where(*conditions).order_by(PharmacyStaffAssignment.assigned_at)
        return list((await self._session.execute(stmt)).scalars().all())

    async def get_active_for_branch(
        self, user_id: uuid.UUID, *, pharmacy_id: uuid.UUID, branch_id: uuid.UUID | None
    ) -> PharmacyStaffAssignment | None:
        conditions = [
            PharmacyStaffAssignment.user_id == user_id,
            PharmacyStaffAssignment.pharmacy_id == pharmacy_id,
            PharmacyStaffAssignment.status == "ACTIVE",
        ]
        if branch_id is not None:
            conditions.append(
                (PharmacyStaffAssignment.branch_id == branch_id) | (PharmacyStaffAssignment.branch_id.is_(None))
            )
        stmt = select(PharmacyStaffAssignment).where(*conditions).order_by(PharmacyStaffAssignment.branch_id.is_(None))
        return (await self._session.execute(stmt)).scalars().first()


class SqlAlchemyPharmacyListingRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, listing: PharmacyListing) -> None:
        self._session.add(listing)
        await self._session.flush()

    async def get_by_id(self, listing_id: uuid.UUID) -> PharmacyListing | None:
        stmt = select(PharmacyListing).where(PharmacyListing.id == listing_id, PharmacyListing.deleted_at.is_(None))
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_by_id_for_update(self, listing_id: uuid.UUID) -> PharmacyListing | None:
        stmt = (
            select(PharmacyListing)
            .where(PharmacyListing.id == listing_id, PharmacyListing.deleted_at.is_(None))
            .with_for_update()
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_by_sku(self, branch_id: uuid.UUID, seller_sku: str) -> PharmacyListing | None:
        stmt = select(PharmacyListing).where(
            PharmacyListing.branch_id == branch_id,
            PharmacyListing.seller_sku == seller_sku,
            PharmacyListing.deleted_at.is_(None),
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_active_offer(
        self, branch_id: uuid.UUID, catalogue_item_id: uuid.UUID, sale_unit_code: str, units_per_sale_unit: float
    ) -> PharmacyListing | None:
        stmt = select(PharmacyListing).where(
            PharmacyListing.branch_id == branch_id,
            PharmacyListing.medication_catalogue_item_id == catalogue_item_id,
            PharmacyListing.sale_unit_code == sale_unit_code,
            PharmacyListing.units_per_sale_unit == units_per_sale_unit,
            PharmacyListing.deleted_at.is_(None),
            PharmacyListing.status != "ARCHIVED",
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def list_for_branch(
        self,
        branch_id: uuid.UUID,
        *,
        status: str | None = None,
        catalogue_item_id: uuid.UUID | None = None,
        page: int = 0,
        size: int = 50,
    ) -> tuple[list[PharmacyListing], int]:
        conditions = [PharmacyListing.branch_id == branch_id, PharmacyListing.deleted_at.is_(None)]
        if status:
            conditions.append(PharmacyListing.status == status)
        if catalogue_item_id:
            conditions.append(PharmacyListing.medication_catalogue_item_id == catalogue_item_id)

        total = (
            await self._session.execute(select(func.count()).select_from(PharmacyListing).where(*conditions))
        ).scalar_one()
        stmt = (
            select(PharmacyListing)
            .where(*conditions)
            .order_by(PharmacyListing.created_at.desc())
            .offset(page * size)
            .limit(size)
        )
        rows = list((await self._session.execute(stmt)).scalars().all())
        return rows, total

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
    ) -> tuple[list[PharmacyListing], int]:
        conditions = [
            PharmacyListing.deleted_at.is_(None),
            PharmacyListing.status == "ACTIVE",
            PharmacyListing.publicly_visible.is_(True),
        ]
        if pharmacy_id:
            conditions.append(PharmacyListing.pharmacy_id == pharmacy_id)
        if branch_id:
            conditions.append(PharmacyListing.branch_id == branch_id)
        if catalogue_item_id:
            conditions.append(PharmacyListing.medication_catalogue_item_id == catalogue_item_id)
        if prescription_required is not None:
            if prescription_required:
                conditions.append(PharmacyListing.prescription_classification != "OTC")
            else:
                conditions.append(PharmacyListing.prescription_classification == "OTC")
        if collection is True:
            conditions.append(PharmacyListing.collection_enabled.is_(True))
        if delivery is True:
            conditions.append(PharmacyListing.delivery_enabled.is_(True))
        if query:
            like = f"%{query}%"
            conditions.append(
                (PharmacyListing.seller_sku.ilike(like))
                | (PharmacyListing.catalogue_snapshot["brandName"].astext.ilike(like))
                | (PharmacyListing.catalogue_snapshot["genericName"].astext.ilike(like))
            )

        total = (
            await self._session.execute(select(func.count()).select_from(PharmacyListing).where(*conditions))
        ).scalar_one()
        stmt = (
            select(PharmacyListing)
            .where(*conditions)
            .order_by(PharmacyListing.created_at.desc())
            .offset(page * size)
            .limit(size)
        )
        rows = list((await self._session.execute(stmt)).scalars().all())
        return rows, total

    async def search_back_office(
        self,
        *,
        pharmacy_id: uuid.UUID | None = None,
        branch_id: uuid.UUID | None = None,
        catalogue_item_id: uuid.UUID | None = None,
        status: str | None = None,
        moderation_status: str | None = None,
        classification: str | None = None,
        recalled: bool | None = None,
        page: int = 0,
        size: int = 50,
    ) -> tuple[list[PharmacyListing], int]:
        conditions = [PharmacyListing.deleted_at.is_(None)]
        if pharmacy_id:
            conditions.append(PharmacyListing.pharmacy_id == pharmacy_id)
        if branch_id:
            conditions.append(PharmacyListing.branch_id == branch_id)
        if catalogue_item_id:
            conditions.append(PharmacyListing.medication_catalogue_item_id == catalogue_item_id)
        if status:
            conditions.append(PharmacyListing.status == status)
        if moderation_status:
            conditions.append(PharmacyListing.moderation_status == moderation_status)
        if classification:
            conditions.append(PharmacyListing.prescription_classification == classification)
        if recalled is not None:
            # `recalled_at` is the recall record; `status == 'RECALLED'` is the
            # operational consequence and can be lifted independently, so the
            # timestamp is the truthful filter for "has this been recalled".
            conditions.append(
                PharmacyListing.recalled_at.is_not(None) if recalled else PharmacyListing.recalled_at.is_(None)
            )

        total = (
            await self._session.execute(select(func.count()).select_from(PharmacyListing).where(*conditions))
        ).scalar_one()
        stmt = (
            select(PharmacyListing)
            .where(*conditions)
            .order_by(PharmacyListing.created_at.desc())
            .offset(page * size)
            .limit(size)
        )
        rows = list((await self._session.execute(stmt)).scalars().all())
        return rows, total


class SqlAlchemyPharmacyListingPriceRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, price: PharmacyListingPrice) -> None:
        self._session.add(price)
        await self._session.flush()

    async def get_current(self, listing_id: uuid.UUID, currency: str) -> PharmacyListingPrice | None:
        stmt = select(PharmacyListingPrice).where(
            PharmacyListingPrice.listing_id == listing_id,
            PharmacyListingPrice.currency == currency,
            PharmacyListingPrice.is_current.is_(True),
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_current_for_update(self, listing_id: uuid.UUID, currency: str) -> PharmacyListingPrice | None:
        stmt = (
            select(PharmacyListingPrice)
            .where(
                PharmacyListingPrice.listing_id == listing_id,
                PharmacyListingPrice.currency == currency,
                PharmacyListingPrice.is_current.is_(True),
            )
            .with_for_update()
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def list_history(self, listing_id: uuid.UUID) -> list[PharmacyListingPrice]:
        stmt = (
            select(PharmacyListingPrice)
            .where(PharmacyListingPrice.listing_id == listing_id)
            .order_by(PharmacyListingPrice.effective_from.desc())
        )
        return list((await self._session.execute(stmt)).scalars().all())


class SqlAlchemyPharmacyInventoryBalanceRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, balance: PharmacyInventoryBalance) -> None:
        self._session.add(balance)
        await self._session.flush()

    async def get_by_listing(self, listing_id: uuid.UUID) -> PharmacyInventoryBalance | None:
        stmt = select(PharmacyInventoryBalance).where(PharmacyInventoryBalance.listing_id == listing_id)
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_by_listing_for_update(self, listing_id: uuid.UUID) -> PharmacyInventoryBalance | None:
        stmt = (
            select(PharmacyInventoryBalance).where(PharmacyInventoryBalance.listing_id == listing_id).with_for_update()
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def list_for_branch(
        self, branch_id: uuid.UUID, *, low_stock: bool = False, page: int = 0, size: int = 50
    ) -> tuple[list[PharmacyInventoryBalance], int]:
        conditions = [PharmacyInventoryBalance.branch_id == branch_id]
        if low_stock:
            conditions.append(PharmacyInventoryBalance.reorder_level.is_not(None))
            conditions.append(PharmacyInventoryBalance.available_quantity <= PharmacyInventoryBalance.reorder_level)
        total = (
            await self._session.execute(select(func.count()).select_from(PharmacyInventoryBalance).where(*conditions))
        ).scalar_one()
        stmt = select(PharmacyInventoryBalance).where(*conditions).offset(page * size).limit(size)
        rows = list((await self._session.execute(stmt)).scalars().all())
        return rows, total


class SqlAlchemyPharmacyInventoryBatchRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, batch: PharmacyInventoryBatch) -> None:
        self._session.add(batch)
        await self._session.flush()

    async def get_by_id(self, batch_id: uuid.UUID) -> PharmacyInventoryBatch | None:
        stmt = select(PharmacyInventoryBatch).where(PharmacyInventoryBatch.id == batch_id)
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_by_id_for_update(self, batch_id: uuid.UUID) -> PharmacyInventoryBatch | None:
        stmt = select(PharmacyInventoryBatch).where(PharmacyInventoryBatch.id == batch_id).with_for_update()
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_by_number(
        self, listing_id: uuid.UUID, batch_number: str, expiry_date: datetime.date
    ) -> PharmacyInventoryBatch | None:
        stmt = select(PharmacyInventoryBatch).where(
            PharmacyInventoryBatch.listing_id == listing_id,
            PharmacyInventoryBatch.batch_number == batch_number,
            PharmacyInventoryBatch.product_expiry_date == expiry_date,
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def list_fefo_eligible(self, listing_id: uuid.UUID) -> list[PharmacyInventoryBatch]:
        stmt = (
            select(PharmacyInventoryBatch)
            .where(
                PharmacyInventoryBatch.listing_id == listing_id,
                PharmacyInventoryBatch.status == "AVAILABLE",
                PharmacyInventoryBatch.available_quantity > 0,
            )
            .order_by(PharmacyInventoryBatch.product_expiry_date)
            .with_for_update()
        )
        return list((await self._session.execute(stmt)).scalars().all())

    async def list_for_listing(
        self, listing_id: uuid.UUID, *, status: str | None = None, expiring_before: datetime.date | None = None
    ) -> list[PharmacyInventoryBatch]:
        conditions = [PharmacyInventoryBatch.listing_id == listing_id]
        if status:
            conditions.append(PharmacyInventoryBatch.status == status)
        if expiring_before:
            conditions.append(PharmacyInventoryBatch.product_expiry_date < expiring_before)
        stmt = select(PharmacyInventoryBatch).where(*conditions).order_by(PharmacyInventoryBatch.product_expiry_date)
        return list((await self._session.execute(stmt)).scalars().all())


class SqlAlchemyPharmacyInventoryMovementRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, movement: PharmacyInventoryMovement) -> None:
        self._session.add(movement)
        await self._session.flush()

    async def list_for_listing(
        self, listing_id: uuid.UUID, *, page: int = 0, size: int = 50
    ) -> tuple[list[PharmacyInventoryMovement], int]:
        conditions = [PharmacyInventoryMovement.listing_id == listing_id]
        total = (
            await self._session.execute(select(func.count()).select_from(PharmacyInventoryMovement).where(*conditions))
        ).scalar_one()
        stmt = (
            select(PharmacyInventoryMovement)
            .where(*conditions)
            .order_by(PharmacyInventoryMovement.occurred_at.desc())
            .offset(page * size)
            .limit(size)
        )
        rows = list((await self._session.execute(stmt)).scalars().all())
        return rows, total


class SqlAlchemyPharmacyCatalogueImportJobRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, job: PharmacyCatalogueImportJob) -> None:
        self._session.add(job)
        await self._session.flush()

    async def get_by_id(self, job_id: uuid.UUID) -> PharmacyCatalogueImportJob | None:
        stmt = select(PharmacyCatalogueImportJob).where(PharmacyCatalogueImportJob.id == job_id)
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_by_id_for_update(self, job_id: uuid.UUID) -> PharmacyCatalogueImportJob | None:
        stmt = select(PharmacyCatalogueImportJob).where(PharmacyCatalogueImportJob.id == job_id).with_for_update()
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_by_idempotency_key(self, submitted_by: uuid.UUID, key: str) -> PharmacyCatalogueImportJob | None:
        stmt = select(PharmacyCatalogueImportJob).where(
            PharmacyCatalogueImportJob.submitted_by == submitted_by, PharmacyCatalogueImportJob.idempotency_key == key
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()


class SqlAlchemyPharmacyCatalogueImportRowRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, row: PharmacyCatalogueImportRow) -> None:
        self._session.add(row)
        await self._session.flush()

    async def add_many(self, rows: list[PharmacyCatalogueImportRow]) -> None:
        self._session.add_all(rows)
        await self._session.flush()

    async def list_for_job(
        self, job_id: uuid.UUID, *, validation_status: str | None = None
    ) -> list[PharmacyCatalogueImportRow]:
        conditions = [PharmacyCatalogueImportRow.import_job_id == job_id]
        if validation_status:
            conditions.append(PharmacyCatalogueImportRow.validation_status == validation_status)
        stmt = select(PharmacyCatalogueImportRow).where(*conditions).order_by(PharmacyCatalogueImportRow.row_number)
        return list((await self._session.execute(stmt)).scalars().all())


class SqlAlchemyPharmacyProcessedEventRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def has_processed(self, event_id: uuid.UUID) -> PharmacyProcessedEvent | None:
        stmt = select(PharmacyProcessedEvent).where(PharmacyProcessedEvent.event_id == event_id)
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def mark_processed(
        self, event_id: uuid.UUID, event_type: str, *, aggregate_id: uuid.UUID | None, payload_hash: str | None
    ) -> None:
        self._session.add(
            PharmacyProcessedEvent(
                event_id=event_id, event_type=event_type, aggregate_id=aggregate_id, payload_hash=payload_hash
            )
        )
        await self._session.flush()


class SqlAlchemyOutboxRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def enqueue(
        self,
        event_type: str,
        payload: dict,
        *,
        aggregate_id: uuid.UUID | None = None,
        aggregate_type: str = "PharmacyOrder",
    ) -> None:
        self._session.add(
            EventOutbox(
                event_type=event_type, aggregate_type=aggregate_type, aggregate_id=aggregate_id, payload=payload
            )
        )
        await self._session.flush()
