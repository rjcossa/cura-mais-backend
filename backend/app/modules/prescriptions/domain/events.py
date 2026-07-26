"""Domain events published by the Prescriptions module (spec section 16.1).

Same transactional-outbox pattern as every other module: written to this
module's own `prescription_event_outbox` table in the same transaction as
the business change, delivered by `app.core.outbox.OutboxDispatcher`
outside any request transaction.
"""

from __future__ import annotations


class PrescriptionEvent:
    DRAFT_CREATED = "PrescriptionDraftCreated"
    DRAFT_UPDATED = "PrescriptionDraftUpdated"
    DRAFT_DISCARDED = "PrescriptionDraftDiscarded"
    ITEM_ADDED = "PrescriptionItemAdded"
    ITEM_UPDATED = "PrescriptionItemUpdated"
    ITEM_REMOVED = "PrescriptionItemRemoved"

    VALIDATION_COMPLETED = "PrescriptionValidationCompleted"
    SAFETY_FINDING_ACKNOWLEDGED = "PrescriptionSafetyFindingAcknowledged"
    SAFETY_FINDING_OVERRIDDEN = "PrescriptionSafetyFindingOverridden"

    SIGNATURE_REQUESTED = "PrescriptionSignatureRequested"
    SIGNATURE_FAILED = "PrescriptionSignatureFailed"
    ISSUED = "PrescriptionIssued"
    DOCUMENT_REQUESTED = "PrescriptionDocumentRequested"
    DOCUMENT_AVAILABLE = "PrescriptionDocumentAvailable"

    AMENDMENT_STARTED = "PrescriptionAmendmentStarted"
    SUPERSEDED = "PrescriptionSuperseded"
    RENEWAL_STARTED = "PrescriptionRenewalStarted"
    CANCELLED = "PrescriptionCancelled"
    EXPIRED = "PrescriptionExpired"
    VOIDED = "PrescriptionVoided"

    DISPENSING_BLOCKED = "PrescriptionDispensingBlocked"
    DISPENSING_UNBLOCKED = "PrescriptionDispensingUnblocked"

    ACCESS_GRANTED = "PrescriptionAccessGranted"
    ACCESS_REVOKED = "PrescriptionAccessRevoked"
    VERIFIED_BY_PHARMACY = "PrescriptionVerifiedByPharmacy"

    PHARMACY_REVIEW_STARTED = "PrescriptionPharmacyReviewStarted"
    PHARMACY_REVIEW_APPROVED = "PrescriptionPharmacyReviewApproved"
    PHARMACY_REVIEW_REJECTED = "PrescriptionPharmacyReviewRejected"

    CLARIFICATION_REQUESTED = "PrescriptionClarificationRequested"
    CLARIFICATION_RESOLVED = "PrescriptionClarificationResolved"

    SUBSTITUTION_PROPOSED = "PrescriptionSubstitutionProposed"
    SUBSTITUTION_APPROVED = "PrescriptionSubstitutionApproved"
    SUBSTITUTION_REJECTED = "PrescriptionSubstitutionRejected"

    DISPENSE_CLAIM_CREATED = "PrescriptionDispenseClaimCreated"
    DISPENSE_CLAIM_RELEASED = "PrescriptionDispenseClaimReleased"
    DISPENSE_CLAIM_EXPIRED = "PrescriptionDispenseClaimExpired"

    DISPENSATION_RECORDED = "PrescriptionDispensationRecorded"
    DISPENSATION_REVERSED = "PrescriptionDispensationReversed"
    PARTIALLY_DISPENSED = "PrescriptionPartiallyDispensed"
    FULLY_DISPENSED = "PrescriptionFullyDispensed"


class PrescriptionNotification:
    """Template codes requested from the (future) Notification module —
    dispatched to the mocked adapters in `app/core/notifications.py`, same
    as every other module does today (spec section 21.9).
    """

    ISSUED = "PRESCRIPTION_ISSUED"
    DOCUMENT_AVAILABLE = "PRESCRIPTION_DOCUMENT_AVAILABLE"
    APPROACHING_EXPIRY = "PRESCRIPTION_APPROACHING_EXPIRY"
    CANCELLED = "PRESCRIPTION_CANCELLED"
    SUPERSEDED = "PRESCRIPTION_SUPERSEDED"
    ACCESS_GRANTED = "PRESCRIPTION_ACCESS_GRANTED"
    ACCESS_REVOKED = "PRESCRIPTION_ACCESS_REVOKED"
    CLARIFICATION_REQUESTED = "PRESCRIPTION_CLARIFICATION_REQUESTED"
    SUBSTITUTION_DECISION_REQUIRED = "PRESCRIPTION_SUBSTITUTION_DECISION_REQUIRED"
    DISPENSED = "PRESCRIPTION_DISPENSED"
    RECALL = "PRESCRIPTION_RECALL"
