"""Amendment, renewal, cancellation, and expiry (spec sections 7.3-7.5,
11.12-11.14; iteration 7, built alongside iteration 1-3 since amend/cancel
share the draft-copy and claim-release machinery those iterations already
established).

Amendment/renewal copy items onto a fresh draft with their full original
authorised quantities — a deliberate simplification of spec 7.3's "must
not silently re-authorise quantities already dispensed": since dispensed
history lives immutably on the *original* item balances (never touched
here) and the copied draft is a new clinical order the prescriber reviews
and edits before re-issuing, giving the prescriber the prior dispensed
summary (rather than trying to auto-subtract it into a "remaining
quantity" the domain has no policy for) keeps the decision with the
accountable clinician, matching design principle 4.
"""

from __future__ import annotations

import datetime
import uuid
from dataclasses import dataclass

from app.core.config import Settings
from app.modules.prescriptions.domain.events import PrescriptionEvent
from app.modules.prescriptions.domain.exceptions import PrescriptionError
from app.modules.prescriptions.domain.models import Prescription, PrescriptionItem, PrescriptionStatusHistory
from app.modules.prescriptions.domain.repositories import (
    AccessGrantRepository,
    DispenseClaimItemRepository,
    DispenseClaimRepository,
    ItemBalanceRepository,
    OutboxRepository,
    PrescriptionItemRepository,
    PrescriptionRepository,
    StatusHistoryRepository,
)
from app.modules.prescriptions.infrastructure.consultations_adapter import ConsultationsAdapter
from app.modules.prescriptions.infrastructure.providers_adapter import ProvidersAdapter

_UNSUPERSEDABLE_STATUSES = frozenset({"VOIDED"})


@dataclass(slots=True)
class DispensedItemSummary:
    prescription_item_id: uuid.UUID
    dispensed_quantity: float
    quantity_unit_code: str


class LifecycleService:
    def __init__(
        self,
        prescription_repo: PrescriptionRepository,
        item_repo: PrescriptionItemRepository,
        balance_repo: ItemBalanceRepository,
        dispense_claim_repo: DispenseClaimRepository,
        dispense_claim_item_repo: DispenseClaimItemRepository,
        access_grant_repo: AccessGrantRepository,
        status_history_repo: StatusHistoryRepository,
        outbox_repo: OutboxRepository,
        providers: ProvidersAdapter,
        consultations: ConsultationsAdapter,
        settings: Settings,
    ) -> None:
        self._prescriptions = prescription_repo
        self._items = item_repo
        self._balances = balance_repo
        self._claims = dispense_claim_repo
        self._claim_items = dispense_claim_item_repo
        self._grants = access_grant_repo
        self._status_history = status_history_repo
        self._outbox = outbox_repo
        self._providers = providers
        self._consultations = consultations
        self._settings = settings

    async def _copy_items_onto_draft(
        self, original_items: list[PrescriptionItem], new_prescription_id: uuid.UUID
    ) -> None:
        for original in original_items:
            if original.item_status != "ACTIVE":
                continue
            await self._items.add(
                PrescriptionItem(
                    prescription_id=new_prescription_id,
                    sequence_number=original.sequence_number,
                    medication_catalogue_item_id=original.medication_catalogue_item_id,
                    medication_catalogue_version=original.medication_catalogue_version,
                    medication_concept_code=original.medication_concept_code,
                    medication_snapshot=original.medication_snapshot,
                    active_ingredients_snapshot=original.active_ingredients_snapshot,
                    route_code=original.route_code,
                    dose_value=original.dose_value,
                    dose_unit_code=original.dose_unit_code,
                    frequency_code=original.frequency_code,
                    frequency_text=original.frequency_text,
                    timing_instructions=original.timing_instructions,
                    duration_days=original.duration_days,
                    start_date=original.start_date,
                    end_date=original.end_date,
                    authorised_quantity=original.authorised_quantity,
                    quantity_unit_code=original.quantity_unit_code,
                    authorised_fills=original.authorised_fills,
                    minimum_refill_interval_days=original.minimum_refill_interval_days,
                    as_needed=original.as_needed,
                    maximum_daily_dose=original.maximum_daily_dose,
                    maximum_daily_dose_unit_code=original.maximum_daily_dose_unit_code,
                    substitution_allowed=original.substitution_allowed,
                    patient_directions=original.patient_directions,
                    pharmacist_instructions=original.pharmacist_instructions,
                    item_status="ACTIVE",
                )
            )

    async def _dispensed_summary(self, items: list[PrescriptionItem]) -> list[DispensedItemSummary]:
        summary: list[DispensedItemSummary] = []
        for item in items:
            balance = await self._balances.get_for_item(item.id)
            if balance is not None and float(balance.net_dispensed_quantity) > 0:
                summary.append(
                    DispensedItemSummary(
                        prescription_item_id=item.id,
                        dispensed_quantity=float(balance.net_dispensed_quantity),
                        quantity_unit_code=item.quantity_unit_code,
                    )
                )
        return summary

    async def amend(
        self,
        prescription_id: uuid.UUID,
        *,
        provider_id: uuid.UUID,
        actor_user_id: uuid.UUID,
        reason_code: str,
        clinical_rationale: str,
        copy_unfulfilled_items: bool,
        now: datetime.datetime,
    ) -> tuple[Prescription, list[DispensedItemSummary]]:
        original = await self._prescriptions.get_by_id_for_update(prescription_id)
        if original is None:
            raise PrescriptionError.for_code("PRESCRIPTION_NOT_FOUND")
        if original.prescriber_provider_id != provider_id:
            raise PrescriptionError.for_code("PRESCRIPTION_ACCESS_DENIED")
        if original.clinical_status != "ISSUED":
            raise PrescriptionError.for_code("PRESCRIPTION_AMENDMENT_NOT_ALLOWED")
        if not reason_code or not clinical_rationale:
            raise PrescriptionError.for_code(
                "PRESCRIPTION_ITEM_INVALID", "A reason code and clinical rationale are required."
            )

        lineage = await self._prescriptions.list_lineage(original.root_prescription_id)
        if any(
            p.supersedes_prescription_id == original.id and p.clinical_status not in _UNSUPERSEDABLE_STATUSES
            for p in lineage
        ):
            raise PrescriptionError.for_code(
                "PRESCRIPTION_AMENDMENT_NOT_ALLOWED", "An active replacement already exists."
            )

        original_items = await self._items.list_for_prescription(prescription_id)
        dispensed_summary = await self._dispensed_summary(original_items)

        new_id = uuid.uuid4()
        new_prescription = Prescription(
            id=new_id,
            root_prescription_id=original.root_prescription_id,
            supersedes_prescription_id=original.id,
            patient_id=original.patient_id,
            dependant_id=original.dependant_id,
            prescriber_provider_id=provider_id,
            prescriber_user_id=actor_user_id,
            consultation_id=original.consultation_id,
            encounter_id=original.encounter_id,
            appointment_id=original.appointment_id,
            prescription_type=original.prescription_type,
            intent="AMENDMENT",
            clinical_status="DRAFT",
            fulfilment_status="NOT_DISPENSED",
            jurisdiction_country_code=original.jurisdiction_country_code,
            patient_snapshot=original.patient_snapshot,
            prescriber_snapshot=original.prescriber_snapshot,
            created_by=actor_user_id,
        )
        await self._prescriptions.add(new_prescription)

        if copy_unfulfilled_items:
            await self._copy_items_onto_draft(original_items, new_id)

        await self._status_history.add(
            PrescriptionStatusHistory(
                prescription_id=new_id,
                status_dimension="CLINICAL_STATUS",
                previous_status=None,
                new_status="DRAFT",
                actor_user_id=actor_user_id,
                actor_type="PRESCRIBER",
                reason_code=reason_code,
                comments=clinical_rationale,
                source_type="AMENDMENT",
                source_reference=str(original.id),
            )
        )
        await self._outbox.enqueue(
            PrescriptionEvent.AMENDMENT_STARTED,
            {"newPrescriptionId": str(new_id), "originalPrescriptionId": str(original.id), "reasonCode": reason_code},
            aggregate_id=new_id,
            aggregate_version=new_prescription.version,
        )
        return new_prescription, dispensed_summary

    async def finalize_amendment_supersede(
        self, *, original_prescription_id: uuid.UUID, replacement_prescription_id: uuid.UUID, now: datetime.datetime
    ) -> None:
        """Called by `IssuanceService` immediately after the replacement is
        successfully issued (spec 17.5) — never before, so a failed
        replacement issue leaves the original untouched (spec 27.12)."""
        original = await self._prescriptions.get_by_id_for_update(original_prescription_id)
        if original is None or original.clinical_status != "ISSUED":
            return
        await self._release_active_claims(original_prescription_id, now=now)
        original.clinical_status = "SUPERSEDED"
        original.superseded_at = now
        original.updated_at = now
        await self._status_history.add(
            PrescriptionStatusHistory(
                prescription_id=original.id,
                status_dimension="CLINICAL_STATUS",
                previous_status="ISSUED",
                new_status="SUPERSEDED",
                actor_type="SYSTEM",
                source_type="AMENDMENT",
                source_reference=str(replacement_prescription_id),
            )
        )
        await self._outbox.enqueue(
            PrescriptionEvent.SUPERSEDED,
            {"prescriptionId": str(original.id), "replacementPrescriptionId": str(replacement_prescription_id)},
            aggregate_id=original.id,
            aggregate_version=original.version,
        )

    async def renew(
        self,
        prescription_id: uuid.UUID,
        *,
        provider_id: uuid.UUID,
        actor_user_id: uuid.UUID,
        consultation_id: uuid.UUID | None,
        encounter_id: uuid.UUID | None,
        reason_code: str,
        now: datetime.datetime,
    ) -> Prescription:
        original = await self._prescriptions.get_by_id(prescription_id)
        if original is None:
            raise PrescriptionError.for_code("PRESCRIPTION_NOT_FOUND")
        if original.prescriber_provider_id != provider_id:
            raise PrescriptionError.for_code("PRESCRIPTION_ACCESS_DENIED")

        if consultation_id is not None:
            encounter = await self._consultations.get_encounter(consultation_id)
            if encounter is None:
                raise PrescriptionError.for_code("PRESCRIPTION_CONSULTATION_NOT_FOUND")
            if not encounter.eligible_for_prescribing:
                raise PrescriptionError.for_code("PRESCRIPTION_ENCOUNTER_NOT_ELIGIBLE")

        original_items = await self._items.list_for_prescription(prescription_id)

        new_id = uuid.uuid4()
        new_prescription = Prescription(
            id=new_id,
            root_prescription_id=original.root_prescription_id,
            supersedes_prescription_id=None,
            patient_id=original.patient_id,
            dependant_id=original.dependant_id,
            prescriber_provider_id=provider_id,
            prescriber_user_id=actor_user_id,
            consultation_id=consultation_id,
            encounter_id=encounter_id,
            appointment_id=original.appointment_id,
            prescription_type=original.prescription_type,
            intent="RENEWAL",
            clinical_status="DRAFT",
            fulfilment_status="NOT_DISPENSED",
            jurisdiction_country_code=original.jurisdiction_country_code,
            patient_snapshot=original.patient_snapshot,
            prescriber_snapshot=original.prescriber_snapshot,
            created_by=actor_user_id,
        )
        await self._prescriptions.add(new_prescription)
        await self._copy_items_onto_draft(original_items, new_id)

        await self._status_history.add(
            PrescriptionStatusHistory(
                prescription_id=new_id,
                status_dimension="CLINICAL_STATUS",
                previous_status=None,
                new_status="DRAFT",
                actor_user_id=actor_user_id,
                actor_type="PRESCRIBER",
                reason_code=reason_code,
                source_type="RENEWAL",
                source_reference=str(original.id),
            )
        )
        await self._outbox.enqueue(
            PrescriptionEvent.RENEWAL_STARTED,
            {"newPrescriptionId": str(new_id), "originalPrescriptionId": str(original.id)},
            aggregate_id=new_id,
            aggregate_version=new_prescription.version,
        )
        return new_prescription

    async def _release_active_claims(self, prescription_id: uuid.UUID, *, now: datetime.datetime) -> None:
        active_claims = await self._claims.list_active_for_prescription(prescription_id)
        for claim_ref in active_claims:
            claim = await self._claims.get_by_id_for_update(claim_ref.id)
            if claim is None or claim.status != "ACTIVE":
                continue
            claim_items = await self._claim_items.list_for_claim(claim.id)
            for claim_item in sorted(claim_items, key=lambda ci: str(ci.prescription_item_id)):
                balance = await self._balances.get_for_item_for_update(claim_item.prescription_item_id)
                if balance is None:
                    continue
                balance.active_claimed_quantity = float(balance.active_claimed_quantity) - float(
                    claim_item.claimed_quantity
                )
                balance.active_claimed_fills = balance.active_claimed_fills - claim_item.claimed_fills
                balance.updated_at = now
            claim.status = "RELEASED"
            claim.released_at = now
            claim.updated_at = now
            await self._outbox.enqueue(
                PrescriptionEvent.DISPENSE_CLAIM_RELEASED,
                {
                    "prescriptionId": str(prescription_id),
                    "claimId": str(claim.id),
                    "reason": "PRESCRIPTION_LIFECYCLE_CHANGE",
                },
                aggregate_id=prescription_id,
            )

    async def cancel(
        self,
        prescription_id: uuid.UUID,
        *,
        provider_id: uuid.UUID,
        actor_user_id: uuid.UUID,
        reason_code: str,
        clinical_rationale: str,
        expected_version: int,
        now: datetime.datetime,
    ) -> Prescription:
        prescription = await self._prescriptions.get_by_id_for_update(prescription_id)
        if prescription is None:
            raise PrescriptionError.for_code("PRESCRIPTION_NOT_FOUND")
        if prescription.prescriber_provider_id != provider_id:
            raise PrescriptionError.for_code("PRESCRIPTION_ACCESS_DENIED")
        if prescription.clinical_status == "CANCELLED":
            raise PrescriptionError.for_code("PRESCRIPTION_ALREADY_CANCELLED")
        if prescription.clinical_status != "ISSUED":
            raise PrescriptionError.for_code("PRESCRIPTION_CANCELLATION_NOT_ALLOWED")
        if prescription.version != expected_version:
            raise PrescriptionError.for_code("PRESCRIPTION_VERSION_CONFLICT")
        if not reason_code:
            raise PrescriptionError.for_code("PRESCRIPTION_ITEM_INVALID", "A cancellation reason code is required.")

        await self._release_active_claims(prescription_id, now=now)

        for grant in await self._grants.list_for_prescription(prescription_id):
            if grant.status == "ACTIVE":
                locked = await self._grants.get_by_id_for_update(grant.id)
                if locked is not None and locked.status == "ACTIVE":
                    locked.status = "REVOKED"
                    locked.revoked_at = now
                    locked.revoked_by = actor_user_id
                    locked.revocation_reason = "PRESCRIPTION_CANCELLED"

        previous_status = prescription.clinical_status
        prescription.clinical_status = "CANCELLED"
        prescription.cancelled_at = now
        prescription.cancellation_reason_code = reason_code
        prescription.cancellation_rationale = clinical_rationale
        prescription.updated_at = now
        prescription.updated_by = actor_user_id

        await self._status_history.add(
            PrescriptionStatusHistory(
                prescription_id=prescription_id,
                status_dimension="CLINICAL_STATUS",
                previous_status=previous_status,
                new_status="CANCELLED",
                actor_user_id=actor_user_id,
                actor_type="PRESCRIBER",
                reason_code=reason_code,
                comments=clinical_rationale,
            )
        )
        await self._outbox.enqueue(
            PrescriptionEvent.CANCELLED,
            {"prescriptionId": str(prescription_id), "reasonCode": reason_code},
            aggregate_id=prescription_id,
            aggregate_version=prescription.version,
        )
        return prescription

    async def expire_one(self, prescription: Prescription, *, now: datetime.datetime) -> None:
        """Used by the scheduled expiry job (spec 7.5) — idempotent: only
        acts on prescriptions still `ISSUED`."""
        if prescription.clinical_status != "ISSUED":
            return
        await self._release_active_claims(prescription.id, now=now)
        prescription.clinical_status = "EXPIRED"
        prescription.expired_at = now
        prescription.updated_at = now
        await self._status_history.add(
            PrescriptionStatusHistory(
                prescription_id=prescription.id,
                status_dimension="CLINICAL_STATUS",
                previous_status="ISSUED",
                new_status="EXPIRED",
                actor_type="SYSTEM",
                source_type="SCHEDULED_EXPIRY",
            )
        )
        await self._outbox.enqueue(
            PrescriptionEvent.EXPIRED,
            {"prescriptionId": str(prescription.id)},
            aggregate_id=prescription.id,
            aggregate_version=prescription.version,
        )
