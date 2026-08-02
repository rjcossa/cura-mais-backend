"""SQLAlchemy ORM models for the Orders module (Orders spec section 19).

Iterations 1-2 (core order model, checkout/placement), Iteration 3
(inventory reservation projection, OTC payment), Iteration 4 (prescription
orders — `order_prescription_allocations` plus the two prescription columns
on `order_checkout_items`), and Iteration 5's cancellation/fulfilment-
lifecycle slice (required actions, external references, cancellations,
collection fulfilment) from the spec's own recommended implementation
sequence (section 34) are built. See ORDERS_MODULE_HANDOFF.md for exactly
which tables/columns from the full spec are still deferred and why.

Deliberate deviations from the literal spec DDL:

- Outbox table is `orders_event_outbox`, not the spec's plain
  `event_outbox` — Identity already owns that name; every module since
  has followed the `<module>_event_outbox` convention instead.
- No `order_idempotency_records` table (spec 19.28) — like every other
  module, HTTP-level idempotency uses the single shared `idempotency_keys`
  table (`app.core.idempotency`) instead of a per-module one.
- No `financial_version` column (spec keeps this separate from `version`
  to let requote/payment-adjustment flows detect staleness independently
  of the general optimistic lock). Requote (spec 8.5) isn't built this
  session, so there is nothing yet that needs a second version counter;
  `version` alone is the optimistic lock everywhere.
- `order_required_actions` and `order_external_references` (spec 19.10,
  19.11) exist — see their own class docstrings for which action
  types/reference types are actually written. A prescription-required
  checkout item with **no prescription attached** is still expressed only
  on `order_checkout_items.status` (`ACTION_REQUIRED`), because such an item
  never reaches placement, so there is no `orders` row for a required action
  to hang off. Once a prescription *is* attached, the item places normally
  and the waiting is expressed as a real `SELLER_RESPONSE_REQUIRED` action.
- `order_address_snapshots` (spec 19.8) is not created — this build only
  supports `COLLECTION` fulfilment, whose "address" is just the branch
  itself (`seller_orders.branch_snapshot`). Needed once `DELIVERY` ships.
- `order_processed_events` (spec 19.27) is trimmed to just
  `event_id`/`event_type`/`processed_at` — no external-aggregate/sequence
  columns, since nothing consumes a real, sequenced external event feed
  yet (`simulate-payment-outcome` is a direct, back-office-triggered call
  standing in for the missing Payments webhook, same pattern
  `app.modules.appointments.application.payment_event_service` already
  established — see `application/payment_service.py`).
- `order_cancellations` (spec 19.17) exists. Sagas, fulfilment groups/
  items, refund requests, returns, disputes, reconciliation, and inbox
  tables (spec 19.15-19.16, 19.18-19.21, 19.25-19.26, 19.31-19.33) belong
  to Iterations 4-7 and still don't exist. Cancellation compensation runs
  inline in the request transaction instead of through a saga; refunds are
  recorded as `order_payment_allocations` rows (`allocation_type=REFUND`)
  rather than a separate `order_refund_requests` aggregate, since nothing
  yet needs a refund to have its own multi-step lifecycle.
- Cross-module IDs (customer/patient/dependant/seller/branch/listing/
  catalogue-item user IDs) are bare UUID columns with no foreign key, per
  spec section 4.3 and this codebase's module-boundary rule.

No ORM `relationship()` graph — repositories query with explicit
`select()`/`join()`, matching every other module's `domain/models.py`.
"""

from __future__ import annotations

import datetime
import uuid

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.core.model_helpers import uuid_pk

_MONEY = Numeric(18, 2)
_QTY = Numeric(18, 6)

_CHECKOUT_SOURCE_VALUES = "'MARKETPLACE_CART','DIRECT','REORDER'"
_CHECKOUT_MODE_VALUES = "'BEST_EFFORT','ALL_OR_NOTHING'"
_CHECKOUT_STATUS_VALUES = (
    "'CREATED','VALIDATING','ACTION_REQUIRED','READY','PROCESSING',"
    "'COMPLETED','PARTIALLY_COMPLETED','FAILED','EXPIRED','CANCELLED'"
)
_CHECKOUT_ITEM_STATUS_VALUES = "'PENDING','VALID','ACTION_REQUIRED','UNAVAILABLE','INVALID','CONVERTED'"
_FULFILMENT_MODE_VALUES = "'COLLECTION','DELIVERY'"
_ORDER_STATUS_VALUES = (
    "'CREATED','ACTION_REQUIRED','PARTIALLY_CONFIRMED','CONFIRMED','PROCESSING',"
    "'PARTIALLY_FULFILLED','FULFILLED','PARTIALLY_CANCELLED','CANCELLED','CLOSED','ON_HOLD'"
)
_SELLER_COMMERCIAL_STATUS_VALUES = (
    "'CREATED','VALIDATING','AWAITING_PRESCRIPTION','AWAITING_SELLER','AWAITING_CUSTOMER',"
    "'AWAITING_PAYMENT','CONFIRMED','PROCESSING','READY','COMPLETED','REJECTED','CANCELLED',"
    "'EXPIRED','ON_HOLD'"
)
_VALIDATION_STATUS_VALUES = "'NOT_STARTED','IN_PROGRESS','PASSED','ACTION_REQUIRED','FAILED','EXPIRED'"
_INVENTORY_STATUS_VALUES = (
    "'NOT_REQUESTED','PENDING','RESERVED','PARTIALLY_RESERVED','RELEASE_PENDING','RELEASED',"
    "'COMMIT_PENDING','COMMITTED','PARTIALLY_COMMITTED','FAILED','EXPIRED','INVALIDATED'"
)
_PRESCRIPTION_STATUS_VALUES = (
    "'NOT_REQUIRED','REQUIRED','NOT_PROVIDED','PENDING_ACCESS','PENDING_REVIEW',"
    "'CLARIFICATION_REQUIRED','SUBSTITUTION_REQUIRED','CUSTOMER_CONSENT_REQUIRED','APPROVED',"
    "'CLAIM_PENDING','CLAIMED','PARTIALLY_DISPENSED','DISPENSED','REJECTED','EXPIRED','RELEASED'"
)
_PAYMENT_STATUS_VALUES = (
    "'NOT_REQUIRED','NOT_REQUESTED','PENDING','AUTHORISED','CAPTURE_PENDING','PAID','FAILED',"
    "'VOID_PENDING','VOIDED','REFUND_PENDING','PARTIALLY_REFUNDED','REFUNDED','CHARGEBACK',"
    "'RECONCILIATION_REQUIRED'"
)
_FULFILMENT_STATUS_VALUES = (
    "'NOT_STARTED','PENDING','PICKING','PARTIALLY_PICKED','PACKED','READY_FOR_COLLECTION',"
    "'READY_FOR_DISPATCH','DISPENSATION_PENDING','DISPENSED','DISPATCHED','IN_TRANSIT',"
    "'PARTIALLY_FULFILLED','COLLECTED','DELIVERED','FAILED','RETURN_PENDING','RETURNED','CANCELLED'"
)
_REFUND_STATUS_VALUES = (
    "'NOT_REQUIRED','CALCULATION_PENDING','REQUESTED','PROCESSING','PARTIALLY_COMPLETED',"
    "'COMPLETED','FAILED','MANUAL_REVIEW'"
)
_SETTLEMENT_STATUS_VALUES = "'NOT_ELIGIBLE','PENDING','ELIGIBLE','SCHEDULED','SETTLED','ADJUSTMENT_REQUIRED','REVERSED'"
_ITEM_STATUS_VALUES = (
    "'REQUESTED','VALIDATED','APPROVED','PARTIALLY_APPROVED','REJECTED','SUBSTITUTION_PENDING',"
    "'CONFIRMED','PARTIALLY_FULFILLED','FULFILLED','CANCELLED','RETURNED','REFUNDED'"
)
_PARTY_TYPE_VALUES = "'PURCHASER','PATIENT','DEPENDANT','GUARDIAN','PAYER','RECIPIENT','SELLER','FULFILMENT_BRANCH'"
_PRICING_COMPONENT_TYPE_VALUES = (
    "'ITEM_BASE','ITEM_DISCOUNT','PROMOTION_DISCOUNT','TAX','DELIVERY_FEE','SERVICE_FEE',"
    "'PLATFORM_FEE','ROUNDING','CANCELLATION_FEE','REFUND'"
)
_ACTOR_TYPE_VALUES = "'CUSTOMER','SELLER','BACK_OFFICE','SYSTEM'"
_STATUS_DIMENSION_VALUES = (
    "'COMMERCIAL','VALIDATION','INVENTORY','PRESCRIPTION','PAYMENT','FULFILMENT','REFUND','SETTLEMENT'"
)
_REQUIRED_ACTION_TYPE_VALUES = (
    "'PRESCRIPTION_REQUIRED','PRESCRIPTION_CLARIFICATION','SUBSTITUTION_CONSENT','REQUOTE_ACCEPTANCE',"
    "'PAYMENT_REQUIRED','IDENTITY_VERIFICATION','DELIVERY_ADDRESS_REQUIRED','SELLER_RESPONSE_REQUIRED',"
    "'SUPPORT_REVIEW_REQUIRED'"
)
_REQUIRED_ACTION_AUDIENCE_VALUES = "'CUSTOMER','SELLER','PHARMACIST','BACK_OFFICE'"
_REQUIRED_ACTION_STATUS_VALUES = "'OPEN','IN_PROGRESS','RESOLVED','EXPIRED','CANCELLED'"
_EXTERNAL_REFERENCE_TYPE_VALUES = (
    "'INVENTORY_RESERVATION','PRESCRIPTION','PRESCRIPTION_REVIEW','DISPENSE_CLAIM','DISPENSATION',"
    "'PAYMENT_INTENT','PAYMENT_CAPTURE','REFUND','DELIVERY_QUOTE','SHIPMENT','PROMOTION_RESERVATION',"
    "'SETTLEMENT_ALLOCATION','SUPPORT_CASE','DOCUMENT'"
)
_CANCELLATION_STATUS_VALUES = (
    "'REQUESTED','VALIDATING','APPROVED','REJECTED','COMPENSATING','COMPLETED','PARTIALLY_COMPLETED','FAILED'"
)
_PRESCRIPTION_ALLOCATION_STATUS_VALUES = (
    "'PENDING_REVIEW','APPROVED','CLAIMED','DISPENSED','REJECTED','RELEASED','EXPIRED'"
)


# --- 19.2 / 19.3 — checkout session and items -----------------------------


class OrderCheckoutSession(Base):
    __tablename__ = "order_checkout_sessions"

    id: Mapped[uuid.UUID] = uuid_pk()

    checkout_number: Mapped[str] = mapped_column(String(60), nullable=False, unique=True)

    customer_user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    patient_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    dependant_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))

    source_type: Mapped[str] = mapped_column(String(40), nullable=False, default="DIRECT")
    source_reference: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    source_version: Mapped[int | None] = mapped_column(BigInteger)

    country_code: Mapped[str] = mapped_column(String(2), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)

    checkout_mode: Mapped[str] = mapped_column(String(30), nullable=False, default="BEST_EFFORT")
    status: Mapped[str] = mapped_column(String(40), nullable=False, default="CREATED")

    calculation_version: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    calculated_subtotal: Mapped[float] = mapped_column(_MONEY, nullable=False, default=0)
    calculated_discount: Mapped[float] = mapped_column(_MONEY, nullable=False, default=0)
    calculated_tax: Mapped[float] = mapped_column(_MONEY, nullable=False, default=0)
    calculated_delivery: Mapped[float] = mapped_column(_MONEY, nullable=False, default=0)
    calculated_service_fee: Mapped[float] = mapped_column(_MONEY, nullable=False, default=0)
    calculated_total: Mapped[float] = mapped_column(_MONEY, nullable=False, default=0)

    validation_snapshot: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    calculation_snapshot: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    policy_acceptance_snapshot: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)

    expires_at: Mapped[datetime.datetime] = mapped_column(nullable=False)
    submitted_at: Mapped[datetime.datetime | None] = mapped_column()
    completed_at: Mapped[datetime.datetime | None] = mapped_column()
    cancelled_at: Mapped[datetime.datetime | None] = mapped_column()

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now(), onupdate=func.now())

    version: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)

    __mapper_args__ = {"version_id_col": version}

    __table_args__ = (
        CheckConstraint(f"source_type IN ({_CHECKOUT_SOURCE_VALUES})", name="order_checkout_source_check"),
        CheckConstraint(f"checkout_mode IN ({_CHECKOUT_MODE_VALUES})", name="order_checkout_mode_check"),
        CheckConstraint(f"status IN ({_CHECKOUT_STATUS_VALUES})", name="order_checkout_status_check"),
        CheckConstraint(
            "calculated_subtotal >= 0 AND calculated_discount >= 0 AND calculated_tax >= 0 "
            "AND calculated_delivery >= 0 AND calculated_service_fee >= 0 AND calculated_total >= 0",
            name="order_checkout_amount_check",
        ),
        Index("ix_order_checkout_expiry", "status", "expires_at"),
        Index("ix_order_checkout_customer", "customer_user_id", "created_at"),
    )


class OrderCheckoutItem(Base):
    __tablename__ = "order_checkout_items"

    id: Mapped[uuid.UUID] = uuid_pk()

    checkout_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("order_checkout_sessions.id"), nullable=False
    )

    seller_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    branch_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)

    listing_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    listing_version: Mapped[int] = mapped_column(BigInteger, nullable=False)
    medication_catalogue_item_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    catalogue_version: Mapped[int] = mapped_column(BigInteger, nullable=False)

    requested_quantity: Mapped[float] = mapped_column(_QTY, nullable=False)
    sale_unit_code: Mapped[str] = mapped_column(String(80), nullable=False)

    prescription_classification: Mapped[str] = mapped_column(String(50), nullable=False)
    prescription_required: Mapped[bool] = mapped_column(Boolean, nullable=False)

    fulfilment_mode: Mapped[str | None] = mapped_column(String(30))
    fulfilment_reference: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))

    # Set by `POST /order-checkouts/{id}/items/{itemId}/prescription`
    # (Iteration 4). Bare UUIDs with no FK — they point into the
    # Prescriptions module, per the module-boundary rule. Both are NULL for
    # an OTC line, and both are set together or not at all
    # (`checkout_item_prescription_check`): an item pinned to a prescription
    # but not to a *line* of it would not tell placement how much of which
    # authorised quantity to claim.
    prescription_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    prescription_item_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))

    unit_price: Mapped[float | None] = mapped_column(_MONEY)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)

    item_snapshot: Mapped[dict] = mapped_column(JSONB, nullable=False)
    offer_snapshot: Mapped[dict] = mapped_column(JSONB, nullable=False)
    restriction_snapshot: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    validation_snapshot: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)

    status: Mapped[str] = mapped_column(String(40), nullable=False, default="PENDING")

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now(), onupdate=func.now())

    version: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)

    __mapper_args__ = {"version_id_col": version}

    __table_args__ = (
        CheckConstraint("requested_quantity > 0", name="checkout_item_quantity_check"),
        CheckConstraint(f"status IN ({_CHECKOUT_ITEM_STATUS_VALUES})", name="checkout_item_status_check"),
        CheckConstraint(
            f"fulfilment_mode IS NULL OR fulfilment_mode IN ({_FULFILMENT_MODE_VALUES})",
            name="checkout_item_fulfilment_check",
        ),
        CheckConstraint(
            "(prescription_id IS NULL AND prescription_item_id IS NULL) "
            "OR (prescription_id IS NOT NULL AND prescription_item_id IS NOT NULL)",
            name="checkout_item_prescription_check",
        ),
        UniqueConstraint("checkout_id", "listing_id", name="ux_checkout_listing"),
        Index("ix_checkout_items_seller", "checkout_id", "seller_id", "branch_id"),
    )


# --- 19.4 — parent orders --------------------------------------------------


class Order(Base):
    __tablename__ = "orders"

    id: Mapped[uuid.UUID] = uuid_pk()

    order_number: Mapped[str] = mapped_column(String(60), nullable=False, unique=True)

    checkout_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("order_checkout_sessions.id"), nullable=False, unique=True
    )

    customer_user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    patient_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    dependant_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))

    country_code: Mapped[str] = mapped_column(String(2), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)

    status: Mapped[str] = mapped_column(String(40), nullable=False, default="CREATED")

    subtotal_amount: Mapped[float] = mapped_column(_MONEY, nullable=False)
    discount_amount: Mapped[float] = mapped_column(_MONEY, nullable=False, default=0)
    tax_amount: Mapped[float] = mapped_column(_MONEY, nullable=False, default=0)
    delivery_amount: Mapped[float] = mapped_column(_MONEY, nullable=False, default=0)
    service_fee_amount: Mapped[float] = mapped_column(_MONEY, nullable=False, default=0)
    rounding_amount: Mapped[float] = mapped_column(_MONEY, nullable=False, default=0)
    total_amount: Mapped[float] = mapped_column(_MONEY, nullable=False)

    authorised_amount: Mapped[float] = mapped_column(_MONEY, nullable=False, default=0)
    captured_amount: Mapped[float] = mapped_column(_MONEY, nullable=False, default=0)
    refunded_amount: Mapped[float] = mapped_column(_MONEY, nullable=False, default=0)
    reversed_amount: Mapped[float] = mapped_column(_MONEY, nullable=False, default=0)

    seller_order_count: Mapped[int] = mapped_column(Integer, nullable=False)
    active_seller_order_count: Mapped[int] = mapped_column(Integer, nullable=False)

    placement_snapshot: Mapped[dict] = mapped_column(JSONB, nullable=False)
    policy_acceptance_snapshot: Mapped[dict] = mapped_column(JSONB, nullable=False)

    placed_at: Mapped[datetime.datetime] = mapped_column(nullable=False)
    confirmed_at: Mapped[datetime.datetime | None] = mapped_column()
    fulfilled_at: Mapped[datetime.datetime | None] = mapped_column()
    cancelled_at: Mapped[datetime.datetime | None] = mapped_column()
    closed_at: Mapped[datetime.datetime | None] = mapped_column()

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now(), onupdate=func.now())

    version: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)

    __mapper_args__ = {"version_id_col": version}

    __table_args__ = (
        CheckConstraint(f"status IN ({_ORDER_STATUS_VALUES})", name="order_status_check"),
        CheckConstraint(
            "subtotal_amount >= 0 AND discount_amount >= 0 AND tax_amount >= 0 AND delivery_amount >= 0 "
            "AND service_fee_amount >= 0 AND total_amount >= 0 AND authorised_amount >= 0 "
            "AND captured_amount >= 0 AND refunded_amount >= 0 AND reversed_amount >= 0 "
            "AND refunded_amount + reversed_amount <= captured_amount",
            name="order_amount_check",
        ),
        CheckConstraint(
            "seller_order_count > 0 AND active_seller_order_count >= 0 "
            "AND active_seller_order_count <= seller_order_count",
            name="order_count_check",
        ),
        Index("ix_orders_customer", "customer_user_id", "created_at"),
        Index("ix_orders_status", "status", "updated_at"),
    )


# --- 19.5 — seller orders ---------------------------------------------------


class SellerOrder(Base):
    __tablename__ = "seller_orders"

    id: Mapped[uuid.UUID] = uuid_pk()

    seller_order_number: Mapped[str] = mapped_column(String(60), nullable=False, unique=True)

    order_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("orders.id"), nullable=False)

    seller_type: Mapped[str] = mapped_column(String(40), nullable=False, default="PHARMACY_BRANCH")
    seller_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    branch_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    fulfilment_group_key: Mapped[str] = mapped_column(String(120), nullable=False)

    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    fulfilment_mode: Mapped[str] = mapped_column(String(30), nullable=False)

    commercial_status: Mapped[str] = mapped_column(String(50), nullable=False, default="CREATED")
    validation_status: Mapped[str] = mapped_column(String(40), nullable=False, default="NOT_STARTED")
    inventory_status: Mapped[str] = mapped_column(String(40), nullable=False, default="NOT_REQUESTED")
    prescription_status: Mapped[str] = mapped_column(String(50), nullable=False, default="NOT_REQUIRED")
    payment_status: Mapped[str] = mapped_column(String(40), nullable=False, default="NOT_REQUESTED")
    fulfilment_status: Mapped[str] = mapped_column(String(50), nullable=False, default="NOT_STARTED")
    refund_status: Mapped[str] = mapped_column(String(40), nullable=False, default="NOT_REQUIRED")
    settlement_status: Mapped[str] = mapped_column(String(40), nullable=False, default="NOT_ELIGIBLE")

    subtotal_amount: Mapped[float] = mapped_column(_MONEY, nullable=False)
    discount_amount: Mapped[float] = mapped_column(_MONEY, nullable=False, default=0)
    tax_amount: Mapped[float] = mapped_column(_MONEY, nullable=False, default=0)
    delivery_amount: Mapped[float] = mapped_column(_MONEY, nullable=False, default=0)
    service_fee_amount: Mapped[float] = mapped_column(_MONEY, nullable=False, default=0)
    rounding_amount: Mapped[float] = mapped_column(_MONEY, nullable=False, default=0)
    total_amount: Mapped[float] = mapped_column(_MONEY, nullable=False)

    authorised_amount: Mapped[float] = mapped_column(_MONEY, nullable=False, default=0)
    captured_amount: Mapped[float] = mapped_column(_MONEY, nullable=False, default=0)
    refunded_amount: Mapped[float] = mapped_column(_MONEY, nullable=False, default=0)
    reversed_amount: Mapped[float] = mapped_column(_MONEY, nullable=False, default=0)

    seller_snapshot: Mapped[dict] = mapped_column(JSONB, nullable=False)
    branch_snapshot: Mapped[dict] = mapped_column(JSONB, nullable=False)
    pricing_snapshot: Mapped[dict] = mapped_column(JSONB, nullable=False)
    tax_snapshot: Mapped[dict] = mapped_column(JSONB, nullable=False)
    promotion_snapshot: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    cancellation_policy_snapshot: Mapped[dict] = mapped_column(JSONB, nullable=False)
    return_policy_snapshot: Mapped[dict] = mapped_column(JSONB, nullable=False)
    fulfilment_policy_snapshot: Mapped[dict] = mapped_column(JSONB, nullable=False)

    action_deadline: Mapped[datetime.datetime | None] = mapped_column()
    payment_deadline: Mapped[datetime.datetime | None] = mapped_column()
    fulfilment_deadline: Mapped[datetime.datetime | None] = mapped_column()

    confirmed_at: Mapped[datetime.datetime | None] = mapped_column()
    completed_at: Mapped[datetime.datetime | None] = mapped_column()
    rejected_at: Mapped[datetime.datetime | None] = mapped_column()
    cancelled_at: Mapped[datetime.datetime | None] = mapped_column()
    expired_at: Mapped[datetime.datetime | None] = mapped_column()
    closed_at: Mapped[datetime.datetime | None] = mapped_column()

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now(), onupdate=func.now())

    version: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)

    __mapper_args__ = {"version_id_col": version}

    __table_args__ = (
        CheckConstraint("seller_type IN ('PHARMACY_BRANCH')", name="seller_order_type_check"),
        CheckConstraint(f"fulfilment_mode IN ({_FULFILMENT_MODE_VALUES})", name="seller_order_fulfilment_mode_check"),
        CheckConstraint(
            f"commercial_status IN ({_SELLER_COMMERCIAL_STATUS_VALUES})", name="seller_order_commercial_status_check"
        ),
        CheckConstraint(
            f"validation_status IN ({_VALIDATION_STATUS_VALUES})", name="seller_order_validation_status_check"
        ),
        CheckConstraint(
            f"inventory_status IN ({_INVENTORY_STATUS_VALUES})", name="seller_order_inventory_status_check"
        ),
        CheckConstraint(
            f"prescription_status IN ({_PRESCRIPTION_STATUS_VALUES})", name="seller_order_prescription_status_check"
        ),
        CheckConstraint(f"payment_status IN ({_PAYMENT_STATUS_VALUES})", name="seller_order_payment_status_check"),
        CheckConstraint(
            f"fulfilment_status IN ({_FULFILMENT_STATUS_VALUES})", name="seller_order_fulfilment_status_check"
        ),
        CheckConstraint(f"refund_status IN ({_REFUND_STATUS_VALUES})", name="seller_order_refund_status_check"),
        CheckConstraint(
            f"settlement_status IN ({_SETTLEMENT_STATUS_VALUES})", name="seller_order_settlement_status_check"
        ),
        CheckConstraint(
            "subtotal_amount >= 0 AND discount_amount >= 0 AND tax_amount >= 0 AND delivery_amount >= 0 "
            "AND service_fee_amount >= 0 AND total_amount >= 0 AND authorised_amount >= 0 "
            "AND captured_amount >= 0 AND refunded_amount >= 0 AND reversed_amount >= 0 "
            "AND refunded_amount + reversed_amount <= captured_amount",
            name="seller_order_amount_check",
        ),
        UniqueConstraint("order_id", "seller_id", "branch_id", "fulfilment_group_key", name="ux_order_seller_branch"),
        Index("ix_seller_orders_order", "order_id", "created_at"),
        Index(
            "ix_seller_orders_queue",
            "branch_id",
            "commercial_status",
            "prescription_status",
            "fulfilment_status",
            "created_at",
        ),
    )


# --- 19.6 — order items ------------------------------------------------------


class OrderItem(Base):
    __tablename__ = "order_items"

    id: Mapped[uuid.UUID] = uuid_pk()

    order_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("orders.id"), nullable=False)
    seller_order_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("seller_orders.id"), nullable=False
    )

    listing_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    listing_version: Mapped[int] = mapped_column(BigInteger, nullable=False)
    medication_catalogue_item_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    catalogue_version: Mapped[int] = mapped_column(BigInteger, nullable=False)

    seller_sku: Mapped[str] = mapped_column(String(150), nullable=False)

    status: Mapped[str] = mapped_column(String(40), nullable=False, default="REQUESTED")
    prescription_classification: Mapped[str] = mapped_column(String(50), nullable=False)
    prescription_required: Mapped[bool] = mapped_column(Boolean, nullable=False)

    ordered_quantity: Mapped[float] = mapped_column(_QTY, nullable=False)
    approved_quantity: Mapped[float] = mapped_column(_QTY, nullable=False, default=0)
    rejected_quantity: Mapped[float] = mapped_column(_QTY, nullable=False, default=0)
    fulfilled_quantity: Mapped[float] = mapped_column(_QTY, nullable=False, default=0)
    cancelled_quantity: Mapped[float] = mapped_column(_QTY, nullable=False, default=0)
    returned_quantity: Mapped[float] = mapped_column(_QTY, nullable=False, default=0)

    sale_unit_code: Mapped[str] = mapped_column(String(80), nullable=False)
    inventory_units_per_sale_unit: Mapped[float] = mapped_column(_QTY, nullable=False)
    inventory_unit_code: Mapped[str] = mapped_column(String(80), nullable=False)
    clinical_units_per_sale_unit: Mapped[float | None] = mapped_column(_QTY)
    clinical_unit_code: Mapped[str | None] = mapped_column(String(80))

    unit_price: Mapped[float] = mapped_column(_MONEY, nullable=False)
    subtotal_amount: Mapped[float] = mapped_column(_MONEY, nullable=False)
    discount_amount: Mapped[float] = mapped_column(_MONEY, nullable=False, default=0)
    tax_amount: Mapped[float] = mapped_column(_MONEY, nullable=False, default=0)
    total_amount: Mapped[float] = mapped_column(_MONEY, nullable=False)
    refunded_amount: Mapped[float] = mapped_column(_MONEY, nullable=False, default=0)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)

    product_snapshot: Mapped[dict] = mapped_column(JSONB, nullable=False)
    offer_snapshot: Mapped[dict] = mapped_column(JSONB, nullable=False)
    restriction_snapshot: Mapped[dict] = mapped_column(JSONB, nullable=False)
    unit_conversion_snapshot: Mapped[dict] = mapped_column(JSONB, nullable=False)
    price_snapshot: Mapped[dict] = mapped_column(JSONB, nullable=False)

    original_order_item_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("order_items.id"))
    substitution_reference: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now(), onupdate=func.now())

    version: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)

    __mapper_args__ = {"version_id_col": version}

    __table_args__ = (
        CheckConstraint(f"status IN ({_ITEM_STATUS_VALUES})", name="order_item_status_check"),
        CheckConstraint(
            "ordered_quantity > 0 AND approved_quantity >= 0 AND rejected_quantity >= 0 "
            "AND fulfilled_quantity >= 0 AND cancelled_quantity >= 0 AND returned_quantity >= 0 "
            "AND approved_quantity + rejected_quantity <= ordered_quantity "
            "AND fulfilled_quantity + cancelled_quantity <= approved_quantity "
            "AND returned_quantity <= fulfilled_quantity "
            "AND inventory_units_per_sale_unit > 0",
            name="order_item_quantity_check",
        ),
        CheckConstraint(
            "(clinical_units_per_sale_unit IS NULL AND clinical_unit_code IS NULL) "
            "OR (clinical_units_per_sale_unit > 0 AND clinical_unit_code IS NOT NULL)",
            name="order_item_clinical_unit_check",
        ),
        CheckConstraint(
            "unit_price >= 0 AND subtotal_amount >= 0 AND discount_amount >= 0 AND tax_amount >= 0 "
            "AND total_amount >= 0 AND refunded_amount >= 0 AND refunded_amount <= total_amount",
            name="order_item_amount_check",
        ),
        UniqueConstraint("seller_order_id", "listing_id", name="ux_seller_order_listing"),
        Index("ix_order_items_order", "order_id"),
        Index("ix_order_items_seller_order", "seller_order_id", "status"),
    )


# --- 19.7 — order parties ----------------------------------------------------


class OrderParty(Base):
    __tablename__ = "order_parties"

    id: Mapped[uuid.UUID] = uuid_pk()

    order_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("orders.id"), nullable=False)
    seller_order_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("seller_orders.id"))

    party_type: Mapped[str] = mapped_column(String(40), nullable=False)
    party_reference: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)

    display_name: Mapped[str | None] = mapped_column(String(255))
    # Never populated this session — no field-level encryption key is
    # provisioned for Orders yet. Column kept for spec-schema parity.
    contact_snapshot_encrypted: Mapped[bytes | None] = mapped_column()
    authority_reference: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())

    __table_args__ = (
        CheckConstraint(f"party_type IN ({_PARTY_TYPE_VALUES})", name="order_party_type_check"),
        Index("ix_order_parties_reference", "party_reference", "party_type"),
    )


# --- 19.10 — required actions -------------------------------------------------


class OrderRequiredAction(Base):
    """An unresolved step blocking an order or seller order (spec 6.7,
    19.10). Built to the spec's DDL without trimming — the whole point of
    this table is a *resolvable* aggregate with deadlines and audiences,
    so dropping `required_by`/`audience`/`resolution_payload` would leave
    nothing the `order_checkout_items.status = 'ACTION_REQUIRED'` flag
    (what the earlier iterations used instead) didn't already express.

    Only `PAYMENT_REQUIRED` (audience `CUSTOMER`) and
    `SELLER_RESPONSE_REQUIRED` (audience `PHARMACIST`) are actually opened
    by this build — the substitution/requote/identity/delivery types need
    iterations that don't exist yet. `PRESCRIPTION_REQUIRED` is still *not*
    opened, for a reason that survived Iteration 4: this table hangs off
    `orders`, and a prescription-required item with no prescription attached
    is excluded from placement, so there is no order row to attach the
    action to. Attaching the prescription is a *checkout*-stage act
    (`order_checkout_items.status`), and once attached the item places
    normally — at which point the waiting really is the pharmacist's, and
    `SELLER_RESPONSE_REQUIRED` is the accurate action.
    """

    __tablename__ = "order_required_actions"

    id: Mapped[uuid.UUID] = uuid_pk()

    order_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("orders.id"), nullable=False)
    seller_order_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("seller_orders.id"))
    order_item_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("order_items.id"))

    action_type: Mapped[str] = mapped_column(String(60), nullable=False)
    audience: Mapped[str] = mapped_column(String(30), nullable=False)
    status: Mapped[str] = mapped_column(String(30), nullable=False, default="OPEN")

    action_payload: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    resolution_payload: Mapped[dict | None] = mapped_column(JSONB)

    required_by: Mapped[datetime.datetime | None] = mapped_column()
    resolved_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    resolved_at: Mapped[datetime.datetime | None] = mapped_column()
    expired_at: Mapped[datetime.datetime | None] = mapped_column()
    cancelled_at: Mapped[datetime.datetime | None] = mapped_column()

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now(), onupdate=func.now())

    version: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)

    __mapper_args__ = {"version_id_col": version}

    __table_args__ = (
        CheckConstraint(f"action_type IN ({_REQUIRED_ACTION_TYPE_VALUES})", name="order_required_action_type_check"),
        CheckConstraint(
            f"audience IN ({_REQUIRED_ACTION_AUDIENCE_VALUES})", name="order_required_action_audience_check"
        ),
        CheckConstraint(f"status IN ({_REQUIRED_ACTION_STATUS_VALUES})", name="order_required_action_status_check"),
        Index(
            "ix_order_required_actions_open",
            "audience",
            "required_by",
            "order_id",
            postgresql_where=text("status IN ('OPEN', 'IN_PROGRESS')"),
        ),
    )


# --- 19.11 — external references ---------------------------------------------


class OrderExternalReference(Base):
    """Points at an authoritative record in another module without copying
    it (spec 6.8, 19.11). Complements — rather than replaces — the two
    dedicated projection tables Iteration 3 built
    (`order_inventory_reservations`, `order_payment_allocations`): those
    carry the module-specific *state* Orders reasons about, this one is the
    uniform "what external things does this order touch" index that
    back-office support and reconciliation read.
    """

    __tablename__ = "order_external_references"

    id: Mapped[uuid.UUID] = uuid_pk()

    order_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("orders.id"), nullable=False)
    seller_order_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("seller_orders.id"))
    order_item_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("order_items.id"))

    reference_type: Mapped[str] = mapped_column(String(60), nullable=False)
    external_system: Mapped[str] = mapped_column(String(60), nullable=False)
    external_reference: Mapped[str] = mapped_column(String(255), nullable=False)

    status: Mapped[str | None] = mapped_column(String(60))
    external_version: Mapped[int | None] = mapped_column(BigInteger)

    reference_metadata: Mapped[dict] = mapped_column("metadata", JSONB, nullable=False, default=dict)

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now(), onupdate=func.now())

    __table_args__ = (
        CheckConstraint(
            f"reference_type IN ({_EXTERNAL_REFERENCE_TYPE_VALUES})", name="order_external_reference_type_check"
        ),
        UniqueConstraint("external_system", "reference_type", "external_reference", name="ux_order_external_reference"),
        Index("ix_order_external_references_order", "order_id", "seller_order_id", "reference_type"),
    )


# --- 19.17 — cancellations ----------------------------------------------------


class OrderCancellation(Base):
    """One row per cancellation *request*, whatever its outcome (spec 6.9,
    19.17) — including a rejected one, so "the customer tried to cancel and
    was refused" stays visible rather than being a 409 that leaves no trace.

    `compensation_plan` records what this build actually did (release a
    reservation, restock, request a refund) rather than a saga step list —
    no saga machinery exists (spec 19.25-19.26, Iteration 6+), so
    compensation runs inline in the same transaction and the "plan" is a
    record of it, not a queue driving it. Deliberately *not* trimmed away:
    it's what a back-office reviewer needs to answer "was the money
    actually returned".
    """

    __tablename__ = "order_cancellations"

    id: Mapped[uuid.UUID] = uuid_pk()

    order_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("orders.id"), nullable=False)
    seller_order_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("seller_orders.id"))

    requested_by_user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    requester_type: Mapped[str] = mapped_column(String(30), nullable=False)

    status: Mapped[str] = mapped_column(String(40), nullable=False, default="REQUESTED")
    reason_code: Mapped[str] = mapped_column(String(120), nullable=False)
    customer_comments: Mapped[str | None] = mapped_column(Text)
    internal_comments: Mapped[str | None] = mapped_column(Text)

    requested_scope: Mapped[dict] = mapped_column(JSONB, nullable=False)
    policy_result: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    compensation_plan: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)

    # Always zero this build — no cancellation-policy/fee engine exists
    # (`cancellation_policy_snapshot` on the seller order is a placeholder
    # note, not a rule set), so nothing can compute a non-zero fee. Column
    # kept because `refundable_amount` beside it *is* populated for real.
    cancellation_fee: Mapped[float] = mapped_column(_MONEY, nullable=False, default=0)
    refundable_amount: Mapped[float] = mapped_column(_MONEY, nullable=False, default=0)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)

    requested_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())
    completed_at: Mapped[datetime.datetime | None] = mapped_column()
    failed_at: Mapped[datetime.datetime | None] = mapped_column()

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now(), onupdate=func.now())

    version: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)

    __mapper_args__ = {"version_id_col": version}

    __table_args__ = (
        CheckConstraint(f"requester_type IN ({_ACTOR_TYPE_VALUES})", name="order_cancellation_requester_check"),
        CheckConstraint(f"status IN ({_CANCELLATION_STATUS_VALUES})", name="order_cancellation_status_check"),
        CheckConstraint("cancellation_fee >= 0 AND refundable_amount >= 0", name="order_cancellation_amount_check"),
        # Named `ix_orders_cancellations_order`, not the spec's own
        # `ix_order_cancellations_order`: Pharmacies' dormant (migrated but
        # never written to) `pharmacy_order_cancellations` table already owns
        # that exact index name, and Postgres index names are unique per
        # schema, so the spec's name fails with `DuplicateTableError`. Same
        # class of collision — and the same fix — as `orders_event_outbox`
        # being renamed because Identity already owned `event_outbox`.
        Index("ix_orders_cancellations_order", "order_id", "seller_order_id", text("created_at DESC")),
    )


# --- 19.9 — pricing components ------------------------------------------------


class OrderPricingComponent(Base):
    __tablename__ = "order_pricing_components"

    id: Mapped[uuid.UUID] = uuid_pk()

    order_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("orders.id"), nullable=False)
    seller_order_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("seller_orders.id"))
    order_item_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("order_items.id"))

    component_type: Mapped[str] = mapped_column(String(40), nullable=False)
    effect: Mapped[str] = mapped_column(String(20), nullable=False)

    amount: Mapped[float] = mapped_column(_MONEY, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)

    funding_source: Mapped[str | None] = mapped_column(String(40))
    calculation_reference: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    promotion_reference: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    tax_reference: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))

    allocation_method: Mapped[str | None] = mapped_column(String(40))
    rounding_sequence: Mapped[int | None] = mapped_column(Integer)

    component_snapshot: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())

    __table_args__ = (
        CheckConstraint(
            f"component_type IN ({_PRICING_COMPONENT_TYPE_VALUES})", name="order_pricing_component_type_check"
        ),
        CheckConstraint("effect IN ('ADD','DEDUCT')", name="order_pricing_effect_check"),
        CheckConstraint("amount >= 0", name="order_pricing_amount_check"),
        Index("ix_order_pricing_components_order", "order_id", "seller_order_id", "order_item_id"),
    )


# --- 19.22 / 19.23 / 19.24 — histories ---------------------------------------


class OrderStatusHistory(Base):
    __tablename__ = "order_status_history"

    id: Mapped[uuid.UUID] = uuid_pk()

    order_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("orders.id"), nullable=False)

    previous_status: Mapped[str | None] = mapped_column(String(50))
    new_status: Mapped[str] = mapped_column(String(50), nullable=False)

    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    actor_type: Mapped[str] = mapped_column(String(30), nullable=False)
    reason_code: Mapped[str | None] = mapped_column(String(120))

    source_type: Mapped[str | None] = mapped_column(String(60))
    source_reference: Mapped[str | None] = mapped_column(String(255))

    request_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    correlation_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    causation_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))

    order_metadata: Mapped[dict] = mapped_column("metadata", JSONB, nullable=False, default=dict)

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())

    __table_args__ = (
        CheckConstraint(f"actor_type IN ({_ACTOR_TYPE_VALUES})", name="order_status_history_actor_type_check"),
        Index("ix_order_status_history_order", "order_id", "created_at"),
    )


class SellerOrderStatusHistory(Base):
    __tablename__ = "seller_order_status_history"

    id: Mapped[uuid.UUID] = uuid_pk()

    seller_order_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("seller_orders.id"), nullable=False
    )

    status_dimension: Mapped[str] = mapped_column(String(40), nullable=False)
    previous_status: Mapped[str | None] = mapped_column(String(60))
    new_status: Mapped[str] = mapped_column(String(60), nullable=False)

    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    actor_type: Mapped[str] = mapped_column(String(30), nullable=False)
    reason_code: Mapped[str | None] = mapped_column(String(120))

    source_type: Mapped[str | None] = mapped_column(String(60))
    source_reference: Mapped[str | None] = mapped_column(String(255))

    request_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    correlation_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    causation_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))

    order_metadata: Mapped[dict] = mapped_column("metadata", JSONB, nullable=False, default=dict)

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())

    __table_args__ = (
        CheckConstraint(
            f"status_dimension IN ({_STATUS_DIMENSION_VALUES})", name="seller_order_history_dimension_check"
        ),
        CheckConstraint(f"actor_type IN ({_ACTOR_TYPE_VALUES})", name="seller_order_history_actor_type_check"),
        Index("ix_seller_order_status_history", "seller_order_id", "created_at"),
    )


class OrderItemHistory(Base):
    __tablename__ = "order_item_history"

    id: Mapped[uuid.UUID] = uuid_pk()

    order_item_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("order_items.id"), nullable=False)

    event_type: Mapped[str] = mapped_column(String(60), nullable=False)

    before_snapshot: Mapped[dict | None] = mapped_column(JSONB)
    after_snapshot: Mapped[dict] = mapped_column(JSONB, nullable=False)

    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    reason_code: Mapped[str | None] = mapped_column(String(120))
    source_reference: Mapped[str | None] = mapped_column(String(255))

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())

    __table_args__ = (Index("ix_order_item_history", "order_item_id", "created_at"),)


# --- 19.12 — prescription allocations ----------------------------------------


class OrderPrescriptionAllocation(Base):
    """One prescribed order line's link into the Prescriptions module
    (spec 19.12) — Iteration 4.

    Same projection-not-copy rule as `OrderInventoryReservation`: the
    authoritative quantity/fill arithmetic lives in
    `prescription_item_balances`, and every id here
    (`prescription_id`/`prescription_item_id`/`access_grant_id`/
    `pharmacy_review_id`/`dispense_claim_id`/`dispensation_id`) is a bare
    UUID pointing at a record Prescriptions owns, with no FK across the
    module boundary. What this table adds is the *Orders-side* answer to
    "which prescribed line does this order line consume, how far has it got,
    and what does cancellation have to release" — questions the seller
    order's single aggregate `prescription_status` column can't answer once
    a seller order has more than one prescribed item.

    `allocated_quantity` is the amount claimed against the prescription,
    which is the order line's `ordered_quantity` — Orders never claims a
    different quantity than it sells, because a partial claim would need the
    change-request machinery (spec 12.5) that isn't built. `dispensed_quantity`
    stays zero until collection.
    """

    __tablename__ = "order_prescription_allocations"

    id: Mapped[uuid.UUID] = uuid_pk()

    order_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("orders.id"), nullable=False)
    seller_order_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("seller_orders.id"), nullable=False
    )
    order_item_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("order_items.id"), nullable=False)

    prescription_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    prescription_item_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    prescription_number: Mapped[str] = mapped_column(String(60), nullable=False)

    access_grant_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    pharmacy_review_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    dispense_claim_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    dispensation_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))

    status: Mapped[str] = mapped_column(String(40), nullable=False, default="PENDING_REVIEW")

    allocated_quantity: Mapped[float] = mapped_column(_QTY, nullable=False)
    dispensed_quantity: Mapped[float] = mapped_column(_QTY, nullable=False, default=0)
    quantity_unit_code: Mapped[str] = mapped_column(String(80), nullable=False)

    prescription_snapshot: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now(), onupdate=func.now())

    version: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)

    __mapper_args__ = {"version_id_col": version}

    __table_args__ = (
        CheckConstraint(
            f"status IN ({_PRESCRIPTION_ALLOCATION_STATUS_VALUES})", name="order_prescription_allocation_status_check"
        ),
        CheckConstraint(
            "allocated_quantity > 0 AND dispensed_quantity >= 0 AND dispensed_quantity <= allocated_quantity",
            name="order_prescription_allocation_quantity_check",
        ),
        # A claim id is what makes an allocation releasable, so `CLAIMED`
        # without one would be an allocation nothing could ever unwind.
        CheckConstraint(
            "status NOT IN ('CLAIMED','DISPENSED') OR dispense_claim_id IS NOT NULL",
            name="order_prescription_allocation_claim_check",
        ),
        UniqueConstraint("order_item_id", name="ux_order_prescription_allocation_item"),
        Index("ix_order_prescription_allocations_order", "order_id", "seller_order_id"),
        Index("ix_order_prescription_allocations_prescription", "prescription_id", "status"),
    )


# --- 19.13 — inventory reservation projection --------------------------------


class OrderInventoryReservation(Base):
    """Orders' own view of a stock reservation. The authoritative quantity
    allocation lives in Pharmacies (`pharmacy_inventory_balances`); this
    row is a projection plus a stable reference Orders can hand back to
    the customer/back-office, since Pharmacies has no reservation object
    of its own with a repository built for it yet (its
    `PharmacyInventoryReservation` model exists but is unused scaffolding
    — see ORDERS_MODULE_HANDOFF.md).
    """

    __tablename__ = "order_inventory_reservations"

    id: Mapped[uuid.UUID] = uuid_pk()

    seller_order_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("seller_orders.id"), nullable=False
    )

    reservation_reference: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, default=uuid.uuid4)
    status: Mapped[str] = mapped_column(String(40), nullable=False, default="PENDING")

    requested_quantities: Mapped[dict] = mapped_column(JSONB, nullable=False)
    reserved_quantities: Mapped[dict | None] = mapped_column(JSONB)

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now(), onupdate=func.now())

    version: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)

    __mapper_args__ = {"version_id_col": version}

    __table_args__ = (
        CheckConstraint(f"status IN ({_INVENTORY_STATUS_VALUES})", name="order_inventory_reservation_status_check"),
        UniqueConstraint("seller_order_id", name="ux_order_inventory_reservation_seller_order"),
        UniqueConstraint("reservation_reference", name="ux_order_inventory_reservation_reference"),
    )


# --- 19.14 — payment allocations ----------------------------------------------


class OrderPaymentAllocation(Base):
    __tablename__ = "order_payment_allocations"

    id: Mapped[uuid.UUID] = uuid_pk()

    order_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("orders.id"), nullable=False)
    seller_order_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("seller_orders.id"))

    payment_reference: Mapped[str] = mapped_column(String(255), nullable=False)
    payment_intent_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))

    allocation_type: Mapped[str] = mapped_column(String(30), nullable=False)
    status: Mapped[str] = mapped_column(String(40), nullable=False)

    amount: Mapped[float] = mapped_column(_MONEY, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)

    external_version: Mapped[int | None] = mapped_column(BigInteger)

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now(), onupdate=func.now())

    __table_args__ = (
        CheckConstraint(
            "allocation_type IN ('AUTHORISATION','CAPTURE','VOID','REFUND','REVERSAL','CHARGEBACK')",
            name="order_payment_allocation_type_check",
        ),
        CheckConstraint(
            "status IN ('PENDING','AUTHORISED','COMPLETED','FAILED','CANCELLED','REVERSED')",
            name="order_payment_allocation_status_check",
        ),
        CheckConstraint("amount >= 0", name="order_payment_allocation_amount_check"),
        Index("ix_order_payment_allocations_order", "order_id", "status"),
    )


# --- 19.27 — processed events (trimmed) ---------------------------------------


class OrderProcessedEvent(Base):
    """Trimmed to what idempotent simulated-payment-event handling needs.
    No external-aggregate/sequence columns yet — see module docstring.
    """

    __tablename__ = "order_processed_events"

    event_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    event_type: Mapped[str] = mapped_column(String(150), nullable=False)
    processed_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())


# --- 19.29 — event outbox ------------------------------------------------------


class EventOutbox(Base):
    """Named `orders_event_outbox`, not the spec's plain `event_outbox` —
    Identity already owns that table name; every module since has renamed
    its own the same way (`pharmacies_event_outbox`, etc.).
    """

    __tablename__ = "orders_event_outbox"

    id: Mapped[uuid.UUID] = uuid_pk()

    event_type: Mapped[str] = mapped_column(String(150), nullable=False)
    aggregate_type: Mapped[str] = mapped_column(String(100), nullable=False)
    aggregate_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))

    payload: Mapped[dict] = mapped_column(JSONB, nullable=False)

    status: Mapped[str] = mapped_column(String(30), nullable=False, default="PENDING")
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_error: Mapped[str | None] = mapped_column(Text)

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())
    processed_at: Mapped[datetime.datetime | None] = mapped_column()

    __table_args__ = (
        CheckConstraint("status IN ('PENDING','PROCESSING','PROCESSED','FAILED')", name="orders_outbox_status_check"),
        Index("ix_orders_outbox_due", "status", "created_at"),
    )
