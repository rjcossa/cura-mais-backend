"""Inventory receipts, adjustments, quarantine, and reconciliation (spec
12.8-12.13, transaction boundaries 20.3, 21.1).

Every balance/batch mutation here is paired with an immutable
`PharmacyInventoryMovement` row in the same call, and negative balances are
rejected before any write — the same "ledger explains every balance
change" invariant spec section 6.8 and 19.3 both require. Callers must
`flush_and_refresh` the returned balance/batch before reading
`available_quantity` (a database-`Computed` column — see
`app.core.model_helpers`/the module handoff doc's SQLAlchemy-gotchas note).
"""

from __future__ import annotations

import datetime
import uuid

from app.modules.pharmacies.domain.events import PharmacyEvent
from app.modules.pharmacies.domain.exceptions import PharmacyError
from app.modules.pharmacies.domain.models import (
    Pharmacy,
    PharmacyBranch,
    PharmacyInventoryBalance,
    PharmacyInventoryBatch,
    PharmacyInventoryMovement,
    PharmacyListing,
)
from app.modules.pharmacies.domain.repositories import (
    OutboxRepository,
    PharmacyInventoryBalanceRepository,
    PharmacyInventoryBatchRepository,
    PharmacyInventoryMovementRepository,
    PharmacyListingRepository,
)


class InventoryService:
    def __init__(
        self,
        balance_repo: PharmacyInventoryBalanceRepository,
        batch_repo: PharmacyInventoryBatchRepository,
        movement_repo: PharmacyInventoryMovementRepository,
        listing_repo: PharmacyListingRepository,
        outbox_repo: OutboxRepository,
    ) -> None:
        self._balances = balance_repo
        self._batches = batch_repo
        self._movements = movement_repo
        self._listings = listing_repo
        self._outbox = outbox_repo

    async def receive_stock(
        self,
        listing: PharmacyListing,
        pharmacy: Pharmacy,
        branch: PharmacyBranch,
        *,
        quantity: float,
        quantity_unit_code: str,
        batch_number: str,
        product_expiry_date: datetime.date,
        received_date: datetime.date | None,
        supplier_reference: str | None,
        storage_condition_code: str | None,
        reason_code: str,
        performed_by: uuid.UUID,
    ) -> tuple[PharmacyInventoryBalance, PharmacyInventoryBatch]:
        if quantity <= 0:
            raise PharmacyError.for_code("PHARMACY_INVENTORY_ADJUSTMENT_INVALID")
        if product_expiry_date <= (received_date or datetime.date.today()):
            raise PharmacyError.for_code("PHARMACY_INVENTORY_EXPIRY_INVALID")

        balance = await self._balances.get_by_listing_for_update(listing.id)
        if balance is None:
            raise PharmacyError.for_code("PHARMACY_INVENTORY_BALANCE_NOT_FOUND")

        batch = await self._batches.get_by_number(listing.id, batch_number, product_expiry_date)
        if batch is None:
            batch = PharmacyInventoryBatch(
                listing_id=listing.id,
                pharmacy_id=pharmacy.id,
                branch_id=branch.id,
                batch_number=batch_number,
                product_expiry_date=product_expiry_date,
                received_date=received_date,
                supplier_reference=supplier_reference,
                storage_condition_code=storage_condition_code,
                status="AVAILABLE",
            )
            await self._batches.add(batch)
        else:
            batch = await self._batches.get_by_id_for_update(batch.id)

        batch.on_hand_quantity = float(batch.on_hand_quantity) + quantity
        balance.on_hand_quantity = float(balance.on_hand_quantity) + quantity
        balance.last_movement_at = datetime.datetime.now(datetime.UTC)

        await self._movements.add(
            PharmacyInventoryMovement(
                pharmacy_id=pharmacy.id,
                branch_id=branch.id,
                listing_id=listing.id,
                batch_id=batch.id,
                movement_type="RECEIPT",
                on_hand_delta=quantity,
                quantity_unit_code=quantity_unit_code,
                source_type="INVENTORY_RECEIPT",
                source_reference=batch_number,
                reason_code=reason_code,
                performed_by=performed_by,
            )
        )
        await self._outbox.enqueue(
            PharmacyEvent.INVENTORY_RECEIVED,
            {"listingId": str(listing.id), "batchId": str(batch.id), "quantity": quantity},
            aggregate_id=listing.id,
            aggregate_type="PharmacyListing",
        )
        return balance, batch

    async def adjust_stock(
        self,
        listing: PharmacyListing,
        pharmacy: Pharmacy,
        branch: PharmacyBranch,
        *,
        batch_id: uuid.UUID | None,
        adjustment_type: str,
        quantity: float,
        reason_code: str,
        comments: str | None,
        expected_balance_version: int,
        performed_by: uuid.UUID,
    ) -> PharmacyInventoryBalance:
        if adjustment_type not in {"ADJUSTMENT_IN", "ADJUSTMENT_OUT"}:
            raise PharmacyError.for_code("PHARMACY_INVENTORY_ADJUSTMENT_INVALID")
        if quantity <= 0:
            raise PharmacyError.for_code("PHARMACY_INVENTORY_ADJUSTMENT_INVALID")

        balance = await self._balances.get_by_listing_for_update(listing.id)
        if balance is None:
            raise PharmacyError.for_code("PHARMACY_INVENTORY_BALANCE_NOT_FOUND")
        if balance.version != expected_balance_version:
            raise PharmacyError.for_code("PHARMACY_INVENTORY_VERSION_CONFLICT")

        delta = quantity if adjustment_type == "ADJUSTMENT_IN" else -quantity
        if float(balance.on_hand_quantity) + delta < 0:
            raise PharmacyError.for_code("PHARMACY_INVENTORY_NEGATIVE_BALANCE")

        batch = None
        if batch_id is not None:
            batch = await self._batches.get_by_id_for_update(batch_id)
            if batch is None or batch.listing_id != listing.id:
                raise PharmacyError.for_code("PHARMACY_INVENTORY_BATCH_NOT_FOUND")
            if float(batch.on_hand_quantity) + delta < 0:
                raise PharmacyError.for_code("PHARMACY_INVENTORY_NEGATIVE_BALANCE")
            batch.on_hand_quantity = float(batch.on_hand_quantity) + delta

        balance.on_hand_quantity = float(balance.on_hand_quantity) + delta
        balance.last_movement_at = datetime.datetime.now(datetime.UTC)

        await self._movements.add(
            PharmacyInventoryMovement(
                pharmacy_id=pharmacy.id,
                branch_id=branch.id,
                listing_id=listing.id,
                batch_id=batch.id if batch else None,
                movement_type=adjustment_type,
                on_hand_delta=delta,
                quantity_unit_code=balance.quantity_unit_code,
                source_type="MANUAL_ADJUSTMENT",
                reason_code=reason_code,
                comments=comments,
                performed_by=performed_by,
            )
        )
        await self._outbox.enqueue(
            PharmacyEvent.INVENTORY_ADJUSTED,
            {"listingId": str(listing.id), "adjustmentType": adjustment_type, "quantity": quantity},
            aggregate_id=listing.id,
            aggregate_type="PharmacyListing",
        )
        return balance

    async def quarantine_batch(
        self,
        batch: PharmacyInventoryBatch,
        pharmacy: Pharmacy,
        branch: PharmacyBranch,
        *,
        reason_code: str,
        comments: str | None,
        performed_by: uuid.UUID,
    ) -> PharmacyInventoryBatch:
        balance = await self._balances.get_by_listing_for_update(batch.listing_id)
        if balance is None:
            raise PharmacyError.for_code("PHARMACY_INVENTORY_BALANCE_NOT_FOUND")

        quarantinable = (
            float(batch.on_hand_quantity) - float(batch.reserved_quantity) - float(batch.quarantined_quantity)
        )
        if quarantinable <= 0:
            return batch

        batch.quarantined_quantity = float(batch.quarantined_quantity) + quarantinable
        batch.status = "QUARANTINED"
        batch.quarantine_reason_code = reason_code

        balance.quarantined_quantity = float(balance.quarantined_quantity) + quarantinable
        balance.last_movement_at = datetime.datetime.now(datetime.UTC)

        await self._movements.add(
            PharmacyInventoryMovement(
                pharmacy_id=pharmacy.id,
                branch_id=branch.id,
                listing_id=batch.listing_id,
                batch_id=batch.id,
                movement_type="QUARANTINE",
                quarantined_delta=quarantinable,
                quantity_unit_code=balance.quantity_unit_code,
                source_type="QUARANTINE",
                reason_code=reason_code,
                comments=comments,
                performed_by=performed_by,
            )
        )
        await self._outbox.enqueue(
            PharmacyEvent.INVENTORY_BATCH_QUARANTINED,
            {"batchId": str(batch.id), "reasonCode": reason_code},
            aggregate_id=batch.listing_id,
            aggregate_type="PharmacyListing",
        )
        return batch

    async def reconcile(
        self,
        listing: PharmacyListing,
        pharmacy: Pharmacy,
        branch: PharmacyBranch,
        *,
        batch: PharmacyInventoryBatch | None,
        counted_on_hand_quantity: float,
        reason_code: str,
        comments: str | None,
        expected_balance_version: int,
        performed_by: uuid.UUID,
    ) -> PharmacyInventoryBalance:
        balance = await self._balances.get_by_listing_for_update(listing.id)
        if balance is None:
            raise PharmacyError.for_code("PHARMACY_INVENTORY_BALANCE_NOT_FOUND")
        if balance.version != expected_balance_version:
            raise PharmacyError.for_code("PHARMACY_INVENTORY_VERSION_CONFLICT")

        reference_quantity = float(batch.on_hand_quantity) if batch is not None else float(balance.on_hand_quantity)
        delta = counted_on_hand_quantity - reference_quantity
        if delta == 0:
            balance.last_reconciled_at = datetime.datetime.now(datetime.UTC)
            return balance
        if float(balance.on_hand_quantity) + delta < 0:
            raise PharmacyError.for_code("PHARMACY_INVENTORY_NEGATIVE_BALANCE")

        if batch is not None:
            batch.on_hand_quantity = float(batch.on_hand_quantity) + delta
        balance.on_hand_quantity = float(balance.on_hand_quantity) + delta
        balance.last_reconciled_at = datetime.datetime.now(datetime.UTC)
        balance.last_movement_at = balance.last_reconciled_at

        await self._movements.add(
            PharmacyInventoryMovement(
                pharmacy_id=pharmacy.id,
                branch_id=branch.id,
                listing_id=listing.id,
                batch_id=batch.id if batch else None,
                movement_type="RECONCILIATION",
                on_hand_delta=delta,
                quantity_unit_code=balance.quantity_unit_code,
                source_type="RECONCILIATION",
                reason_code=reason_code,
                comments=comments,
                performed_by=performed_by,
            )
        )
        await self._outbox.enqueue(
            PharmacyEvent.INVENTORY_RECONCILED,
            {"listingId": str(listing.id), "delta": delta},
            aggregate_id=listing.id,
            aggregate_type="PharmacyListing",
        )
        return balance

    async def get_balance(self, listing_id: uuid.UUID) -> PharmacyInventoryBalance:
        balance = await self._balances.get_by_listing(listing_id)
        if balance is None:
            raise PharmacyError.for_code("PHARMACY_INVENTORY_BALANCE_NOT_FOUND")
        return balance

    async def list_for_branch(self, branch_id: uuid.UUID, **kwargs) -> tuple[list[PharmacyInventoryBalance], int]:
        return await self._balances.list_for_branch(branch_id, **kwargs)

    async def get_batch(self, batch_id: uuid.UUID) -> PharmacyInventoryBatch:
        batch = await self._batches.get_by_id(batch_id)
        if batch is None:
            raise PharmacyError.for_code("PHARMACY_INVENTORY_BATCH_NOT_FOUND")
        return batch

    async def list_movements(self, listing_id: uuid.UUID, **kwargs) -> tuple[list[PharmacyInventoryMovement], int]:
        return await self._movements.list_for_listing(listing_id, **kwargs)
