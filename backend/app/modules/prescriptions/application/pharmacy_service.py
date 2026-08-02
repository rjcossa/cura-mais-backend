"""Pharmacy verification, review, clarification, and substitution (spec
sections 13.1-13.8; iteration 5).

Verification never distinguishes "prescription doesn't exist" from "token
doesn't match" in its error code beyond what the registry already exposes
(spec 13.1: "must not reveal prescription existence without a valid
access basis") — a missing prescription number and an unmatched token both
map to `PRESCRIPTION_VERIFICATION_TOKEN_INVALID`.

Substitution equivalence is decided server-side from the Medication
Catalogue's `substitution_group` (spec 27.19: "Client-supplied equivalence
statement is not trusted") — `equivalence_basis` is stored for the record
but never used to authorise the proposal.
"""

from __future__ import annotations

import datetime
import hashlib
import hmac
import uuid
from dataclasses import dataclass

from app.core.config import Settings
from app.modules.prescriptions.domain.events import PrescriptionEvent
from app.modules.prescriptions.domain.exceptions import PrescriptionError
from app.modules.prescriptions.domain.models import (
    Prescription,
    PrescriptionClarificationCase,
    PrescriptionPharmacyReview,
    PrescriptionSubstitutionRequest,
)
from app.modules.prescriptions.domain.repositories import (
    AccessGrantRepository,
    ClarificationRepository,
    ItemBalanceRepository,
    OutboxRepository,
    PharmacyReviewRepository,
    PrescriptionItemRepository,
    PrescriptionRepository,
    SignatureRepository,
    StatusHistoryRepository,
    SubstitutionRepository,
)
from app.modules.prescriptions.infrastructure.pharmacies_adapter import PharmaciesAdapter
from app.shared.medication_catalogue.port import MedicationCataloguePort

_ACTIVE_GRANT_STATUSES = frozenset({"ACTIVE"})


@dataclass(slots=True)
class VerifiedItem:
    item_id: uuid.UUID
    medication_snapshot: dict
    authorised_quantity: float
    available_quantity: float
    quantity_unit_code: str
    substitution_allowed: bool


@dataclass(slots=True)
class VerificationResult:
    prescription: Prescription
    signature_valid: bool
    patient_match_required: bool
    items: list[VerifiedItem]


def _hash_token(value: str, pepper: str) -> str:
    return hmac.new(pepper.encode(), value.encode(), hashlib.sha256).hexdigest()


class PharmacyReviewService:
    def __init__(
        self,
        prescription_repo: PrescriptionRepository,
        item_repo: PrescriptionItemRepository,
        balance_repo: ItemBalanceRepository,
        access_grant_repo: AccessGrantRepository,
        signature_repo: SignatureRepository,
        pharmacy_review_repo: PharmacyReviewRepository,
        clarification_repo: ClarificationRepository,
        substitution_repo: SubstitutionRepository,
        catalogue: MedicationCataloguePort,
        status_history_repo: StatusHistoryRepository,
        outbox_repo: OutboxRepository,
        pharmacy: PharmaciesAdapter,
        settings: Settings,
    ) -> None:
        self._prescriptions = prescription_repo
        self._items = item_repo
        self._balances = balance_repo
        self._grants = access_grant_repo
        self._signatures = signature_repo
        self._reviews = pharmacy_review_repo
        self._clarifications = clarification_repo
        self._substitutions = substitution_repo
        self._catalogue = catalogue
        self._status_history = status_history_repo
        self._outbox = outbox_repo
        self._pharmacy = pharmacy
        self._settings = settings

    async def verify(
        self,
        *,
        prescription_number: str,
        verification_token: str,
        pharmacy_id: uuid.UUID,
        pharmacy_branch_id: uuid.UUID,
        now: datetime.datetime,
    ) -> VerificationResult:
        if not await self._pharmacy.is_pharmacy_active(pharmacy_id):
            raise PrescriptionError.for_code("PRESCRIPTION_PHARMACY_NOT_ACTIVE")
        if not await self._pharmacy.is_pharmacy_branch_active(pharmacy_branch_id):
            raise PrescriptionError.for_code("PRESCRIPTION_PHARMACY_BRANCH_NOT_ACTIVE")

        prescription = await self._prescriptions.get_by_number(prescription_number)
        if prescription is None:
            raise PrescriptionError.for_code("PRESCRIPTION_VERIFICATION_TOKEN_INVALID")

        token_hash = _hash_token(verification_token, self._settings.token_hash_pepper)
        grant = await self._grants.get_by_token_hash(token_hash)
        if grant is None or grant.prescription_id != prescription.id:
            raise PrescriptionError.for_code("PRESCRIPTION_VERIFICATION_TOKEN_INVALID")
        if grant.pharmacy_id != pharmacy_id or (
            grant.pharmacy_branch_id and grant.pharmacy_branch_id != pharmacy_branch_id
        ):
            raise PrescriptionError.for_code("PRESCRIPTION_VERIFICATION_TOKEN_INVALID")
        if grant.status == "REVOKED":
            raise PrescriptionError.for_code("PRESCRIPTION_ACCESS_GRANT_REVOKED")
        if grant.status == "EXPIRED" or grant.expires_at <= now:
            raise PrescriptionError.for_code("PRESCRIPTION_ACCESS_GRANT_EXPIRED")
        if grant.access_token_max_uses is not None and grant.access_token_use_count >= grant.access_token_max_uses:
            raise PrescriptionError.for_code("PRESCRIPTION_ACCESS_GRANT_EXPIRED")

        locked_grant = await self._grants.get_by_id_for_update(grant.id)
        if locked_grant is not None:
            locked_grant.access_token_use_count += 1

        signature = await self._signatures.get_for_prescription(prescription.id)
        signature_valid = signature is not None and signature.verification_status == "VALID"

        items = await self._items.list_for_prescription(prescription.id)
        verified_items: list[VerifiedItem] = []
        for item in items:
            if item.item_status != "ACTIVE":
                continue
            balance = await self._balances.get_for_item(item.id)
            # Computed from base counters, not the generated column — see
            # `dispensing_service._recalculate_fulfilment_status`'s comment.
            available = (
                float(balance.authorised_quantity)
                - float(balance.active_claimed_quantity)
                - float(balance.net_dispensed_quantity)
                if balance is not None
                else float(item.authorised_quantity)
            )
            verified_items.append(
                VerifiedItem(
                    item_id=item.id,
                    medication_snapshot=item.medication_snapshot,
                    authorised_quantity=float(item.authorised_quantity),
                    available_quantity=available,
                    quantity_unit_code=item.quantity_unit_code,
                    substitution_allowed=item.substitution_allowed,
                )
            )

        await self._outbox.enqueue(
            PrescriptionEvent.VERIFIED_BY_PHARMACY,
            {
                "prescriptionId": str(prescription.id),
                "pharmacyId": str(pharmacy_id),
                "pharmacyBranchId": str(pharmacy_branch_id),
            },
            aggregate_id=prescription.id,
        )
        return VerificationResult(
            prescription=prescription,
            signature_valid=signature_valid,
            patient_match_required=True,
            items=verified_items,
        )

    async def create_review(
        self,
        prescription_id: uuid.UUID,
        *,
        access_grant_id: uuid.UUID,
        pharmacy_id: uuid.UUID,
        pharmacy_branch_id: uuid.UUID,
        pharmacist_user_id: uuid.UUID,
        patient_identity_confirmed: bool,
        signature_confirmed: bool,
        now: datetime.datetime,
    ) -> PrescriptionPharmacyReview:
        prescription = await self._prescriptions.get_by_id(prescription_id)
        if prescription is None:
            raise PrescriptionError.for_code("PRESCRIPTION_NOT_FOUND")
        if prescription.clinical_status != "ISSUED":
            raise PrescriptionError.for_code("PRESCRIPTION_STATE_INVALID")
        if not await self._pharmacy.is_pharmacist_authorised(
            pharmacist_user_id, pharmacy_id=pharmacy_id, branch_id=pharmacy_branch_id
        ):
            raise PrescriptionError.for_code("PRESCRIPTION_PHARMACIST_NOT_AUTHORISED")

        grant = await self._grants.get_by_id(access_grant_id)
        if grant is None or grant.prescription_id != prescription_id or grant.status != "ACTIVE":
            raise PrescriptionError.for_code("PRESCRIPTION_ACCESS_GRANT_NOT_FOUND")

        review = PrescriptionPharmacyReview(
            prescription_id=prescription_id,
            access_grant_id=access_grant_id,
            pharmacy_id=pharmacy_id,
            pharmacy_branch_id=pharmacy_branch_id,
            pharmacist_user_id=pharmacist_user_id,
            status="PENDING",
            patient_identity_confirmed=patient_identity_confirmed,
            signature_confirmed=signature_confirmed,
            started_at=now,
        )
        await self._reviews.add(review)
        await self._outbox.enqueue(
            PrescriptionEvent.PHARMACY_REVIEW_STARTED,
            {"prescriptionId": str(prescription_id), "reviewId": str(review.id)},
            aggregate_id=prescription_id,
        )
        return review

    async def approve_review(
        self,
        review_id: uuid.UUID,
        *,
        pharmacist_user_id: uuid.UUID,
        comments: str | None,
        pharmacist_attestation: bool,
        now: datetime.datetime,
    ) -> PrescriptionPharmacyReview:
        review = await self._reviews.get_by_id_for_update(review_id)
        if review is None:
            raise PrescriptionError.for_code("PRESCRIPTION_PHARMACY_REVIEW_NOT_FOUND")
        if review.status not in {"PENDING", "IN_REVIEW"}:
            raise PrescriptionError.for_code("PRESCRIPTION_PHARMACY_REVIEW_STATE_INVALID")
        if not pharmacist_attestation or not review.patient_identity_confirmed or not review.signature_confirmed:
            raise PrescriptionError.for_code(
                "PRESCRIPTION_PHARMACY_REVIEW_STATE_INVALID", "Attestation and confirmations are required."
            )

        review.status = "APPROVED"
        review.comments = comments
        review.decided_at = now
        review.updated_at = now
        await self._outbox.enqueue(
            PrescriptionEvent.PHARMACY_REVIEW_APPROVED,
            {"prescriptionId": str(review.prescription_id), "reviewId": str(review.id)},
            aggregate_id=review.prescription_id,
        )
        return review

    async def reject_review(
        self,
        review_id: uuid.UUID,
        *,
        pharmacist_user_id: uuid.UUID,
        reason_code: str,
        comments: str | None,
        now: datetime.datetime,
    ) -> PrescriptionPharmacyReview:
        review = await self._reviews.get_by_id_for_update(review_id)
        if review is None:
            raise PrescriptionError.for_code("PRESCRIPTION_PHARMACY_REVIEW_NOT_FOUND")
        if review.status not in {"PENDING", "IN_REVIEW", "CLARIFICATION_REQUIRED"}:
            raise PrescriptionError.for_code("PRESCRIPTION_PHARMACY_REVIEW_STATE_INVALID")
        if not reason_code:
            raise PrescriptionError.for_code("PRESCRIPTION_ITEM_INVALID", "A rejection reason code is required.")

        review.status = "REJECTED"
        review.decision_reason_code = reason_code
        review.comments = comments
        review.decided_at = now
        review.updated_at = now
        await self._outbox.enqueue(
            PrescriptionEvent.PHARMACY_REVIEW_REJECTED,
            {"prescriptionId": str(review.prescription_id), "reviewId": str(review.id), "reasonCode": reason_code},
            aggregate_id=review.prescription_id,
        )
        return review

    async def request_clarification(
        self,
        prescription_id: uuid.UUID,
        *,
        pharmacy_review_id: uuid.UUID | None,
        opened_by_user_id: uuid.UUID,
        opened_by_actor_type: str,
        target_actor_type: str,
        reason_code: str,
        message: str,
        now: datetime.datetime,
    ) -> PrescriptionClarificationCase:
        prescription = await self._prescriptions.get_by_id(prescription_id)
        if prescription is None:
            raise PrescriptionError.for_code("PRESCRIPTION_NOT_FOUND")

        case = PrescriptionClarificationCase(
            prescription_id=prescription_id,
            pharmacy_review_id=pharmacy_review_id,
            opened_by_user_id=opened_by_user_id,
            opened_by_actor_type=opened_by_actor_type,
            target_actor_type=target_actor_type,
            reason_code=reason_code,
            summary=message,
            status="OPEN",
        )
        await self._clarifications.add(case)

        if pharmacy_review_id is not None:
            review = await self._reviews.get_by_id_for_update(pharmacy_review_id)
            if review is not None:
                review.status = "CLARIFICATION_REQUIRED"
                review.updated_at = now

        await self._outbox.enqueue(
            PrescriptionEvent.CLARIFICATION_REQUESTED,
            {"prescriptionId": str(prescription_id), "caseId": str(case.id), "targetActorType": target_actor_type},
            aggregate_id=prescription_id,
        )
        return case

    async def resolve_clarification(
        self,
        case_id: uuid.UUID,
        *,
        actor_user_id: uuid.UUID,
        resolution_code: str,
        resolution_summary: str,
        now: datetime.datetime,
    ) -> PrescriptionClarificationCase:
        case = await self._clarifications.get_by_id_for_update(case_id)
        if case is None:
            raise PrescriptionError.for_code("PRESCRIPTION_CLARIFICATION_NOT_FOUND")
        if case.status in {"RESOLVED", "CLOSED", "CANCELLED"}:
            raise PrescriptionError.for_code("PRESCRIPTION_STATE_INVALID")

        case.status = "RESOLVED"
        case.resolved_by_user_id = actor_user_id
        case.resolution_code = resolution_code
        case.resolution_summary = resolution_summary
        case.resolved_at = now
        case.closed_at = now

        await self._outbox.enqueue(
            PrescriptionEvent.CLARIFICATION_RESOLVED,
            {"prescriptionId": str(case.prescription_id), "caseId": str(case.id)},
            aggregate_id=case.prescription_id,
        )
        return case

    async def propose_substitution(
        self,
        prescription_id: uuid.UUID,
        item_id: uuid.UUID,
        *,
        pharmacy_review_id: uuid.UUID,
        requested_by_pharmacist_user_id: uuid.UUID,
        pharmacy_id: uuid.UUID,
        pharmacy_branch_id: uuid.UUID,
        proposed_medication_catalogue_item_id: uuid.UUID,
        reason_code: str,
        equivalence_basis: str,
        comments: str | None,
        now: datetime.datetime,
    ) -> PrescriptionSubstitutionRequest:
        item = await self._items.get_by_id(item_id)
        if item is None or item.prescription_id != prescription_id:
            raise PrescriptionError.for_code("PRESCRIPTION_ITEM_NOT_FOUND")
        if not item.substitution_allowed:
            raise PrescriptionError.for_code("PRESCRIPTION_SUBSTITUTION_NOT_ALLOWED")

        original = await self._catalogue.get_medication(item.medication_catalogue_item_id)
        proposed = await self._catalogue.get_medication(proposed_medication_catalogue_item_id)
        if proposed is None:
            raise PrescriptionError.for_code("PRESCRIPTION_MEDICATION_NOT_FOUND")
        if (
            original is None
            or not original.substitution_group
            or original.substitution_group != proposed.substitution_group
        ):
            raise PrescriptionError.for_code("PRESCRIPTION_SUBSTITUTION_NOT_EQUIVALENT")

        request = PrescriptionSubstitutionRequest(
            prescription_id=prescription_id,
            prescription_item_id=item_id,
            pharmacy_review_id=pharmacy_review_id,
            requested_by_pharmacist_user_id=requested_by_pharmacist_user_id,
            pharmacy_id=pharmacy_id,
            pharmacy_branch_id=pharmacy_branch_id,
            proposed_medication_catalogue_item_id=proposed.id,
            proposed_medication_snapshot={
                "catalogueItemId": str(proposed.id),
                "brandName": proposed.brand_name,
                "genericName": proposed.generic_name,
            },
            reason_code=reason_code,
            equivalence_basis=equivalence_basis,
            comments=comments,
            patient_approval_required=True,
            prescriber_approval_required=False,
            status="PATIENT_APPROVAL_REQUIRED",
        )
        await self._substitutions.add(request)
        await self._outbox.enqueue(
            PrescriptionEvent.SUBSTITUTION_PROPOSED,
            {"prescriptionId": str(prescription_id), "substitutionId": str(request.id)},
            aggregate_id=prescription_id,
        )
        return request

    async def patient_decide_substitution(
        self, substitution_id: uuid.UUID, *, patient_user_id: uuid.UUID, decision: str, now: datetime.datetime
    ) -> PrescriptionSubstitutionRequest:
        request = await self._substitutions.get_by_id_for_update(substitution_id)
        if request is None:
            raise PrescriptionError.for_code("PRESCRIPTION_SUBSTITUTION_NOT_FOUND")
        prescription = await self._prescriptions.get_by_id(request.prescription_id)
        if prescription is None or prescription.patient_id != patient_user_id:
            raise PrescriptionError.for_code("PRESCRIPTION_ACCESS_DENIED")
        if request.status != "PATIENT_APPROVAL_REQUIRED":
            raise PrescriptionError.for_code("PRESCRIPTION_STATE_INVALID")

        request.patient_decision = decision
        request.patient_decided_by = patient_user_id
        request.patient_decided_at = now

        if decision == "REJECTED":
            request.status = "REJECTED"
            await self._outbox.enqueue(
                PrescriptionEvent.SUBSTITUTION_REJECTED,
                {"prescriptionId": str(request.prescription_id), "substitutionId": str(request.id)},
                aggregate_id=request.prescription_id,
            )
        else:
            request.status = "PRESCRIBER_APPROVAL_REQUIRED" if request.prescriber_approval_required else "APPROVED"
            if request.status == "APPROVED":
                await self._outbox.enqueue(
                    PrescriptionEvent.SUBSTITUTION_APPROVED,
                    {"prescriptionId": str(request.prescription_id), "substitutionId": str(request.id)},
                    aggregate_id=request.prescription_id,
                )
        return request

    async def prescriber_decide_substitution(
        self,
        substitution_id: uuid.UUID,
        *,
        provider_id: uuid.UUID,
        decision: str,
        clinical_rationale: str,
        now: datetime.datetime,
    ) -> PrescriptionSubstitutionRequest:
        request = await self._substitutions.get_by_id_for_update(substitution_id)
        if request is None:
            raise PrescriptionError.for_code("PRESCRIPTION_SUBSTITUTION_NOT_FOUND")
        prescription = await self._prescriptions.get_by_id(request.prescription_id)
        if prescription is None or prescription.prescriber_provider_id != provider_id:
            raise PrescriptionError.for_code("PRESCRIPTION_ACCESS_DENIED")
        if request.status != "PRESCRIBER_APPROVAL_REQUIRED":
            raise PrescriptionError.for_code("PRESCRIPTION_STATE_INVALID")

        request.prescriber_decision = decision
        request.prescriber_decided_by = provider_id
        request.prescriber_decided_at = now
        request.prescriber_clinical_rationale = clinical_rationale
        request.status = "APPROVED" if decision == "APPROVED" else "REJECTED"

        event = (
            PrescriptionEvent.SUBSTITUTION_APPROVED
            if decision == "APPROVED"
            else PrescriptionEvent.SUBSTITUTION_REJECTED
        )
        await self._outbox.enqueue(
            event,
            {"prescriptionId": str(request.prescription_id), "substitutionId": str(request.id)},
            aggregate_id=request.prescription_id,
        )
        return request
