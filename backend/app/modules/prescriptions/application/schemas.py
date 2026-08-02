"""Pydantic request/response schemas for the Prescriptions module API
(spec sections 11-13, 24). CamelCase over the wire via `CamelModel`, same
convention as every other module.
"""

from __future__ import annotations

import datetime
import uuid

from app.core.schema_base import CamelModel

# --- Prescriber: draft & items ---------------------------------------------


class CreatePrescriptionDraftRequest(CamelModel):
    patient_id: uuid.UUID
    dependant_id: uuid.UUID | None = None
    consultation_id: uuid.UUID | None = None
    encounter_id: uuid.UUID | None = None
    appointment_id: uuid.UUID | None = None
    prescription_type: str = "STANDARD"
    intent: str = "ORIGINAL_ORDER"
    jurisdiction_country_code: str


class PrescriptionCreatedOut(CamelModel):
    id: uuid.UUID
    status: str
    fulfilment_status: str
    version: int
    created_at: datetime.datetime


class UpdatePrescriptionDraftRequest(CamelModel):
    valid_from: datetime.datetime | None = None
    expires_at: datetime.datetime | None = None
    clinical_indication_code: str | None = None
    clinical_indication_text: str | None = None
    notes_to_pharmacist: str | None = None
    version: int


class TimingInstructionsIn(CamelModel):
    times_of_day: list[str] | None = None
    relation_to_meal: str | None = None


class AddPrescriptionItemRequest(CamelModel):
    medication_catalogue_item_id: uuid.UUID
    route_code: str
    dose_value: float | None = None
    dose_unit_code: str | None = None
    frequency_code: str | None = None
    frequency_text: str | None = None
    timing_instructions: dict | None = None
    duration_days: int | None = None
    start_date: datetime.date | None = None
    authorised_quantity: float
    quantity_unit_code: str
    authorised_fills: int = 1
    minimum_refill_interval_days: int | None = None
    as_needed: bool = False
    maximum_daily_dose: float | None = None
    maximum_daily_dose_unit_code: str | None = None
    substitution_allowed: bool = True
    patient_directions: str
    pharmacist_instructions: str | None = None
    version: int


class UpdatePrescriptionItemRequest(CamelModel):
    route_code: str | None = None
    dose_value: float | None = None
    dose_unit_code: str | None = None
    frequency_code: str | None = None
    frequency_text: str | None = None
    timing_instructions: dict | None = None
    duration_days: int | None = None
    start_date: datetime.date | None = None
    authorised_quantity: float | None = None
    quantity_unit_code: str | None = None
    authorised_fills: int | None = None
    minimum_refill_interval_days: int | None = None
    as_needed: bool | None = None
    maximum_daily_dose: float | None = None
    maximum_daily_dose_unit_code: str | None = None
    substitution_allowed: bool | None = None
    patient_directions: str | None = None
    pharmacist_instructions: str | None = None
    version: int


class PrescriptionItemOut(CamelModel):
    id: uuid.UUID
    sequence_number: int
    medication_catalogue_item_id: uuid.UUID
    medication_snapshot: dict
    route_code: str
    dose_value: float | None
    dose_unit_code: str | None
    frequency_code: str | None
    frequency_text: str | None
    timing_instructions: dict | None
    duration_days: int | None
    start_date: datetime.date | None
    end_date: datetime.date | None
    authorised_quantity: float
    quantity_unit_code: str
    authorised_fills: int
    minimum_refill_interval_days: int | None
    as_needed: bool
    maximum_daily_dose: float | None
    maximum_daily_dose_unit_code: str | None
    substitution_allowed: bool
    patient_directions: str
    pharmacist_instructions: str | None
    item_status: str
    version: int


class PrescriptionOut(CamelModel):
    id: uuid.UUID
    prescription_number: str | None
    root_prescription_id: uuid.UUID
    supersedes_prescription_id: uuid.UUID | None
    patient_id: uuid.UUID
    dependant_id: uuid.UUID | None
    prescriber_provider_id: uuid.UUID
    consultation_id: uuid.UUID | None
    encounter_id: uuid.UUID | None
    appointment_id: uuid.UUID | None
    jurisdiction_country_code: str
    prescription_type: str
    intent: str
    clinical_status: str
    fulfilment_status: str
    valid_from: datetime.datetime | None
    expires_at: datetime.datetime | None
    issued_at: datetime.datetime | None
    clinical_indication_code: str | None
    clinical_indication_text: str | None
    notes_to_pharmacist: str | None
    verification_code_masked: str | None
    items: list[PrescriptionItemOut]
    version: int
    created_at: datetime.datetime
    updated_at: datetime.datetime


class PrescriptionSummaryOut(CamelModel):
    id: uuid.UUID
    prescription_number: str | None
    clinical_status: str
    fulfilment_status: str
    patient_id: uuid.UUID
    prescriber_provider_id: uuid.UUID
    created_at: datetime.datetime
    issued_at: datetime.datetime | None


class PagedPrescriptionsOut(CamelModel):
    content: list[dict]
    page: int
    size: int
    total_elements: int
    total_pages: int


# --- Validation and safety findings -----------------------------------------


class ValidateDraftRequest(CamelModel):
    validation_scope: str = "FULL"
    expected_version: int


class ValidationFindingOut(CamelModel):
    id: uuid.UUID
    category: str
    severity: str
    code: str
    message: str
    item_ids: list[uuid.UUID]
    override_allowed: bool
    acknowledgement_allowed: bool


class ValidationRunOut(CamelModel):
    validation_run_id: uuid.UUID
    result: str
    prescription_version: int
    valid_until: datetime.datetime | None
    findings: list[ValidationFindingOut]


class AcknowledgeFindingRequest(CamelModel):
    action: str
    reason_code: str
    clinical_rationale: str
    prescription_version: int


class SafetyAcknowledgementOut(CamelModel):
    id: uuid.UUID
    finding_id: uuid.UUID
    action: str
    reason_code: str
    created_at: datetime.datetime


# --- Issuance ----------------------------------------------------------------


class IssuePrescriptionRequest(CamelModel):
    expected_version: int
    confirm_patient_identity: bool
    confirm_clinical_accuracy: bool
    signature_method: str = "PLATFORM_ELECTRONIC_SIGNATURE"


class IssuePrescriptionOut(CamelModel):
    id: uuid.UUID
    prescription_number: str
    status: str
    fulfilment_status: str
    issued_at: datetime.datetime
    expires_at: datetime.datetime | None
    verification_code: str
    document_status: str


class AmendPrescriptionRequest(CamelModel):
    reason_code: str
    clinical_rationale: str
    copy_unfulfilled_items: bool = True


class DispensedItemSummaryOut(CamelModel):
    prescription_item_id: uuid.UUID
    dispensed_quantity: float
    quantity_unit_code: str


class AmendPrescriptionOut(CamelModel):
    id: uuid.UUID
    status: str
    version: int
    prior_dispensed_items: list[DispensedItemSummaryOut]


class RenewPrescriptionRequest(CamelModel):
    consultation_id: uuid.UUID | None = None
    encounter_id: uuid.UUID | None = None
    reason_code: str


class CancelPrescriptionRequest(CamelModel):
    reason_code: str
    clinical_rationale: str
    expected_version: int


class LineageEntryOut(CamelModel):
    id: uuid.UUID
    prescription_number: str | None
    clinical_status: str
    created_at: datetime.datetime
    issued_at: datetime.datetime | None


class PrescriptionLineageOut(CamelModel):
    root_prescription_id: uuid.UUID
    versions: list[LineageEntryOut]


# --- Patient -----------------------------------------------------------------


class PatientPrescriptionItemOut(CamelModel):
    id: uuid.UUID
    medication_snapshot: dict
    route_code: str
    frequency_code: str | None
    frequency_text: str | None
    duration_days: int | None
    authorised_quantity: float
    quantity_unit_code: str
    available_quantity: float | None
    substitution_allowed: bool
    patient_directions: str
    item_status: str


class PatientPrescriptionOut(CamelModel):
    id: uuid.UUID
    prescription_number: str | None
    clinical_status: str
    fulfilment_status: str
    issued_at: datetime.datetime | None
    expires_at: datetime.datetime | None
    prescriber: dict
    items: list[PatientPrescriptionItemOut]
    document_available: bool


class DocumentStatusOut(CamelModel):
    document_id: uuid.UUID | None
    generation_status: str
    generated_at: datetime.datetime | None


class GrantAccessRequest(CamelModel):
    pharmacy_id: uuid.UUID
    pharmacy_branch_id: uuid.UUID | None = None
    purpose: str = "DISPENSING"
    expires_at: datetime.datetime


class GrantAccessOut(CamelModel):
    id: uuid.UUID
    verification_token: str
    expires_at: datetime.datetime


class AccessGrantOut(CamelModel):
    id: uuid.UUID
    pharmacy_id: uuid.UUID
    pharmacy_branch_id: uuid.UUID | None
    purpose: str
    status: str
    expires_at: datetime.datetime
    created_at: datetime.datetime


class SubstitutionDecisionRequest(CamelModel):
    decision: str
    comments: str | None = None


class SubstitutionOut(CamelModel):
    id: uuid.UUID
    prescription_item_id: uuid.UUID
    proposed_medication_snapshot: dict
    reason_code: str
    status: str
    patient_decision: str | None
    prescriber_decision: str | None


# --- Pharmacy ------------------------------------------------------------


class VerifyPrescriptionRequest(CamelModel):
    prescription_number: str
    verification_token: str
    pharmacy_id: uuid.UUID
    pharmacy_branch_id: uuid.UUID
    purpose: str = "DISPENSING"


class VerifiedItemOut(CamelModel):
    item_id: uuid.UUID
    medication: dict
    authorised_quantity: float
    available_quantity: float
    quantity_unit_code: str
    substitution_allowed: bool


class VerifyPrescriptionOut(CamelModel):
    prescription_id: uuid.UUID
    signature_valid: bool
    status: str
    expires_at: datetime.datetime | None
    patient_match_required: bool
    fulfilment_status: str
    items: list[VerifiedItemOut]


class CreateReviewRequest(CamelModel):
    access_grant_id: uuid.UUID
    pharmacy_id: uuid.UUID
    pharmacy_branch_id: uuid.UUID
    patient_identity_confirmed: bool
    signature_confirmed: bool


class ReviewOut(CamelModel):
    id: uuid.UUID
    prescription_id: uuid.UUID
    status: str
    created_at: datetime.datetime


class ApproveReviewRequest(CamelModel):
    comments: str | None = None
    pharmacist_attestation: bool


class RejectReviewRequest(CamelModel):
    reason_code: str
    comments: str | None = None


class RequestClarificationRequest(CamelModel):
    pharmacy_review_id: uuid.UUID | None = None
    reason_code: str
    message: str
    target: str = "PRESCRIBER"


class ClarificationOut(CamelModel):
    id: uuid.UUID
    prescription_id: uuid.UUID
    status: str
    reason_code: str
    summary: str


class ResolveClarificationRequest(CamelModel):
    resolution_code: str
    resolution_summary: str


class ProposeSubstitutionRequest(CamelModel):
    pharmacy_review_id: uuid.UUID
    pharmacy_id: uuid.UUID
    pharmacy_branch_id: uuid.UUID
    proposed_medication_catalogue_item_id: uuid.UUID
    reason_code: str
    equivalence_basis: str
    comments: str | None = None


class PrescriberSubstitutionDecisionRequest(CamelModel):
    decision: str
    clinical_rationale: str


class ClaimItemIn(CamelModel):
    prescription_item_id: uuid.UUID
    quantity: float
    quantity_unit_code: str
    substitution_request_id: uuid.UUID | None = None


class CreateDispenseClaimRequest(CamelModel):
    review_id: uuid.UUID
    pharmacy_order_id: uuid.UUID | None = None
    pharmacy_id: uuid.UUID
    pharmacy_branch_id: uuid.UUID
    expires_in_seconds: int = 900
    items: list[ClaimItemIn]


class DispenseClaimOut(CamelModel):
    id: uuid.UUID
    prescription_id: uuid.UUID
    status: str
    expires_at: datetime.datetime


class DispensationItemIn(CamelModel):
    prescription_item_id: uuid.UUID
    dispensed_medication_catalogue_item_id: uuid.UUID
    quantity: float
    quantity_unit_code: str
    batch_number: str | None = None
    product_expiry_date: datetime.date | None = None
    substitution_request_id: uuid.UUID | None = None


class RecordDispensationRequest(CamelModel):
    dispense_claim_id: uuid.UUID
    pharmacy_order_id: uuid.UUID | None = None
    pharmacy_id: uuid.UUID
    pharmacy_branch_id: uuid.UUID
    fulfilment_mode: str
    dispensed_at: datetime.datetime
    pharmacist_attestation: bool
    items: list[DispensationItemIn]


class DispensationOut(CamelModel):
    id: uuid.UUID
    dispensation_number: str
    prescription_id: uuid.UUID
    fulfilment_mode: str
    dispensed_at: datetime.datetime


# --- Fulfilment history (spec 12.8 patient-facing, 13.10 pharmacy-facing) ---


class FulfilmentItemOut(CamelModel):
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


class FulfilmentDispensationItemOut(CamelModel):
    id: uuid.UUID
    prescription_item_id: uuid.UUID
    dispensed_medication_snapshot: dict
    dispensed_quantity: float
    quantity_unit_code: str
    reversed_quantity: float
    net_quantity: float
    batch_number: str | None
    substituted: bool


class FulfilmentDispensationOut(CamelModel):
    id: uuid.UUID
    dispensation_number: str
    pharmacy_id: uuid.UUID
    pharmacy_branch_id: uuid.UUID
    fulfilment_mode: str
    dispensed_at: datetime.datetime
    items: list[FulfilmentDispensationItemOut]


class FulfilmentHistoryOut(CamelModel):
    prescription_id: uuid.UUID
    prescription_number: str | None
    fulfilment_status: str
    items: list[FulfilmentItemOut]
    dispensations: list[FulfilmentDispensationOut]


class ReversalItemIn(CamelModel):
    dispensation_item_id: uuid.UUID
    reversal_quantity: float


class ReverseDispensationRequest(CamelModel):
    reason_code: str
    comments: str
    items: list[ReversalItemIn]


class ReversalOut(CamelModel):
    id: uuid.UUID
    dispensation_item_id: uuid.UUID
    reversal_quantity: float


# --- Back-office --------------------------------------------------------


class BlockDispensingRequest(CamelModel):
    reason_code: str
    comments: str | None = None


class UnblockDispensingRequest(CamelModel):
    reason_code: str
    comments: str | None = None


class VoidPrescriptionRequest(CamelModel):
    reason_code: str
    comments: str
    expected_version: int


class VerifyIntegrityOut(CamelModel):
    prescription_id: uuid.UUID
    canonical_hash_match: bool
    signature_valid: bool
    key_status: str


class BackOfficePrescriptionSummaryOut(CamelModel):
    id: uuid.UUID
    prescription_number: str | None
    clinical_status: str
    fulfilment_status: str
    patient_id_masked: str
    prescriber_provider_id: uuid.UUID
    created_at: datetime.datetime
    issued_at: datetime.datetime | None


# --- Medication recall ---------------------------------------------------


class ApplyRecallRequest(CamelModel):
    reason_code: str
    comments: str | None = None


class LiftRecallRequest(CamelModel):
    comments: str | None = None


class RecallResultOut(CamelModel):
    catalogue_item_id: uuid.UUID
    affected_prescription_ids: list[uuid.UUID]
    skipped_prescription_ids: list[uuid.UUID]
