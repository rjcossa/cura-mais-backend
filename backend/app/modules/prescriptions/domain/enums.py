"""Enum value sets for the Prescriptions module (spec sections 5-6).

Plain `str, Enum` classes transcribed directly from the spec's CHECK
constraints, same convention as every other module's `domain/enums.py`
(e.g. `app.modules.consultations.domain.enums`).
"""

from __future__ import annotations

from enum import Enum


class PrescriptionType(str, Enum):
    """Spec section 15.2 `prescription_type` check."""

    STANDARD = "STANDARD"
    REPEAT = "REPEAT"
    DISCHARGE = "DISCHARGE"
    EMERGENCY = "EMERGENCY"
    CONTROLLED = "CONTROLLED"
    COMPOUNDED = "COMPOUNDED"


# MVP default-prohibits controlled/specially-regulated medicines until
# country-specific requirements are implemented and approved (spec 8.9).
CONTROLLED_PRESCRIPTION_TYPES: frozenset[str] = frozenset({PrescriptionType.CONTROLLED.value})


class PrescriptionIntent(str, Enum):
    """Spec section 15.2 `intent` check."""

    ORIGINAL_ORDER = "ORIGINAL_ORDER"
    AMENDMENT = "AMENDMENT"
    RENEWAL = "RENEWAL"
    REPLACEMENT = "REPLACEMENT"


class ClinicalStatus(str, Enum):
    """Spec section 6.1. `DISCARDED` is not in the original spec list — it
    was added (migration f4c9c4edb6b0) as the only status a draft that
    never reached `ISSUED` can transition to when abandoned; see
    `DraftService.discard_draft`.
    """

    DRAFT = "DRAFT"
    PENDING_SIGNATURE = "PENDING_SIGNATURE"
    SIGNATURE_FAILED = "SIGNATURE_FAILED"
    DISCARDED = "DISCARDED"
    ISSUED = "ISSUED"
    CANCELLED = "CANCELLED"
    EXPIRED = "EXPIRED"
    SUPERSEDED = "SUPERSEDED"
    VOIDED = "VOIDED"


EDITABLE_CLINICAL_STATUSES: frozenset[str] = frozenset(
    {ClinicalStatus.DRAFT.value, ClinicalStatus.SIGNATURE_FAILED.value}
)
DISPENSABLE_CLINICAL_STATUSES: frozenset[str] = frozenset({ClinicalStatus.ISSUED.value})


class FulfilmentStatus(str, Enum):
    """Spec section 6.2."""

    NOT_DISPENSED = "NOT_DISPENSED"
    PARTIALLY_DISPENSED = "PARTIALLY_DISPENSED"
    FULLY_DISPENSED = "FULLY_DISPENSED"
    DISPENSING_BLOCKED = "DISPENSING_BLOCKED"


class ValidationResult(str, Enum):
    """Spec section 6.3."""

    PENDING = "PENDING"
    PASSED = "PASSED"
    PASSED_WITH_ACKNOWLEDGEMENTS = "PASSED_WITH_ACKNOWLEDGEMENTS"
    FAILED = "FAILED"
    ERROR = "ERROR"
    STALE = "STALE"


class ValidationScope(str, Enum):
    """Spec section 15.5 `validation_scope` check."""

    STRUCTURAL = "STRUCTURAL"
    CLINICAL_SAFETY = "CLINICAL_SAFETY"
    REGULATORY = "REGULATORY"
    FULL = "FULL"
    FINAL_ISSUE = "FINAL_ISSUE"


class FindingSeverity(str, Enum):
    """Spec section 6.4."""

    INFO = "INFO"
    WARNING = "WARNING"
    REQUIRES_ACKNOWLEDGEMENT = "REQUIRES_ACKNOWLEDGEMENT"
    OVERRIDE_REQUIRED = "OVERRIDE_REQUIRED"
    HARD_STOP = "HARD_STOP"


# Spec 8.7's severity -> "issue allowed?" policy table.
ISSUE_BLOCKING_SEVERITIES: frozenset[str] = frozenset({FindingSeverity.HARD_STOP.value})
ACTIONABLE_SEVERITIES: frozenset[str] = frozenset(
    {FindingSeverity.REQUIRES_ACKNOWLEDGEMENT.value, FindingSeverity.OVERRIDE_REQUIRED.value, FindingSeverity.HARD_STOP.value}
)


class FindingStatus(str, Enum):
    """Spec section 6.5."""

    OPEN = "OPEN"
    ACKNOWLEDGED = "ACKNOWLEDGED"
    OVERRIDDEN = "OVERRIDDEN"
    RESOLVED = "RESOLVED"
    NOT_APPLICABLE = "NOT_APPLICABLE"


class SafetyAcknowledgementAction(str, Enum):
    """Spec section 5.6 / 15.7 `action` check."""

    ACKNOWLEDGED = "ACKNOWLEDGED"
    OVERRIDDEN = "OVERRIDDEN"
    RESOLVED_BY_EDIT = "RESOLVED_BY_EDIT"
    NOT_APPLICABLE = "NOT_APPLICABLE"


class AccessGrantStatus(str, Enum):
    """Spec section 6.6."""

    ACTIVE = "ACTIVE"
    REVOKED = "REVOKED"
    EXPIRED = "EXPIRED"
    CONSUMED = "CONSUMED"


class AccessGrantPurpose(str, Enum):
    """Spec section 15.10 `purpose` check."""

    DISPENSING = "DISPENSING"
    PHARMACIST_REVIEW = "PHARMACIST_REVIEW"
    PRICE_QUOTE = "PRICE_QUOTE"


class PharmacyReviewStatus(str, Enum):
    """Spec section 5.9 / 6.x."""

    PENDING = "PENDING"
    IN_REVIEW = "IN_REVIEW"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    CLARIFICATION_REQUIRED = "CLARIFICATION_REQUIRED"
    EXPIRED = "EXPIRED"
    CANCELLED = "CANCELLED"


class ClarificationActorType(str, Enum):
    """Spec section 15.12 `opened_by_actor_type`/`target_actor_type` check."""

    PHARMACIST = "PHARMACIST"
    PRESCRIBER = "PRESCRIBER"
    PATIENT = "PATIENT"
    BACK_OFFICE = "BACK_OFFICE"


class ClarificationStatus(str, Enum):
    """Spec section 15.12 `status` check."""

    OPEN = "OPEN"
    AWAITING_PRESCRIBER = "AWAITING_PRESCRIBER"
    AWAITING_PATIENT = "AWAITING_PATIENT"
    RESPONDED = "RESPONDED"
    RESOLVED = "RESOLVED"
    CLOSED = "CLOSED"
    CANCELLED = "CANCELLED"


class SubstitutionDecision(str, Enum):
    """Spec section 15.13 `patient_decision`/`prescriber_decision` check."""

    APPROVED = "APPROVED"
    REJECTED = "REJECTED"


class SubstitutionStatus(str, Enum):
    """Spec section 6.8."""

    PROPOSED = "PROPOSED"
    PATIENT_APPROVAL_REQUIRED = "PATIENT_APPROVAL_REQUIRED"
    PRESCRIBER_APPROVAL_REQUIRED = "PRESCRIBER_APPROVAL_REQUIRED"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    WITHDRAWN = "WITHDRAWN"
    EXPIRED = "EXPIRED"


class DispenseClaimStatus(str, Enum):
    """Spec section 6.7."""

    ACTIVE = "ACTIVE"
    CONSUMED = "CONSUMED"
    RELEASED = "RELEASED"
    EXPIRED = "EXPIRED"
    CANCELLED = "CANCELLED"


class FulfilmentMode(str, Enum):
    """Spec section 15.16 `fulfilment_mode` check."""

    COLLECTION = "COLLECTION"
    DELIVERY = "DELIVERY"
    ADMINISTERED_ON_SITE = "ADMINISTERED_ON_SITE"


class DocumentGenerationStatus(str, Enum):
    """Spec section 15.9 `generation_status` check."""

    PENDING = "PENDING"
    PROCESSING = "PROCESSING"
    AVAILABLE = "AVAILABLE"
    FAILED = "FAILED"
    INVALIDATED = "INVALIDATED"


class DocumentType(str, Enum):
    """Spec section 15.9 `document_type` check."""

    PRESCRIPTION_PDF = "PRESCRIPTION_PDF"
    PATIENT_COPY = "PATIENT_COPY"
    PHARMACY_COPY = "PHARMACY_COPY"


class SignatureVerificationStatus(str, Enum):
    """Spec section 15.8 `verification_status` check."""

    VALID = "VALID"
    INVALID = "INVALID"
    KEY_REVOKED = "KEY_REVOKED"
    VERIFICATION_ERROR = "VERIFICATION_ERROR"


class ItemStatus(str, Enum):
    """Spec section 15.3 `item_status` check."""

    ACTIVE = "ACTIVE"
    DISCONTINUED = "DISCONTINUED"
    SUPERSEDED = "SUPERSEDED"


class StatusDimension(str, Enum):
    """Spec section 15.19 `status_dimension` check."""

    CLINICAL_STATUS = "CLINICAL_STATUS"
    FULFILMENT_STATUS = "FULFILMENT_STATUS"


class StatusActorType(str, Enum):
    """Spec section 15.19 `actor_type` check."""

    PRESCRIBER = "PRESCRIBER"
    PATIENT = "PATIENT"
    PHARMACIST = "PHARMACIST"
    BACK_OFFICE = "BACK_OFFICE"
    SYSTEM = "SYSTEM"


# --- Local business rules (not sourced from any real module yet) -----------
#
# Which Providers `provider_type` values may prescribe at all — the same
# "own local copy of a cross-module business rule, not an import of another
# module's domain.enums" boundary
# `app.modules.consultations.application.outcome_orchestration_service`
# already documents for its own `_PRESCRIBING_PROVIDER_TYPES` constant.
# Nutritionists are excluded per that same precedent.
PRESCRIBING_PROVIDER_TYPES: frozenset[str] = frozenset({"DOCTOR"})
