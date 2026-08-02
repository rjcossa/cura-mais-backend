"""Fulfilment history: what has actually been dispensed, and what is left
(spec sections 12.8, 13.10).

Dispensation rows have always been written correctly and have always driven
balances and `fulfilment_status`; nothing exposed them for reading. A
patient could see "PARTIALLY_DISPENSED" and had no way to learn *what* had
been partially dispensed, by whom, or how much remained; a pharmacist had
to have recorded the dispensation in the same request to ever see its id
(the module's own test suite fetched one through the DB session as a
stand-in for this endpoint).

Read-only and assembly-only: it derives nothing that isn't already stored,
so a summary here can never disagree with what dispensing wrote. Remaining
quantity comes from the balance counters, not from re-summing dispensation
items, because the balance is the row the concurrency control protects —
re-summing would be a second, unlocked opinion of the same number.

Access control stays in the routes, as it does everywhere else in this
module: the patient route 404s a prescription that isn't the caller's, and
the pharmacy route filters to what the caller's pharmacy itself dispensed
(spec 13.10's "lawful pharmacy scope" — a pharmacy learns nothing about a
prescription's fulfilment elsewhere, which would leak both the patient's
other pharmacies and a competitor's activity).
"""

from __future__ import annotations

import datetime
import uuid
from dataclasses import dataclass, field

from app.modules.prescriptions.domain.exceptions import PrescriptionError
from app.modules.prescriptions.domain.repositories import (
    AccessGrantRepository,
    DispensationItemRepository,
    DispensationRepository,
    DispensationReversalRepository,
    ItemBalanceRepository,
    PrescriptionItemRepository,
    PrescriptionRepository,
)
from app.modules.prescriptions.infrastructure.pharmacies_adapter import PharmaciesAdapter


@dataclass(slots=True)
class ItemFulfilmentSummary:
    prescription_item_id: uuid.UUID
    medication_snapshot: dict
    item_status: str
    quantity_unit_code: str
    authorised_quantity: float
    dispensed_quantity: float
    claimed_quantity: float
    remaining_quantity: float
    authorised_fills: int
    consumed_fills: int
    remaining_fills: int


@dataclass(slots=True)
class DispensationItemRecord:
    id: uuid.UUID
    prescription_item_id: uuid.UUID
    dispensed_medication_snapshot: dict
    dispensed_quantity: float
    quantity_unit_code: str
    reversed_quantity: float
    net_quantity: float
    batch_number: str | None
    substituted: bool


@dataclass(slots=True)
class DispensationRecord:
    id: uuid.UUID
    dispensation_number: str
    pharmacy_id: uuid.UUID
    pharmacy_branch_id: uuid.UUID
    fulfilment_mode: str
    dispensed_at: object
    items: list[DispensationItemRecord] = field(default_factory=list)


@dataclass(slots=True)
class FulfilmentHistory:
    prescription_id: uuid.UUID
    prescription_number: str | None
    fulfilment_status: str
    items: list[ItemFulfilmentSummary] = field(default_factory=list)
    dispensations: list[DispensationRecord] = field(default_factory=list)


class FulfilmentQueryService:
    def __init__(
        self,
        prescription_repo: PrescriptionRepository,
        item_repo: PrescriptionItemRepository,
        balance_repo: ItemBalanceRepository,
        dispensation_repo: DispensationRepository,
        dispensation_item_repo: DispensationItemRepository,
        reversal_repo: DispensationReversalRepository,
        access_grant_repo: AccessGrantRepository,
        pharmacies: PharmaciesAdapter,
    ) -> None:
        self._prescriptions = prescription_repo
        self._items = item_repo
        self._balances = balance_repo
        self._dispensations = dispensation_repo
        self._dispensation_items = dispensation_item_repo
        self._reversals = reversal_repo
        self._grants = access_grant_repo
        self._pharmacies = pharmacies

    async def require_pharmacy_access(
        self,
        prescription_id: uuid.UUID,
        *,
        pharmacy_id: uuid.UUID,
        actor_user_id: uuid.UUID,
        now: datetime.datetime,
    ) -> None:
        """A pharmacy may read fulfilment only while it holds live access,
        and only its own staff may read on its behalf.

        Two checks, because `pharmacyId` is caller-supplied: the caller must
        actually be a pharmacist at that pharmacy (otherwise anyone holding
        `PRESCRIPTION_FULFILMENT_READ` could name a competitor's id and read
        its dispensing activity), and that pharmacy must hold a live access
        grant on this prescription. The grant `verify` issues is the module's
        existing answer to "is this pharmacy lawfully looking at this
        prescription", so reading reuses it rather than inventing a second
        rule.

        Both failures raise `PRESCRIPTION_NOT_FOUND` rather than a 403: an
        expired grant, a revoked one, a prescription belonging to someone
        else, and one that never existed must all be indistinguishable, or
        the endpoint becomes an enumeration oracle.
        """
        if not await self._pharmacies.is_pharmacist_authorised(actor_user_id, pharmacy_id=pharmacy_id, branch_id=None):
            raise PrescriptionError.for_code("PRESCRIPTION_NOT_FOUND")

        grants = await self._grants.list_for_prescription(prescription_id)
        for grant in grants:
            if (
                grant.pharmacy_id == pharmacy_id
                and grant.status == "ACTIVE"
                and grant.expires_at > now
                and grant.revoked_at is None
            ):
                return
        raise PrescriptionError.for_code("PRESCRIPTION_NOT_FOUND")

    async def get_history(
        self, prescription_id: uuid.UUID, *, pharmacy_id: uuid.UUID | None = None
    ) -> FulfilmentHistory:
        """Assemble one prescription's fulfilment history.

        `pharmacy_id` narrows the dispensation list to that pharmacy's own
        records. The per-item balance summary is *not* narrowed — a
        remaining quantity is a property of the prescription, and a
        pharmacist about to dispense needs the true remainder, not the
        remainder implied by their own branch's history.
        """
        prescription = await self._prescriptions.get_by_id(prescription_id)
        if prescription is None:
            raise PrescriptionError.for_code("PRESCRIPTION_NOT_FOUND")

        history = FulfilmentHistory(
            prescription_id=prescription.id,
            prescription_number=prescription.prescription_number,
            fulfilment_status=prescription.fulfilment_status,
        )

        for item in await self._items.list_for_prescription(prescription_id):
            balance = await self._balances.get_for_item(item.id)
            authorised = float(item.authorised_quantity)
            if balance is None:
                # Balances are created at issuance, so a draft's items have
                # none. Report the authorised quantity as wholly remaining
                # rather than omitting the item.
                history.items.append(
                    ItemFulfilmentSummary(
                        prescription_item_id=item.id,
                        medication_snapshot=item.medication_snapshot,
                        item_status=item.item_status,
                        quantity_unit_code=item.quantity_unit_code,
                        authorised_quantity=authorised,
                        dispensed_quantity=0.0,
                        claimed_quantity=0.0,
                        remaining_quantity=authorised,
                        authorised_fills=item.authorised_fills,
                        consumed_fills=0,
                        remaining_fills=item.authorised_fills,
                    )
                )
                continue

            # Base counters, never the `available_*` generated columns — see
            # `fulfilment_status.derive_fulfilment_status`'s docstring.
            claimed = float(balance.active_claimed_quantity)
            dispensed = float(balance.net_dispensed_quantity)
            history.items.append(
                ItemFulfilmentSummary(
                    prescription_item_id=item.id,
                    medication_snapshot=item.medication_snapshot,
                    item_status=item.item_status,
                    quantity_unit_code=item.quantity_unit_code,
                    authorised_quantity=float(balance.authorised_quantity),
                    dispensed_quantity=dispensed,
                    claimed_quantity=claimed,
                    remaining_quantity=float(balance.authorised_quantity) - claimed - dispensed,
                    authorised_fills=balance.authorised_fills,
                    consumed_fills=balance.consumed_fills,
                    remaining_fills=balance.authorised_fills - balance.active_claimed_fills - balance.consumed_fills,
                )
            )

        for dispensation in await self._dispensations.list_for_prescription(prescription_id):
            if pharmacy_id is not None and dispensation.pharmacy_id != pharmacy_id:
                continue
            record = DispensationRecord(
                id=dispensation.id,
                dispensation_number=dispensation.dispensation_number,
                pharmacy_id=dispensation.pharmacy_id,
                pharmacy_branch_id=dispensation.pharmacy_branch_id,
                fulfilment_mode=dispensation.fulfilment_mode,
                dispensed_at=dispensation.dispensed_at,
            )
            for line in await self._dispensation_items.list_for_dispensation(dispensation.id):
                reversals = await self._reversals.list_for_item(line.id)
                reversed_quantity = sum(float(r.reversal_quantity) for r in reversals)
                record.items.append(
                    DispensationItemRecord(
                        id=line.id,
                        prescription_item_id=line.prescription_item_id,
                        dispensed_medication_snapshot=line.dispensed_medication_snapshot,
                        dispensed_quantity=float(line.dispensed_quantity),
                        quantity_unit_code=line.quantity_unit_code,
                        reversed_quantity=reversed_quantity,
                        net_quantity=float(line.dispensed_quantity) - reversed_quantity,
                        batch_number=line.batch_number,
                        substituted=line.substitution_request_id is not None,
                    )
                )
            history.dispensations.append(record)

        return history
