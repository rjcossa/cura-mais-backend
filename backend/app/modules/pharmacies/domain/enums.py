"""Enum value sets for the Pharmacies module (spec sections 6.3, 7, 9.1,
18.1). Plain `StrEnum` classes, same convention as every other module's
`domain/enums.py` — values are transcribed directly from the spec's CHECK
constraints (section 22) so the Python-side and database-side
vocabularies never drift apart.
"""

from __future__ import annotations

from enum import StrEnum


class PharmacyVerificationStatus(StrEnum):
    """Spec 7.1."""

    PENDING = "PENDING"
    VERIFIED = "VERIFIED"
    CONDITIONALLY_VERIFIED = "CONDITIONALLY_VERIFIED"
    REJECTED = "REJECTED"
    SUSPENDED = "SUSPENDED"
    EXPIRED = "EXPIRED"
    REVOKED = "REVOKED"


class PharmacyOperationalStatus(StrEnum):
    """Spec 7.2."""

    DRAFT = "DRAFT"
    INACTIVE = "INACTIVE"
    ACTIVE = "ACTIVE"
    SUSPENDED = "SUSPENDED"
    DEACTIVATED = "DEACTIVATED"
    ARCHIVED = "ARCHIVED"


class MarketplaceStatus(StrEnum):
    """Spec 7.3 (pharmacy) / 7.4 (branch, shares the same vocabulary)."""

    UNPUBLISHED = "UNPUBLISHED"
    PUBLISHED = "PUBLISHED"
    HIDDEN = "HIDDEN"
    REMOVED = "REMOVED"


class BranchStatus(StrEnum):
    """Spec 7.4."""

    DRAFT = "DRAFT"
    ACTIVE = "ACTIVE"
    TEMPORARILY_CLOSED = "TEMPORARILY_CLOSED"
    SUSPENDED = "SUSPENDED"
    DEACTIVATED = "DEACTIVATED"
    ARCHIVED = "ARCHIVED"


class StaffAssignmentRole(StrEnum):
    """Spec 6.3."""

    PHARMACY_OWNER = "PHARMACY_OWNER"
    PHARMACY_ADMIN = "PHARMACY_ADMIN"
    BRANCH_MANAGER = "BRANCH_MANAGER"
    PHARMACIST = "PHARMACIST"
    INVENTORY_MANAGER = "INVENTORY_MANAGER"
    ORDER_FULFILMENT_AGENT = "ORDER_FULFILMENT_AGENT"
    CUSTOMER_SUPPORT = "CUSTOMER_SUPPORT"
    FINANCE_VIEWER = "FINANCE_VIEWER"


class StaffAssignmentStatus(StrEnum):
    """Spec 7.5."""

    PENDING = "PENDING"
    ACTIVE = "ACTIVE"
    SUSPENDED = "SUSPENDED"
    ENDED = "ENDED"
    REVOKED = "REVOKED"


class PrescriptionClassification(StrEnum):
    """Spec 9.1 — resolved from the Medication Catalogue, never set freely
    by a pharmacy (spec 2.4)."""

    OTC = "OTC"
    PRESCRIPTION_ONLY = "PRESCRIPTION_ONLY"
    PHARMACIST_ONLY = "PHARMACIST_ONLY"
    CONTROLLED = "CONTROLLED"
    NOT_FOR_MARKETPLACE = "NOT_FOR_MARKETPLACE"


class ListingStatus(StrEnum):
    """Spec 7.6."""

    DRAFT = "DRAFT"
    PENDING_REVIEW = "PENDING_REVIEW"
    ACTIVE = "ACTIVE"
    INACTIVE = "INACTIVE"
    SUSPENDED = "SUSPENDED"
    RECALLED = "RECALLED"
    ARCHIVED = "ARCHIVED"


class ListingModerationStatus(StrEnum):
    """Spec 7.7."""

    NOT_REQUIRED = "NOT_REQUIRED"
    PENDING = "PENDING"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    CHANGES_REQUIRED = "CHANGES_REQUIRED"


class InventoryBatchStatus(StrEnum):
    """Spec 7.8."""

    AVAILABLE = "AVAILABLE"
    QUARANTINED = "QUARANTINED"
    RECALLED = "RECALLED"
    EXPIRED = "EXPIRED"
    DEPLETED = "DEPLETED"
    DISPOSED = "DISPOSED"


class InventoryMovementType(StrEnum):
    """Spec 6.8."""

    RECEIPT = "RECEIPT"
    SALE = "SALE"
    RETURN_TO_STOCK = "RETURN_TO_STOCK"
    CUSTOMER_RETURN_QUARANTINE = "CUSTOMER_RETURN_QUARANTINE"
    ADJUSTMENT_IN = "ADJUSTMENT_IN"
    ADJUSTMENT_OUT = "ADJUSTMENT_OUT"
    TRANSFER_IN = "TRANSFER_IN"
    TRANSFER_OUT = "TRANSFER_OUT"
    RESERVATION = "RESERVATION"
    RESERVATION_RELEASE = "RESERVATION_RELEASE"
    QUARANTINE = "QUARANTINE"
    QUARANTINE_RELEASE = "QUARANTINE_RELEASE"
    EXPIRY = "EXPIRY"
    RECALL = "RECALL"
    DAMAGE = "DAMAGE"
    DISPOSAL = "DISPOSAL"
    RECONCILIATION = "RECONCILIATION"


class InventoryReservationStatus(StrEnum):
    """Spec 7.9."""

    ACTIVE = "ACTIVE"
    PARTIALLY_CONSUMED = "PARTIALLY_CONSUMED"
    CONSUMED = "CONSUMED"
    RELEASED = "RELEASED"
    EXPIRED = "EXPIRED"
    CANCELLED = "CANCELLED"
    INVALIDATED = "INVALIDATED"


class ImportType(StrEnum):
    LISTINGS = "LISTINGS"
    PRICES = "PRICES"
    STOCK = "STOCK"
    LISTING_PRICE_AND_STOCK = "LISTING_PRICE_AND_STOCK"


class ImportMode(StrEnum):
    VALIDATE_ONLY = "VALIDATE_ONLY"
    UPSERT = "UPSERT"


class ImportJobStatus(StrEnum):
    PENDING_UPLOAD = "PENDING_UPLOAD"
    UPLOADED = "UPLOADED"
    SCANNING = "SCANNING"
    QUEUED = "QUEUED"
    VALIDATING = "VALIDATING"
    VALIDATED = "VALIDATED"
    COMMITTING = "COMMITTING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


class ImportRowStatus(StrEnum):
    PENDING = "PENDING"
    VALID = "VALID"
    VALID_WITH_WARNINGS = "VALID_WITH_WARNINGS"
    INVALID = "INVALID"
    COMMITTED = "COMMITTED"
    SKIPPED = "SKIPPED"


class CartStatus(StrEnum):
    """Spec 7.10."""

    ACTIVE = "ACTIVE"
    CHECKOUT_IN_PROGRESS = "CHECKOUT_IN_PROGRESS"
    CONVERTED = "CONVERTED"
    EXPIRED = "EXPIRED"
    ABANDONED = "ABANDONED"


class FulfilmentMode(StrEnum):
    COLLECTION = "COLLECTION"
    DELIVERY = "DELIVERY"


class OrderType(StrEnum):
    """Spec 7.11."""

    OTC = "OTC"
    PRESCRIPTION_ONLY = "PRESCRIPTION_ONLY"
    MIXED = "MIXED"


class OrderStatus(StrEnum):
    """Spec 7.12."""

    CREATED = "CREATED"
    PENDING_PRESCRIPTION_REVIEW = "PENDING_PRESCRIPTION_REVIEW"
    CLARIFICATION_REQUIRED = "CLARIFICATION_REQUIRED"
    PENDING_PAYMENT = "PENDING_PAYMENT"
    PAYMENT_PROCESSING = "PAYMENT_PROCESSING"
    CONFIRMED = "CONFIRMED"
    PROCESSING = "PROCESSING"
    COMPLETED = "COMPLETED"
    CANCELLED = "CANCELLED"
    EXPIRED = "EXPIRED"
    REJECTED = "REJECTED"


# Order statuses for which a live inventory reservation / payment /
# prescription claim may still exist — used to scope "still open" queries
# (spec 22.14's `ix_pharmacy_orders_reservation_expiry` partial index).
OPEN_ORDER_STATUSES: frozenset[str] = frozenset(
    {
        OrderStatus.CREATED.value,
        OrderStatus.PENDING_PRESCRIPTION_REVIEW.value,
        OrderStatus.CLARIFICATION_REQUIRED.value,
        OrderStatus.PENDING_PAYMENT.value,
        OrderStatus.PAYMENT_PROCESSING.value,
    }
)


class PrescriptionCoordinationStatus(StrEnum):
    """Spec 7.13."""

    NOT_REQUIRED = "NOT_REQUIRED"
    REQUIRED = "REQUIRED"
    SUBMITTED = "SUBMITTED"
    UNDER_REVIEW = "UNDER_REVIEW"
    CLARIFICATION_REQUIRED = "CLARIFICATION_REQUIRED"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    CLAIMED = "CLAIMED"
    DISPENSED = "DISPENSED"
    RELEASED = "RELEASED"


class OrderPaymentStatus(StrEnum):
    """Spec 7.14."""

    NOT_REQUIRED = "NOT_REQUIRED"
    PENDING = "PENDING"
    AUTHORISED = "AUTHORISED"
    PAID = "PAID"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"
    REFUND_PENDING = "REFUND_PENDING"
    PARTIALLY_REFUNDED = "PARTIALLY_REFUNDED"
    REFUNDED = "REFUNDED"


class FulfilmentStatus(StrEnum):
    """Spec 7.15."""

    NOT_STARTED = "NOT_STARTED"
    PICKING = "PICKING"
    PACKED = "PACKED"
    READY_FOR_COLLECTION = "READY_FOR_COLLECTION"
    READY_FOR_DISPATCH = "READY_FOR_DISPATCH"
    DISPATCHED = "DISPATCHED"
    PARTIALLY_FULFILLED = "PARTIALLY_FULFILLED"
    COLLECTED = "COLLECTED"
    DELIVERED = "DELIVERED"
    FAILED = "FAILED"
    RETURNED = "RETURNED"
    CANCELLED = "CANCELLED"


class FulfilmentItemStatus(StrEnum):
    PENDING = "PENDING"
    PICKED = "PICKED"
    PACKED = "PACKED"
    HANDED_OVER = "HANDED_OVER"
    UNAVAILABLE = "UNAVAILABLE"
    CANCELLED = "CANCELLED"
    RETURNED = "RETURNED"
    QUARANTINED = "QUARANTINED"


class SubstitutionStatus(StrEnum):
    PROPOSED = "PROPOSED"
    PENDING_APPROVAL = "PENDING_APPROVAL"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    APPLIED = "APPLIED"


class OrderPrescriptionSourceType(StrEnum):
    PLATFORM_E_PRESCRIPTION = "PLATFORM_E_PRESCRIPTION"
    EXTERNAL_PRESCRIPTION = "EXTERNAL_PRESCRIPTION"


class ExternalPrescriptionProcessingStatus(StrEnum):
    PENDING_UPLOAD = "PENDING_UPLOAD"
    UPLOADED = "UPLOADED"
    SCANNING = "SCANNING"
    AVAILABLE = "AVAILABLE"
    REJECTED = "REJECTED"


class ExternalPrescriptionReviewStatus(StrEnum):
    NOT_STARTED = "NOT_STARTED"
    PENDING = "PENDING"
    IN_REVIEW = "IN_REVIEW"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    CLARIFICATION_REQUIRED = "CLARIFICATION_REQUIRED"
    EXPIRED = "EXPIRED"


class OrderPaymentReferenceType(StrEnum):
    PAYMENT = "PAYMENT"
    ADDITIONAL_PAYMENT = "ADDITIONAL_PAYMENT"
    REFUND = "REFUND"
    PARTIAL_REFUND = "PARTIAL_REFUND"


class OrderPaymentReferenceStatus(StrEnum):
    PENDING = "PENDING"
    AUTHORISED = "AUTHORISED"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"
    REFUNDED = "REFUNDED"


class StatusHistoryDimension(StrEnum):
    ORDER_STATUS = "ORDER_STATUS"
    PRESCRIPTION_STATUS = "PRESCRIPTION_STATUS"
    PAYMENT_STATUS = "PAYMENT_STATUS"
    FULFILMENT_STATUS = "FULFILMENT_STATUS"


class StatusHistoryActorType(StrEnum):
    CUSTOMER = "CUSTOMER"
    PHARMACIST = "PHARMACIST"
    PHARMACY_STAFF = "PHARMACY_STAFF"
    BACK_OFFICE = "BACK_OFFICE"
    SYSTEM = "SYSTEM"
    PAYMENT_PROVIDER = "PAYMENT_PROVIDER"
    DELIVERY_PROVIDER = "DELIVERY_PROVIDER"


class CancellerType(StrEnum):
    CUSTOMER = "CUSTOMER"
    PHARMACY = "PHARMACY"
    BACK_OFFICE = "BACK_OFFICE"
    SYSTEM = "SYSTEM"


class CompensationStatus(StrEnum):
    NOT_REQUIRED = "NOT_REQUIRED"
    PENDING = "PENDING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
