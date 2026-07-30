"""Status and type vocabularies for the Orders module (spec sections 6-7).

The full spec vocabulary is listed up front for every dimension, even
dimensions this build doesn't yet transition through (inventory reservation,
prescription, payment capture, fulfilment, refund, settlement — see
ORDERS_MODULE_HANDOFF.md for what's deferred). Same rationale Pharmacies'
own `domain/enums.py` documents: it's cheap to declare the vocabulary now
and it keeps the database CHECK constraints spec-complete, even though
today's services only ever write a small subset of these values.
"""

from __future__ import annotations

from enum import Enum


class CheckoutSourceType(str, Enum):
    MARKETPLACE_CART = "MARKETPLACE_CART"
    DIRECT = "DIRECT"
    REORDER = "REORDER"


class CheckoutMode(str, Enum):
    BEST_EFFORT = "BEST_EFFORT"
    ALL_OR_NOTHING = "ALL_OR_NOTHING"


class CheckoutStatus(str, Enum):
    CREATED = "CREATED"
    VALIDATING = "VALIDATING"
    ACTION_REQUIRED = "ACTION_REQUIRED"
    READY = "READY"
    PROCESSING = "PROCESSING"
    COMPLETED = "COMPLETED"
    PARTIALLY_COMPLETED = "PARTIALLY_COMPLETED"
    FAILED = "FAILED"
    EXPIRED = "EXPIRED"
    CANCELLED = "CANCELLED"


class CheckoutItemStatus(str, Enum):
    PENDING = "PENDING"
    VALID = "VALID"
    ACTION_REQUIRED = "ACTION_REQUIRED"
    UNAVAILABLE = "UNAVAILABLE"
    INVALID = "INVALID"
    CONVERTED = "CONVERTED"


class FulfilmentMode(str, Enum):
    COLLECTION = "COLLECTION"
    DELIVERY = "DELIVERY"


class SellerType(str, Enum):
    PHARMACY_BRANCH = "PHARMACY_BRANCH"


class ParentOrderStatus(str, Enum):
    CREATED = "CREATED"
    ACTION_REQUIRED = "ACTION_REQUIRED"
    PARTIALLY_CONFIRMED = "PARTIALLY_CONFIRMED"
    CONFIRMED = "CONFIRMED"
    PROCESSING = "PROCESSING"
    PARTIALLY_FULFILLED = "PARTIALLY_FULFILLED"
    FULFILLED = "FULFILLED"
    PARTIALLY_CANCELLED = "PARTIALLY_CANCELLED"
    CANCELLED = "CANCELLED"
    CLOSED = "CLOSED"
    ON_HOLD = "ON_HOLD"


class SellerCommercialStatus(str, Enum):
    CREATED = "CREATED"
    VALIDATING = "VALIDATING"
    AWAITING_PRESCRIPTION = "AWAITING_PRESCRIPTION"
    AWAITING_SELLER = "AWAITING_SELLER"
    AWAITING_CUSTOMER = "AWAITING_CUSTOMER"
    AWAITING_PAYMENT = "AWAITING_PAYMENT"
    CONFIRMED = "CONFIRMED"
    PROCESSING = "PROCESSING"
    READY = "READY"
    COMPLETED = "COMPLETED"
    REJECTED = "REJECTED"
    CANCELLED = "CANCELLED"
    EXPIRED = "EXPIRED"
    ON_HOLD = "ON_HOLD"


# Terminal seller commercial statuses — used by parent-status derivation
# (spec 16.8) and to reject transitions out of a terminal state (7.12).
TERMINAL_SELLER_COMMERCIAL_STATUSES = frozenset(
    {
        SellerCommercialStatus.COMPLETED,
        SellerCommercialStatus.REJECTED,
        SellerCommercialStatus.CANCELLED,
        SellerCommercialStatus.EXPIRED,
    }
)


class ValidationStatus(str, Enum):
    NOT_STARTED = "NOT_STARTED"
    IN_PROGRESS = "IN_PROGRESS"
    PASSED = "PASSED"
    ACTION_REQUIRED = "ACTION_REQUIRED"
    FAILED = "FAILED"
    EXPIRED = "EXPIRED"


class InventoryStatus(str, Enum):
    NOT_REQUESTED = "NOT_REQUESTED"
    PENDING = "PENDING"
    RESERVED = "RESERVED"
    PARTIALLY_RESERVED = "PARTIALLY_RESERVED"
    RELEASE_PENDING = "RELEASE_PENDING"
    RELEASED = "RELEASED"
    COMMIT_PENDING = "COMMIT_PENDING"
    COMMITTED = "COMMITTED"
    PARTIALLY_COMMITTED = "PARTIALLY_COMMITTED"
    FAILED = "FAILED"
    EXPIRED = "EXPIRED"
    INVALIDATED = "INVALIDATED"


class PrescriptionStatus(str, Enum):
    NOT_REQUIRED = "NOT_REQUIRED"
    REQUIRED = "REQUIRED"
    NOT_PROVIDED = "NOT_PROVIDED"
    PENDING_ACCESS = "PENDING_ACCESS"
    PENDING_REVIEW = "PENDING_REVIEW"
    CLARIFICATION_REQUIRED = "CLARIFICATION_REQUIRED"
    SUBSTITUTION_REQUIRED = "SUBSTITUTION_REQUIRED"
    CUSTOMER_CONSENT_REQUIRED = "CUSTOMER_CONSENT_REQUIRED"
    APPROVED = "APPROVED"
    CLAIM_PENDING = "CLAIM_PENDING"
    CLAIMED = "CLAIMED"
    PARTIALLY_DISPENSED = "PARTIALLY_DISPENSED"
    DISPENSED = "DISPENSED"
    REJECTED = "REJECTED"
    EXPIRED = "EXPIRED"
    RELEASED = "RELEASED"


class PrescriptionAllocationStatus(str, Enum):
    """Per-item allocation lifecycle (spec 19.12) — the *line*-level view of
    the seller order's aggregate `PrescriptionStatus`.

    Kept as its own vocabulary rather than reusing `PrescriptionStatus`
    because an allocation only ever passes through the subset that describes
    a single prescribed line's journey from "attached at checkout" to
    "dispensed", with no room for the seller-order-wide gates
    (`NOT_REQUIRED`, `PENDING_ACCESS`, `CUSTOMER_CONSENT_REQUIRED`) that
    describe the group.
    """

    PENDING_REVIEW = "PENDING_REVIEW"
    APPROVED = "APPROVED"
    CLAIMED = "CLAIMED"
    DISPENSED = "DISPENSED"
    REJECTED = "REJECTED"
    RELEASED = "RELEASED"
    EXPIRED = "EXPIRED"


# Allocations still holding a live reservation against a prescription's
# balance in the Prescriptions module — the set cancellation, rejection, and
# expiry all have to release rather than abandon.
ACTIVE_PRESCRIPTION_ALLOCATION_STATUSES = frozenset(
    {PrescriptionAllocationStatus.CLAIMED.value}
)


class PaymentStatus(str, Enum):
    NOT_REQUIRED = "NOT_REQUIRED"
    NOT_REQUESTED = "NOT_REQUESTED"
    PENDING = "PENDING"
    AUTHORISED = "AUTHORISED"
    CAPTURE_PENDING = "CAPTURE_PENDING"
    PAID = "PAID"
    FAILED = "FAILED"
    VOID_PENDING = "VOID_PENDING"
    VOIDED = "VOIDED"
    REFUND_PENDING = "REFUND_PENDING"
    PARTIALLY_REFUNDED = "PARTIALLY_REFUNDED"
    REFUNDED = "REFUNDED"
    CHARGEBACK = "CHARGEBACK"
    RECONCILIATION_REQUIRED = "RECONCILIATION_REQUIRED"


class FulfilmentStatus(str, Enum):
    NOT_STARTED = "NOT_STARTED"
    PENDING = "PENDING"
    PICKING = "PICKING"
    PARTIALLY_PICKED = "PARTIALLY_PICKED"
    PACKED = "PACKED"
    READY_FOR_COLLECTION = "READY_FOR_COLLECTION"
    READY_FOR_DISPATCH = "READY_FOR_DISPATCH"
    DISPENSATION_PENDING = "DISPENSATION_PENDING"
    DISPENSED = "DISPENSED"
    DISPATCHED = "DISPATCHED"
    IN_TRANSIT = "IN_TRANSIT"
    PARTIALLY_FULFILLED = "PARTIALLY_FULFILLED"
    COLLECTED = "COLLECTED"
    DELIVERED = "DELIVERED"
    FAILED = "FAILED"
    RETURN_PENDING = "RETURN_PENDING"
    RETURNED = "RETURNED"
    CANCELLED = "CANCELLED"


class RefundStatus(str, Enum):
    NOT_REQUIRED = "NOT_REQUIRED"
    CALCULATION_PENDING = "CALCULATION_PENDING"
    REQUESTED = "REQUESTED"
    PROCESSING = "PROCESSING"
    PARTIALLY_COMPLETED = "PARTIALLY_COMPLETED"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    MANUAL_REVIEW = "MANUAL_REVIEW"


class SettlementStatus(str, Enum):
    NOT_ELIGIBLE = "NOT_ELIGIBLE"
    PENDING = "PENDING"
    ELIGIBLE = "ELIGIBLE"
    SCHEDULED = "SCHEDULED"
    SETTLED = "SETTLED"
    ADJUSTMENT_REQUIRED = "ADJUSTMENT_REQUIRED"
    REVERSED = "REVERSED"


class ItemStatus(str, Enum):
    REQUESTED = "REQUESTED"
    VALIDATED = "VALIDATED"
    APPROVED = "APPROVED"
    PARTIALLY_APPROVED = "PARTIALLY_APPROVED"
    REJECTED = "REJECTED"
    SUBSTITUTION_PENDING = "SUBSTITUTION_PENDING"
    CONFIRMED = "CONFIRMED"
    PARTIALLY_FULFILLED = "PARTIALLY_FULFILLED"
    FULFILLED = "FULFILLED"
    CANCELLED = "CANCELLED"
    RETURNED = "RETURNED"
    REFUNDED = "REFUNDED"


class PartyType(str, Enum):
    PURCHASER = "PURCHASER"
    PATIENT = "PATIENT"
    DEPENDANT = "DEPENDANT"
    GUARDIAN = "GUARDIAN"
    PAYER = "PAYER"
    RECIPIENT = "RECIPIENT"
    SELLER = "SELLER"
    FULFILMENT_BRANCH = "FULFILMENT_BRANCH"


class PricingComponentType(str, Enum):
    ITEM_BASE = "ITEM_BASE"
    ITEM_DISCOUNT = "ITEM_DISCOUNT"
    PROMOTION_DISCOUNT = "PROMOTION_DISCOUNT"
    TAX = "TAX"
    DELIVERY_FEE = "DELIVERY_FEE"
    SERVICE_FEE = "SERVICE_FEE"
    PLATFORM_FEE = "PLATFORM_FEE"
    ROUNDING = "ROUNDING"
    CANCELLATION_FEE = "CANCELLATION_FEE"
    REFUND = "REFUND"


class PricingEffect(str, Enum):
    ADD = "ADD"
    DEDUCT = "DEDUCT"


class ActorType(str, Enum):
    CUSTOMER = "CUSTOMER"
    SELLER = "SELLER"
    BACK_OFFICE = "BACK_OFFICE"
    SYSTEM = "SYSTEM"


class StatusDimension(str, Enum):
    COMMERCIAL = "COMMERCIAL"
    VALIDATION = "VALIDATION"
    INVENTORY = "INVENTORY"
    PRESCRIPTION = "PRESCRIPTION"
    PAYMENT = "PAYMENT"
    FULFILMENT = "FULFILMENT"
    REFUND = "REFUND"
    SETTLEMENT = "SETTLEMENT"


class RequiredActionType(str, Enum):
    PRESCRIPTION_REQUIRED = "PRESCRIPTION_REQUIRED"
    PRESCRIPTION_CLARIFICATION = "PRESCRIPTION_CLARIFICATION"
    SUBSTITUTION_CONSENT = "SUBSTITUTION_CONSENT"
    REQUOTE_ACCEPTANCE = "REQUOTE_ACCEPTANCE"
    PAYMENT_REQUIRED = "PAYMENT_REQUIRED"
    IDENTITY_VERIFICATION = "IDENTITY_VERIFICATION"
    DELIVERY_ADDRESS_REQUIRED = "DELIVERY_ADDRESS_REQUIRED"
    SELLER_RESPONSE_REQUIRED = "SELLER_RESPONSE_REQUIRED"
    SUPPORT_REVIEW_REQUIRED = "SUPPORT_REVIEW_REQUIRED"


class RequiredActionAudience(str, Enum):
    CUSTOMER = "CUSTOMER"
    SELLER = "SELLER"
    PHARMACIST = "PHARMACIST"
    BACK_OFFICE = "BACK_OFFICE"


class RequiredActionStatus(str, Enum):
    OPEN = "OPEN"
    IN_PROGRESS = "IN_PROGRESS"
    RESOLVED = "RESOLVED"
    EXPIRED = "EXPIRED"
    CANCELLED = "CANCELLED"


# Statuses an action is still "live" in — the set the open-actions index
# (spec 19.10) is partial on, and what parent-status derivation and the
# expiry job both key off.
UNRESOLVED_REQUIRED_ACTION_STATUSES = frozenset({RequiredActionStatus.OPEN.value, RequiredActionStatus.IN_PROGRESS.value})


class ExternalReferenceType(str, Enum):
    INVENTORY_RESERVATION = "INVENTORY_RESERVATION"
    PRESCRIPTION = "PRESCRIPTION"
    PRESCRIPTION_REVIEW = "PRESCRIPTION_REVIEW"
    DISPENSE_CLAIM = "DISPENSE_CLAIM"
    DISPENSATION = "DISPENSATION"
    PAYMENT_INTENT = "PAYMENT_INTENT"
    PAYMENT_CAPTURE = "PAYMENT_CAPTURE"
    REFUND = "REFUND"
    DELIVERY_QUOTE = "DELIVERY_QUOTE"
    SHIPMENT = "SHIPMENT"
    PROMOTION_RESERVATION = "PROMOTION_RESERVATION"
    SETTLEMENT_ALLOCATION = "SETTLEMENT_ALLOCATION"
    SUPPORT_CASE = "SUPPORT_CASE"
    DOCUMENT = "DOCUMENT"


class ExternalSystem(str, Enum):
    """Which module owns the referenced record. Not a spec-enumerated
    vocabulary (spec 19.11 leaves `external_system` a free VARCHAR) — these
    are the systems this build actually references, kept as an enum so the
    two writers can't drift on spelling.
    """

    PHARMACIES = "PHARMACIES"
    PAYMENTS = "PAYMENTS"
    PRESCRIPTIONS = "PRESCRIPTIONS"


class CancellationRequesterType(str, Enum):
    CUSTOMER = "CUSTOMER"
    SELLER = "SELLER"
    BACK_OFFICE = "BACK_OFFICE"
    SYSTEM = "SYSTEM"


class CancellationStatus(str, Enum):
    REQUESTED = "REQUESTED"
    VALIDATING = "VALIDATING"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    COMPENSATING = "COMPENSATING"
    COMPLETED = "COMPLETED"
    PARTIALLY_COMPLETED = "PARTIALLY_COMPLETED"
    FAILED = "FAILED"
