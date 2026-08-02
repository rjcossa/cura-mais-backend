"""Medication-recall handling (spec sections 9.3, 16.2; handoff §7.8/§11.4).

The real Medication Catalogue module doesn't exist yet, so there is no
`MedicationRecalled`/`MedicationRecallLifted` event stream to consume (spec
16.2's "events consumed" list stays otherwise unbuilt — see
`app.modules.prescriptions.application.dispensing_service` module
docstring precedent for other honestly-deferred event-consumption gaps).
Recall is instead triggered directly through a back-office endpoint
(`api/recall_routes.py`) that plays the same role a real event handler
would: mark the catalogue item recalled/not-recalled, then automatically
block/unblock dispensing on every ISSUED prescription with an ACTIVE item
referencing that catalogue item (spec 9.3: "may block further dispensing
of affected items").

Only prescriptions this service itself blocked for a recall are ever
unblocked by `lift_recall` — it distinguishes "blocked due to this recall"
from "blocked for an unrelated back-office reason" by checking the most
recent FULFILMENT_STATUS status-history row's `reason_code`, never
touching a prescription a back-office user blocked manually for a
different reason.
"""

from __future__ import annotations

import datetime
import uuid
from dataclasses import dataclass, field

from app.modules.prescriptions.application.fulfilment_status import derive_fulfilment_status
from app.modules.prescriptions.domain.events import PrescriptionEvent
from app.modules.prescriptions.domain.exceptions import PrescriptionError
from app.modules.prescriptions.domain.models import PrescriptionStatusHistory
from app.modules.prescriptions.domain.repositories import (
    ItemBalanceRepository,
    OutboxRepository,
    PrescriptionItemRepository,
    PrescriptionRepository,
    StatusHistoryRepository,
)
from app.shared.medication_catalogue.port import MockMedicationCatalogueAdapter

RECALL_REASON_CODE = "MEDICATION_RECALLED"


@dataclass(slots=True)
class RecallResult:
    catalogue_item_id: uuid.UUID
    affected_prescription_ids: list[uuid.UUID] = field(default_factory=list)
    skipped_prescription_ids: list[uuid.UUID] = field(default_factory=list)


class RecallService:
    def __init__(
        self,
        prescription_repo: PrescriptionRepository,
        item_repo: PrescriptionItemRepository,
        balance_repo: ItemBalanceRepository,
        status_history_repo: StatusHistoryRepository,
        outbox_repo: OutboxRepository,
        catalogue: MockMedicationCatalogueAdapter,
    ) -> None:
        self._prescriptions = prescription_repo
        self._items = item_repo
        self._balances = balance_repo
        self._status_history = status_history_repo
        self._outbox = outbox_repo
        self._catalogue = catalogue

    async def apply_recall(
        self,
        catalogue_item_id: uuid.UUID,
        *,
        reason_code: str,
        comments: str | None,
        actor_user_id: uuid.UUID,
        now: datetime.datetime,
    ) -> RecallResult:
        if self._catalogue.mark_recalled(catalogue_item_id) is None:
            raise PrescriptionError.for_code("PRESCRIPTION_MEDICATION_NOT_FOUND")

        result = RecallResult(catalogue_item_id=catalogue_item_id)
        prescription_ids = await self._items.list_active_prescription_ids_for_catalogue_item(catalogue_item_id)
        for prescription_id in prescription_ids:
            prescription = await self._prescriptions.get_by_id_for_update(prescription_id)
            if prescription is None:
                continue
            if prescription.clinical_status != "ISSUED" or prescription.fulfilment_status == "DISPENSING_BLOCKED":
                result.skipped_prescription_ids.append(prescription_id)
                continue

            previous = prescription.fulfilment_status
            prescription.fulfilment_status = "DISPENSING_BLOCKED"
            prescription.updated_at = now
            await self._status_history.add(
                PrescriptionStatusHistory(
                    prescription_id=prescription_id,
                    status_dimension="FULFILMENT_STATUS",
                    previous_status=previous,
                    new_status="DISPENSING_BLOCKED",
                    actor_user_id=actor_user_id,
                    actor_type="BACK_OFFICE",
                    reason_code=RECALL_REASON_CODE,
                    comments=comments,
                    source_reference=str(catalogue_item_id),
                )
            )
            await self._outbox.enqueue(
                PrescriptionEvent.DISPENSING_BLOCKED,
                {
                    "prescriptionId": str(prescription_id),
                    "reasonCode": RECALL_REASON_CODE,
                    "catalogueItemId": str(catalogue_item_id),
                },
                aggregate_id=prescription_id,
                aggregate_version=prescription.version,
            )
            result.affected_prescription_ids.append(prescription_id)
        return result

    async def lift_recall(
        self,
        catalogue_item_id: uuid.UUID,
        *,
        comments: str | None,
        actor_user_id: uuid.UUID,
        now: datetime.datetime,
    ) -> RecallResult:
        if self._catalogue.lift_recall(catalogue_item_id) is None:
            raise PrescriptionError.for_code("PRESCRIPTION_MEDICATION_NOT_FOUND")

        result = RecallResult(catalogue_item_id=catalogue_item_id)
        prescription_ids = await self._items.list_active_prescription_ids_for_catalogue_item(catalogue_item_id)
        for prescription_id in prescription_ids:
            prescription = await self._prescriptions.get_by_id_for_update(prescription_id)
            if prescription is None or prescription.fulfilment_status != "DISPENSING_BLOCKED":
                result.skipped_prescription_ids.append(prescription_id)
                continue

            history = await self._status_history.list_for_prescription(prescription_id)
            fulfilment_history = [h for h in history if h.status_dimension == "FULFILMENT_STATUS"]
            latest = max(fulfilment_history, key=lambda h: h.created_at, default=None)
            if latest is None or latest.reason_code != RECALL_REASON_CODE:
                result.skipped_prescription_ids.append(prescription_id)
                continue

            # Restores what the balances say the prescription is, the same
            # way `BackOfficeService.unblock_dispensing` does — a recall
            # applied to a prescription that had already been partially
            # dispensed comes back as PARTIALLY_DISPENSED. A recall blocks
            # *further* dispensing (spec 9.3); it does not undo what was
            # already dispensed, so lifting it must not claim otherwise.
            items = [i for i in await self._items.list_for_prescription(prescription_id) if i.item_status == "ACTIVE"]
            balances = [await self._balances.get_for_item(item.id) for item in items]
            restored_status = derive_fulfilment_status(balances)
            prescription.fulfilment_status = restored_status
            prescription.updated_at = now
            await self._status_history.add(
                PrescriptionStatusHistory(
                    prescription_id=prescription_id,
                    status_dimension="FULFILMENT_STATUS",
                    previous_status="DISPENSING_BLOCKED",
                    new_status=restored_status,
                    actor_user_id=actor_user_id,
                    actor_type="BACK_OFFICE",
                    reason_code="MEDICATION_RECALL_LIFTED",
                    comments=comments,
                    source_reference=str(catalogue_item_id),
                )
            )
            await self._outbox.enqueue(
                PrescriptionEvent.DISPENSING_UNBLOCKED,
                {
                    "prescriptionId": str(prescription_id),
                    "reasonCode": "MEDICATION_RECALL_LIFTED",
                    "catalogueItemId": str(catalogue_item_id),
                },
                aggregate_id=prescription_id,
                aggregate_version=prescription.version,
            )
            result.affected_prescription_ids.append(prescription_id)
        return result
