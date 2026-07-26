"""Dispense claims, dispensation, and reversal (spec sections 17.7-17.9,
18.3; iteration 6) — the quantity/fill-safe concurrency core of the
module.

Item balances are always locked in ascending `prescription_item_id` order
(spec 18.3/18.4) before any quantity/fill arithmetic, and the database
CHECK constraints on `prescription_item_balances` (spec 15.4) are the
final backstop against over-reservation even if application logic has a
bug — two concurrent claims racing for the last unit can both pass the
Python-level `available_quantity >= requested` check only if they read
before either writes, but the row lock from `get_for_item_for_update`
serialises them, so the second claim's read already reflects the first
claim's reservation.

A dispense claim's items must be consumed **exactly** as claimed — a
dispensation may not request a different quantity than was reserved. Any
partial-vs-full decision against the item's total authorised quantity is
made at claim-creation time, not at dispensation time; this keeps the
"exceeds claim" failure mode simple and matches spec 27.21's "dispense
more than claim -> transaction fails" without needing a second partial-of-
claim negotiation layer the spec doesn't otherwise describe.
"""

from __future__ import annotations

import datetime
import uuid

from app.core.config import Settings
from app.modules.prescriptions.domain.events import PrescriptionEvent
from app.modules.prescriptions.domain.exceptions import PrescriptionError
from app.modules.prescriptions.domain.models import (
    Prescription,
    PrescriptionDispensation,
    PrescriptionDispensationItem,
    PrescriptionDispensationReversal,
    PrescriptionDispenseClaim,
    PrescriptionDispenseClaimItem,
    PrescriptionStatusHistory,
)
from app.modules.prescriptions.domain.repositories import (
    AccessGrantRepository,
    DispensationItemRepository,
    DispensationRepository,
    DispensationReversalRepository,
    DispenseClaimItemRepository,
    DispenseClaimRepository,
    ItemBalanceRepository,
    OutboxRepository,
    PharmacyReviewRepository,
    PrescriptionItemRepository,
    PrescriptionRepository,
    StatusHistoryRepository,
    SubstitutionRepository,
)
from app.modules.prescriptions.infrastructure.pharmacies_adapter import PharmaciesAdapter


class DispenseItemRequest:
    __slots__ = ("prescription_item_id", "quantity", "quantity_unit_code", "substitution_request_id")

    def __init__(self, prescription_item_id: uuid.UUID, quantity: float, quantity_unit_code: str, substitution_request_id: uuid.UUID | None):
        self.prescription_item_id = prescription_item_id
        self.quantity = quantity
        self.quantity_unit_code = quantity_unit_code
        self.substitution_request_id = substitution_request_id


class DispensationItemRequest:
    __slots__ = (
        "prescription_item_id",
        "dispensed_medication_catalogue_item_id",
        "quantity",
        "quantity_unit_code",
        "batch_number",
        "product_expiry_date",
        "substitution_request_id",
    )

    def __init__(
        self,
        prescription_item_id: uuid.UUID,
        dispensed_medication_catalogue_item_id: uuid.UUID,
        quantity: float,
        quantity_unit_code: str,
        batch_number: str | None,
        product_expiry_date: datetime.date | None,
        substitution_request_id: uuid.UUID | None,
    ):
        self.prescription_item_id = prescription_item_id
        self.dispensed_medication_catalogue_item_id = dispensed_medication_catalogue_item_id
        self.quantity = quantity
        self.quantity_unit_code = quantity_unit_code
        self.batch_number = batch_number
        self.product_expiry_date = product_expiry_date
        self.substitution_request_id = substitution_request_id


class ReversalItemRequest:
    __slots__ = ("dispensation_item_id", "reversal_quantity")

    def __init__(self, dispensation_item_id: uuid.UUID, reversal_quantity: float):
        self.dispensation_item_id = dispensation_item_id
        self.reversal_quantity = reversal_quantity


class DispensingService:
    def __init__(
        self,
        prescription_repo: PrescriptionRepository,
        item_repo: PrescriptionItemRepository,
        balance_repo: ItemBalanceRepository,
        pharmacy_review_repo: PharmacyReviewRepository,
        access_grant_repo: AccessGrantRepository,
        substitution_repo: SubstitutionRepository,
        dispense_claim_repo: DispenseClaimRepository,
        dispense_claim_item_repo: DispenseClaimItemRepository,
        dispensation_repo: DispensationRepository,
        dispensation_item_repo: DispensationItemRepository,
        dispensation_reversal_repo: DispensationReversalRepository,
        status_history_repo: StatusHistoryRepository,
        outbox_repo: OutboxRepository,
        pharmacy: PharmaciesAdapter,
        settings: Settings,
    ) -> None:
        self._prescriptions = prescription_repo
        self._items = item_repo
        self._balances = balance_repo
        self._reviews = pharmacy_review_repo
        self._grants = access_grant_repo
        self._substitutions = substitution_repo
        self._claims = dispense_claim_repo
        self._claim_items = dispense_claim_item_repo
        self._dispensations = dispensation_repo
        self._dispensation_items = dispensation_item_repo
        self._reversals = dispensation_reversal_repo
        self._status_history = status_history_repo
        self._outbox = outbox_repo
        self._pharmacy = pharmacy
        self._settings = settings

    def _require_dispensable(self, prescription: Prescription) -> None:
        if prescription.fulfilment_status == "DISPENSING_BLOCKED":
            raise PrescriptionError.for_code("PRESCRIPTION_DISPENSING_BLOCKED")
        if prescription.clinical_status == "EXPIRED":
            raise PrescriptionError.for_code("PRESCRIPTION_EXPIRED")
        if prescription.clinical_status != "ISSUED":
            raise PrescriptionError.for_code("PRESCRIPTION_STATE_INVALID")

    async def create_dispense_claim(
        self,
        prescription_id: uuid.UUID,
        *,
        review_id: uuid.UUID,
        pharmacy_order_id: uuid.UUID | None,
        pharmacy_id: uuid.UUID,
        pharmacy_branch_id: uuid.UUID,
        pharmacist_user_id: uuid.UUID,
        expires_in_seconds: int,
        items: list[DispenseItemRequest],
        idempotency_key: str | None,
        now: datetime.datetime,
    ) -> PrescriptionDispenseClaim:
        if idempotency_key:
            existing = await self._claims.get_by_idempotency_key(pharmacist_user_id, idempotency_key)
            if existing is not None:
                return existing

        review = await self._reviews.get_by_id(review_id)
        if review is None or review.prescription_id != prescription_id:
            raise PrescriptionError.for_code("PRESCRIPTION_PHARMACY_REVIEW_NOT_FOUND")
        if review.status != "APPROVED":
            raise PrescriptionError.for_code("PRESCRIPTION_PHARMACY_REVIEW_STATE_INVALID")
        if not await self._pharmacy.is_pharmacist_authorised(pharmacist_user_id, pharmacy_id=pharmacy_id, branch_id=pharmacy_branch_id):
            raise PrescriptionError.for_code("PRESCRIPTION_PHARMACIST_NOT_AUTHORISED")

        prescription = await self._prescriptions.get_by_id_for_update(prescription_id)
        if prescription is None:
            raise PrescriptionError.for_code("PRESCRIPTION_NOT_FOUND")
        self._require_dispensable(prescription)
        if not items:
            raise PrescriptionError.for_code("PRESCRIPTION_ITEM_REQUIRED")

        sorted_requests = sorted(items, key=lambda r: str(r.prescription_item_id))
        for req in sorted_requests:
            item = await self._items.get_by_id(req.prescription_item_id)
            if item is None or item.prescription_id != prescription_id or item.item_status != "ACTIVE":
                raise PrescriptionError.for_code("PRESCRIPTION_ITEM_NOT_FOUND")
            if req.quantity_unit_code != item.quantity_unit_code:
                raise PrescriptionError.for_code("PRESCRIPTION_QUANTITY_UNIT_MISMATCH")
            if req.substitution_request_id is not None:
                sub = await self._substitutions.get_by_id(req.substitution_request_id)
                if sub is None or sub.prescription_item_id != req.prescription_item_id or sub.status != "APPROVED":
                    raise PrescriptionError.for_code("PRESCRIPTION_SUBSTITUTION_APPROVAL_REQUIRED")

            balance = await self._balances.get_for_item_for_update(req.prescription_item_id)
            if balance is None:
                raise PrescriptionError.for_code("PRESCRIPTION_ITEM_NOT_FOUND")
            # Computed from base counters, not the `available_quantity`/
            # `available_fills` generated columns — see
            # `_recalculate_fulfilment_status`'s comment for why (a
            # duplicate `prescriptionItemId` within the same batch request
            # would otherwise read an already-expired generated column on
            # its second pass).
            available_quantity = float(balance.authorised_quantity) - float(balance.active_claimed_quantity) - float(balance.net_dispensed_quantity)
            available_fills = balance.authorised_fills - balance.active_claimed_fills - balance.consumed_fills
            if available_quantity < req.quantity:
                raise PrescriptionError.for_code("PRESCRIPTION_INSUFFICIENT_AVAILABLE_QUANTITY")
            if available_fills < 1:
                raise PrescriptionError.for_code("PRESCRIPTION_INSUFFICIENT_AVAILABLE_FILLS")

            balance.active_claimed_quantity = float(balance.active_claimed_quantity) + req.quantity
            balance.active_claimed_fills = balance.active_claimed_fills + 1
            balance.updated_at = now

        max_seconds = self._settings.prescription_dispense_claim_max_seconds
        claim = PrescriptionDispenseClaim(
            prescription_id=prescription_id,
            pharmacy_review_id=review_id,
            access_grant_id=review.access_grant_id,
            pharmacy_id=pharmacy_id,
            pharmacy_branch_id=pharmacy_branch_id,
            pharmacist_user_id=pharmacist_user_id,
            pharmacy_order_id=pharmacy_order_id,
            status="ACTIVE",
            expires_at=now + datetime.timedelta(seconds=min(expires_in_seconds, max_seconds)),
            idempotency_key=idempotency_key,
        )
        await self._claims.add(claim)
        for req in sorted_requests:
            await self._claim_items.add(
                PrescriptionDispenseClaimItem(
                    dispense_claim_id=claim.id,
                    prescription_item_id=req.prescription_item_id,
                    claimed_quantity=req.quantity,
                    quantity_unit_code=req.quantity_unit_code,
                    claimed_fills=1,
                    substitution_request_id=req.substitution_request_id,
                )
            )

        await self._outbox.enqueue(
            PrescriptionEvent.DISPENSE_CLAIM_CREATED,
            {"prescriptionId": str(prescription_id), "claimId": str(claim.id)},
            aggregate_id=prescription_id,
            aggregate_version=prescription.version,
        )
        return claim

    async def release_dispense_claim(self, claim_id: uuid.UUID, *, pharmacy_id: uuid.UUID, now: datetime.datetime) -> None:
        claim = await self._claims.get_by_id_for_update(claim_id)
        if claim is None:
            raise PrescriptionError.for_code("PRESCRIPTION_DISPENSE_CLAIM_NOT_FOUND")
        if claim.pharmacy_id != pharmacy_id:
            raise PrescriptionError.for_code("PRESCRIPTION_DISPENSE_CLAIM_OWNERSHIP_INVALID")
        if claim.status != "ACTIVE":
            raise PrescriptionError.for_code("PRESCRIPTION_DISPENSE_CLAIM_ALREADY_CONSUMED")

        await self._release_claim_balances(claim, now=now)
        claim.status = "RELEASED"
        claim.released_at = now
        claim.updated_at = now
        await self._outbox.enqueue(
            PrescriptionEvent.DISPENSE_CLAIM_RELEASED,
            {"prescriptionId": str(claim.prescription_id), "claimId": str(claim.id)},
            aggregate_id=claim.prescription_id,
        )

    async def expire_claim(self, claim: PrescriptionDispenseClaim, *, now: datetime.datetime) -> None:
        """Used by the scheduled expiry job (spec 18.3/23) — idempotent:
        only acts on claims still `ACTIVE`."""
        if claim.status != "ACTIVE":
            return
        await self._release_claim_balances(claim, now=now)
        claim.status = "EXPIRED"
        claim.updated_at = now
        await self._outbox.enqueue(
            PrescriptionEvent.DISPENSE_CLAIM_EXPIRED, {"prescriptionId": str(claim.prescription_id), "claimId": str(claim.id)}, aggregate_id=claim.prescription_id
        )

    async def _release_claim_balances(self, claim: PrescriptionDispenseClaim, *, now: datetime.datetime) -> None:
        claim_items = await self._claim_items.list_for_claim(claim.id)
        for claim_item in sorted(claim_items, key=lambda ci: str(ci.prescription_item_id)):
            balance = await self._balances.get_for_item_for_update(claim_item.prescription_item_id)
            if balance is None:
                continue
            balance.active_claimed_quantity = float(balance.active_claimed_quantity) - float(claim_item.claimed_quantity)
            balance.active_claimed_fills = balance.active_claimed_fills - claim_item.claimed_fills
            balance.updated_at = now

    async def _recalculate_fulfilment_status(self, prescription: Prescription, *, now: datetime.datetime) -> None:
        items = [i for i in await self._items.list_for_prescription(prescription.id) if i.item_status == "ACTIVE"]
        any_dispensed = False
        all_exhausted = True
        for item in items:
            balance = await self._balances.get_for_item(item.id)
            if balance is None:
                all_exhausted = False
                continue
            # Computed from the base counters rather than read from the
            # `available_quantity` generated column: a balance mutated
            # earlier in this same transaction has that column marked
            # expired by SQLAlchemy the moment a dependent column changes,
            # and accessing it here (without an explicit awaited refresh)
            # would trigger an implicit lazy load outside any awaited call,
            # raising `MissingGreenlet` under async SQLAlchemy. The base
            # counters (`authorised_quantity`, `active_claimed_quantity`,
            # `net_dispensed_quantity`) are never themselves expired this
            # way — they hold whatever this transaction just assigned, or
            # were loaded fresh.
            net_dispensed = float(balance.net_dispensed_quantity)
            available = float(balance.authorised_quantity) - float(balance.active_claimed_quantity) - net_dispensed
            if net_dispensed > 0:
                any_dispensed = True
            if available > 0 or float(balance.active_claimed_quantity) > 0:
                all_exhausted = False

        previous = prescription.fulfilment_status
        if all_exhausted and any_dispensed:
            new_status = "FULLY_DISPENSED"
        elif any_dispensed:
            new_status = "PARTIALLY_DISPENSED"
        else:
            new_status = "NOT_DISPENSED"

        if new_status != previous:
            prescription.fulfilment_status = new_status
            await self._status_history.add(
                PrescriptionStatusHistory(
                    prescription_id=prescription.id,
                    status_dimension="FULFILMENT_STATUS",
                    previous_status=previous,
                    new_status=new_status,
                    actor_type="SYSTEM",
                )
            )
            event = PrescriptionEvent.FULLY_DISPENSED if new_status == "FULLY_DISPENSED" else PrescriptionEvent.PARTIALLY_DISPENSED
            if new_status in {"FULLY_DISPENSED", "PARTIALLY_DISPENSED"}:
                await self._outbox.enqueue(
                    event, {"prescriptionId": str(prescription.id)}, aggregate_id=prescription.id, aggregate_version=prescription.version
                )

    async def record_dispensation(
        self,
        prescription_id: uuid.UUID,
        *,
        dispense_claim_id: uuid.UUID,
        pharmacy_order_id: uuid.UUID | None,
        pharmacy_id: uuid.UUID,
        pharmacy_branch_id: uuid.UUID,
        pharmacist_user_id: uuid.UUID,
        fulfilment_mode: str,
        dispensed_at: datetime.datetime,
        pharmacist_attestation: bool,
        items: list[DispensationItemRequest],
        idempotency_key: str | None,
        now: datetime.datetime,
    ) -> PrescriptionDispensation:
        if idempotency_key:
            existing = await self._dispensations.get_by_idempotency_key(pharmacist_user_id, idempotency_key)
            if existing is not None:
                return existing

        if not pharmacist_attestation:
            raise PrescriptionError.for_code("PRESCRIPTION_DISPENSATION_INVALID", "Pharmacist attestation is required.")

        claim = await self._claims.get_by_id_for_update(dispense_claim_id)
        if claim is None or claim.prescription_id != prescription_id:
            raise PrescriptionError.for_code("PRESCRIPTION_DISPENSE_CLAIM_NOT_FOUND")
        if claim.pharmacy_id != pharmacy_id:
            raise PrescriptionError.for_code("PRESCRIPTION_DISPENSE_CLAIM_OWNERSHIP_INVALID")
        if claim.status == "CONSUMED":
            raise PrescriptionError.for_code("PRESCRIPTION_DISPENSE_CLAIM_ALREADY_CONSUMED")
        if claim.status != "ACTIVE" or claim.expires_at <= now:
            if claim.status == "ACTIVE" and claim.expires_at <= now:
                await self._release_claim_balances(claim, now=now)
                claim.status = "EXPIRED"
                claim.updated_at = now
            raise PrescriptionError.for_code("PRESCRIPTION_DISPENSE_CLAIM_EXPIRED")

        prescription = await self._prescriptions.get_by_id_for_update(prescription_id)
        if prescription is None:
            raise PrescriptionError.for_code("PRESCRIPTION_NOT_FOUND")
        self._require_dispensable(prescription)

        claim_items = {ci.prescription_item_id: ci for ci in await self._claim_items.list_for_claim(claim.id)}
        if not items or len(items) != len(claim_items):
            raise PrescriptionError.for_code("PRESCRIPTION_DISPENSATION_INVALID")

        year = f"{now.year}"
        count = await self._dispensations.count_for_year(now.year)
        dispensation = PrescriptionDispensation(
            dispensation_number=f"DISP-{year}-{count + 1:06d}",
            prescription_id=prescription_id,
            dispense_claim_id=claim.id,
            pharmacy_id=pharmacy_id,
            pharmacy_branch_id=pharmacy_branch_id,
            pharmacist_user_id=pharmacist_user_id,
            pharmacy_order_id=pharmacy_order_id,
            fulfilment_mode=fulfilment_mode,
            pharmacist_attestation=pharmacist_attestation,
            dispensed_at=dispensed_at,
            idempotency_key=idempotency_key,
        )
        await self._dispensations.add(dispensation)

        for req in sorted(items, key=lambda r: str(r.prescription_item_id)):
            claim_item = claim_items.get(req.prescription_item_id)
            if claim_item is None:
                raise PrescriptionError.for_code("PRESCRIPTION_DISPENSATION_INVALID")
            if req.quantity != float(claim_item.claimed_quantity):
                raise PrescriptionError.for_code("PRESCRIPTION_DISPENSATION_INVALID", "Dispensed quantity must match the claimed quantity.")

            balance = await self._balances.get_for_item_for_update(req.prescription_item_id)
            if balance is None:
                raise PrescriptionError.for_code("PRESCRIPTION_ITEM_NOT_FOUND")
            balance.active_claimed_quantity = float(balance.active_claimed_quantity) - float(claim_item.claimed_quantity)
            balance.active_claimed_fills = balance.active_claimed_fills - claim_item.claimed_fills
            balance.net_dispensed_quantity = float(balance.net_dispensed_quantity) + req.quantity
            balance.consumed_fills = balance.consumed_fills + claim_item.claimed_fills
            balance.updated_at = now

            await self._dispensation_items.add(
                PrescriptionDispensationItem(
                    dispensation_id=dispensation.id,
                    prescription_item_id=req.prescription_item_id,
                    dispensed_medication_catalogue_item_id=req.dispensed_medication_catalogue_item_id,
                    dispensed_medication_snapshot={"catalogueItemId": str(req.dispensed_medication_catalogue_item_id)},
                    dispensed_quantity=req.quantity,
                    quantity_unit_code=req.quantity_unit_code,
                    consumed_fills=claim_item.claimed_fills,
                    batch_number=req.batch_number,
                    product_expiry_date=req.product_expiry_date,
                    substitution_request_id=req.substitution_request_id,
                )
            )

        claim.status = "CONSUMED"
        claim.consumed_at = now
        claim.updated_at = now

        await self._recalculate_fulfilment_status(prescription, now=now)
        prescription.updated_at = now

        await self._outbox.enqueue(
            PrescriptionEvent.DISPENSATION_RECORDED,
            {"prescriptionId": str(prescription_id), "dispensationId": str(dispensation.id)},
            aggregate_id=prescription_id,
            aggregate_version=prescription.version,
        )
        return dispensation

    async def reverse_dispensation(
        self,
        dispensation_id: uuid.UUID,
        *,
        reversed_by_user_id: uuid.UUID,
        reason_code: str,
        comments: str,
        items: list[ReversalItemRequest],
        idempotency_key: str | None,
        now: datetime.datetime,
    ) -> list[PrescriptionDispensationReversal]:
        if idempotency_key:
            existing = await self._reversals.get_by_idempotency_key(reversed_by_user_id, idempotency_key)
            if existing is not None:
                return [existing]

        dispensation = await self._dispensations.get_by_id(dispensation_id)
        if dispensation is None:
            raise PrescriptionError.for_code("PRESCRIPTION_DISPENSATION_INVALID")
        if not reason_code or not comments:
            raise PrescriptionError.for_code("PRESCRIPTION_DISPENSATION_REVERSAL_NOT_ALLOWED", "A reason code and comments are required.")

        prescription = await self._prescriptions.get_by_id_for_update(dispensation.prescription_id)
        if prescription is None:
            raise PrescriptionError.for_code("PRESCRIPTION_NOT_FOUND")

        reversals: list[PrescriptionDispensationReversal] = []
        for req in sorted(items, key=lambda r: str(r.dispensation_item_id)):
            dispensation_item = await self._dispensation_items.get_by_id_for_update(req.dispensation_item_id)
            if dispensation_item is None or dispensation_item.dispensation_id != dispensation_id:
                raise PrescriptionError.for_code("PRESCRIPTION_DISPENSATION_INVALID")

            prior = await self._reversals.list_for_item(dispensation_item.id)
            already_reversed = sum(float(r.reversal_quantity) for r in prior)
            if already_reversed + req.reversal_quantity > float(dispensation_item.dispensed_quantity):
                raise PrescriptionError.for_code("PRESCRIPTION_DISPENSATION_REVERSAL_EXCEEDS_ORIGINAL")

            balance = await self._balances.get_for_item_for_update(dispensation_item.prescription_item_id)
            if balance is not None:
                balance.net_dispensed_quantity = float(balance.net_dispensed_quantity) - req.reversal_quantity
                balance.updated_at = now

            reversal = PrescriptionDispensationReversal(
                dispensation_id=dispensation_id,
                dispensation_item_id=dispensation_item.id,
                reversal_quantity=req.reversal_quantity,
                reversed_fills=0,
                reason_code=reason_code,
                comments=comments,
                reversed_by_user_id=reversed_by_user_id,
                idempotency_key=idempotency_key,
            )
            await self._reversals.add(reversal)
            reversals.append(reversal)

        await self._recalculate_fulfilment_status(prescription, now=now)
        prescription.updated_at = now

        await self._outbox.enqueue(
            PrescriptionEvent.DISPENSATION_REVERSED,
            {"prescriptionId": str(prescription.id), "dispensationId": str(dispensation_id)},
            aggregate_id=prescription.id,
            aggregate_version=prescription.version,
        )
        return reversals
