"""Prescriptions module error codes (spec section 22) mapped to HTTP status
codes, following the exact same pattern as
`app.modules.consultations.domain.exceptions.ConsultationError`.
"""

from __future__ import annotations

from app.core.exceptions import AppError, ErrorField

_REGISTRY: dict[str, tuple[int, str]] = {
    # 22.1 General
    "PRESCRIPTION_NOT_FOUND": (404, "The prescription was not found."),
    "PRESCRIPTION_ACCESS_DENIED": (403, "You do not have access to this prescription."),
    "PRESCRIPTION_STATE_INVALID": (409, "This action is not allowed in the prescription's current state."),
    "PRESCRIPTION_VERSION_CONFLICT": (409, "The prescription was modified elsewhere. Please refresh and try again."),
    "PRESCRIPTION_IDEMPOTENCY_KEY_REUSED": (
        409,
        "This idempotency key was already used with a different request body.",
    ),
    "PRESCRIPTION_DEPENDENCY_UNAVAILABLE": (503, "A required dependency is currently unavailable."),
    # 22.2 Draft and item
    "PRESCRIPTION_DRAFT_ALREADY_EXISTS": (409, "A draft already exists for this idempotency key."),
    "PRESCRIPTION_NOT_EDITABLE": (409, "This prescription can no longer be edited."),
    "PRESCRIPTION_ITEM_NOT_FOUND": (404, "The prescription item was not found."),
    "PRESCRIPTION_ITEM_REQUIRED": (422, "At least one active item is required."),
    "PRESCRIPTION_ITEM_DUPLICATE": (422, "A duplicate item was found in this draft."),
    "PRESCRIPTION_ITEM_INVALID": (422, "The prescription item is not valid."),
    "PRESCRIPTION_DOSAGE_INVALID": (422, "The dosage is not valid."),
    "PRESCRIPTION_FREQUENCY_REQUIRED": (422, "A structured or free-text frequency is required."),
    "PRESCRIPTION_DURATION_INVALID": (422, "The duration is not valid."),
    "PRESCRIPTION_QUANTITY_INVALID": (422, "The quantity is not valid."),
    "PRESCRIPTION_REFILL_RULE_INVALID": (422, "The refill/repeat rule is not valid."),
    "PRESCRIPTION_SUBSTITUTION_RULE_INVALID": (422, "The substitution rule is not valid."),
    # 22.3 Patient, encounter, and prescriber
    "PRESCRIPTION_PATIENT_NOT_FOUND": (404, "The patient could not be found."),
    "PRESCRIPTION_PATIENT_INACTIVE": (422, "The patient account is not active."),
    "PRESCRIPTION_PATIENT_MISMATCH": (422, "The patient does not match the referenced encounter."),
    "PRESCRIPTION_DEPENDANT_AUTHORITY_INVALID": (403, "Guardian/dependant authority could not be validated."),
    "PRESCRIPTION_CONSENT_REQUIRED": (409, "Required consent has not been granted."),
    "PRESCRIPTION_CONSULTATION_NOT_FOUND": (404, "The referenced consultation was not found."),
    "PRESCRIPTION_ENCOUNTER_NOT_ELIGIBLE": (422, "The encounter is not eligible for prescribing."),
    "PRESCRIPTION_CLINICAL_RELATIONSHIP_INVALID": (403, "No valid prescriber-patient clinical relationship exists."),
    "PRESCRIPTION_PRESCRIBER_NOT_FOUND": (404, "No provider profile exists for this account."),
    "PRESCRIPTION_PRESCRIBER_NOT_ACTIVE": (403, "The prescriber's provider profile is not active."),
    "PRESCRIPTION_PRESCRIBER_NOT_AUTHORISED": (403, "The prescriber is not authorised to prescribe."),
    "PRESCRIPTION_PRESCRIBER_SCOPE_RESTRICTED": (
        403,
        "This provider type may not prescribe the selected medication class.",
    ),
    "PRESCRIPTION_MFA_REQUIRED": (401, "Multi-factor authentication is required for this action."),
    # 22.4 Catalogue and safety
    "PRESCRIPTION_MEDICATION_NOT_FOUND": (404, "The medication could not be found in the catalogue."),
    "PRESCRIPTION_MEDICATION_INACTIVE": (422, "The medication is not active in the catalogue."),
    "PRESCRIPTION_MEDICATION_RECALLED": (422, "The medication has been recalled."),
    "PRESCRIPTION_MEDICATION_NOT_PRESCRIBABLE": (422, "The medication is not prescribable."),
    "PRESCRIPTION_MEDICATION_ROUTE_INVALID": (422, "The route is not valid for this medication."),
    "PRESCRIPTION_CLINICAL_CONTEXT_INCOMPLETE": (
        422,
        "The patient's clinical safety context could not be fully retrieved.",
    ),
    "PRESCRIPTION_VALIDATION_FAILED": (422, "The prescription cannot be issued until blocking findings are resolved."),
    "PRESCRIPTION_VALIDATION_STALE": (409, "The validation result is stale and must be re-run."),
    "PRESCRIPTION_SAFETY_FINDING_NOT_FOUND": (404, "The safety finding was not found."),
    "PRESCRIPTION_SAFETY_ACKNOWLEDGEMENT_REQUIRED": (422, "One or more findings require prescriber acknowledgement."),
    "PRESCRIPTION_SAFETY_OVERRIDE_NOT_ALLOWED": (422, "This finding may not be overridden."),
    "PRESCRIPTION_SAFETY_OVERRIDE_AUTHORITY_REQUIRED": (403, "You do not have authority to override this finding."),
    "PRESCRIPTION_HARD_STOP_FINDING": (422, "A hard-stop safety finding blocks this prescription."),
    "PRESCRIPTION_CONTROLLED_MEDICATION_NOT_SUPPORTED": (
        422,
        "Controlled medicines are not supported in this jurisdiction yet.",
    ),
    # 22.5 Issue and signature
    "PRESCRIPTION_ALREADY_ISSUED": (409, "This prescription has already been issued."),
    "PRESCRIPTION_ISSUE_IN_PROGRESS": (409, "An issue attempt is already in progress for this prescription."),
    "PRESCRIPTION_ISSUE_PRECONDITION_FAILED": (409, "A precondition for issuing this prescription was not met."),
    "PRESCRIPTION_SIGNATURE_FAILED": (502, "The prescription signature could not be created."),
    "PRESCRIPTION_SIGNATURE_INVALID": (422, "The prescription signature is not valid."),
    "PRESCRIPTION_SIGNING_KEY_UNAVAILABLE": (503, "The signing key is currently unavailable."),
    "PRESCRIPTION_CANONICAL_HASH_MISMATCH": (409, "The canonical payload hash does not match."),
    "PRESCRIPTION_DOCUMENT_NOT_AVAILABLE": (404, "The prescription document is not yet available."),
    # 22.6 Amendment, cancellation, and expiry
    "PRESCRIPTION_AMENDMENT_NOT_ALLOWED": (409, "This prescription cannot be amended."),
    "PRESCRIPTION_RENEWAL_NOT_ALLOWED": (409, "This prescription cannot be renewed."),
    "PRESCRIPTION_ALREADY_SUPERSEDED": (409, "This prescription has already been superseded."),
    "PRESCRIPTION_CANCELLATION_NOT_ALLOWED": (409, "This prescription cannot be cancelled."),
    "PRESCRIPTION_ALREADY_CANCELLED": (409, "This prescription has already been cancelled."),
    "PRESCRIPTION_EXPIRED": (409, "This prescription has expired."),
    "PRESCRIPTION_VOID_NOT_ALLOWED": (403, "This prescription cannot be voided."),
    # 22.7 Pharmacy access and review
    "PRESCRIPTION_ACCESS_GRANT_NOT_FOUND": (404, "The access grant was not found."),
    "PRESCRIPTION_ACCESS_GRANT_EXPIRED": (410, "This access grant has expired."),
    "PRESCRIPTION_ACCESS_GRANT_REVOKED": (403, "This access grant has been revoked."),
    "PRESCRIPTION_VERIFICATION_TOKEN_INVALID": (401, "The prescription could not be verified."),
    "PRESCRIPTION_VERIFICATION_RATE_LIMITED": (429, "Too many verification attempts. Please try again later."),
    "PRESCRIPTION_PHARMACY_NOT_ACTIVE": (422, "The pharmacy is not active."),
    "PRESCRIPTION_PHARMACY_BRANCH_NOT_ACTIVE": (422, "The pharmacy branch is not active."),
    "PRESCRIPTION_PHARMACIST_NOT_AUTHORISED": (403, "This pharmacist is not authorised for this pharmacy/branch."),
    "PRESCRIPTION_PHARMACY_REVIEW_NOT_FOUND": (404, "The pharmacy review was not found."),
    "PRESCRIPTION_PHARMACY_REVIEW_STATE_INVALID": (409, "This action is not allowed in the review's current state."),
    "PRESCRIPTION_CLARIFICATION_NOT_FOUND": (404, "The clarification case was not found."),
    "PRESCRIPTION_CLARIFICATION_REQUIRED": (409, "A clarification is required before this action can proceed."),
    # 22.8 Substitution and dispensing
    "PRESCRIPTION_SUBSTITUTION_NOT_ALLOWED": (422, "Substitution is not allowed for this item."),
    "PRESCRIPTION_SUBSTITUTION_NOT_EQUIVALENT": (422, "The proposed medication is not an approved equivalent."),
    "PRESCRIPTION_SUBSTITUTION_APPROVAL_REQUIRED": (409, "This substitution requires approval before it can be used."),
    "PRESCRIPTION_SUBSTITUTION_NOT_FOUND": (404, "The substitution request was not found."),
    "PRESCRIPTION_DISPENSING_BLOCKED": (409, "Dispensing is currently blocked for this prescription."),
    "PRESCRIPTION_DISPENSE_CLAIM_NOT_FOUND": (404, "The dispense claim was not found."),
    "PRESCRIPTION_DISPENSE_CLAIM_EXPIRED": (410, "This dispense claim has expired."),
    "PRESCRIPTION_DISPENSE_CLAIM_ALREADY_CONSUMED": (409, "This dispense claim has already been consumed."),
    "PRESCRIPTION_DISPENSE_CLAIM_OWNERSHIP_INVALID": (403, "This dispense claim does not belong to your pharmacy."),
    "PRESCRIPTION_INSUFFICIENT_AVAILABLE_QUANTITY": (409, "The requested quantity exceeds what remains available."),
    "PRESCRIPTION_INSUFFICIENT_AVAILABLE_FILLS": (409, "No further dispensing occasions remain available."),
    "PRESCRIPTION_QUANTITY_UNIT_MISMATCH": (422, "The requested quantity unit does not match the authorised unit."),
    "PRESCRIPTION_DISPENSATION_ALREADY_RECORDED": (409, "This dispensation has already been recorded."),
    "PRESCRIPTION_DISPENSATION_INVALID": (422, "The dispensation is not valid."),
    "PRESCRIPTION_DISPENSATION_REVERSAL_NOT_ALLOWED": (403, "This dispensation reversal is not allowed."),
    "PRESCRIPTION_DISPENSATION_REVERSAL_EXCEEDS_ORIGINAL": (
        409,
        "The reversal quantity exceeds what was originally dispensed.",
    ),
}


class PrescriptionError(AppError):
    @classmethod
    def for_code(
        cls,
        code: str,
        message: str | None = None,
        *,
        fields: list[ErrorField] | None = None,
        details: dict | None = None,
    ) -> PrescriptionError:
        status_code, default_message = _REGISTRY.get(code, (400, "The request could not be completed."))
        return cls(
            code=code, message=message or default_message, status_code=status_code, fields=fields, details=details
        )
