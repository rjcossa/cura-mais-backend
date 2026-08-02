"""SQLAlchemy ORM models for every table owned by the Pharmacies module
(spec section 22).

Transcribed as closely to the given DDL as the ORM allows (same columns,
constraints, indexes), the same approach every other module's
`domain/models.py` already documents taking for its own spec. Deliberate
deviations from the literal DDL, all forced by this being a *shared*
database rather than one schema per module, or by established
codebase-wide precedent:

- The spec's own "owned tables" list (section 4.2) names this module's
  outbox table plainly as `event_outbox` — but Identity already owns a
  table with that exact name, and every later module has had to rename
  theirs (`appointments_event_outbox`, `providers_event_outbox`, ...) for
  the same reason. This module's is `pharmacies_event_outbox`.
- The spec's `pharmacy_idempotency_records` table (22.28) is **not**
  created here. Every other module in this codebase uses the single
  shared `idempotency_keys` table (`app.core.models.IdempotencyKey`) via
  `app.core.idempotency` instead of a per-module table — see
  `app.modules.appointments.api.booking_routes` for the pattern this
  module's routes follow too.
- `onboarding_application_id`, `provider_id`, `patient_id`,
  `medication_catalogue_item_id`, prescription/payment/delivery/document
  IDs, etc. are stored as bare `UUID` columns with **no** foreign key
  constraint to another module's tables, per spec section 4.3 ("logical
  references to other modules") and this codebase's module-boundary rule.
- `pharmacy_orders.inventory_reservation_id` <-> `pharmacy_inventory_reservations.order_id`
  is a genuine circular reference (spec 22.19's closing `ALTER TABLE`).
  The `ForeignKey(..., use_alter=True)` below keeps SQLAlchemy's DDL
  sorter happy, and the constraint is created as a separate
  `op.create_foreign_key` in
  `alembic/versions/c4b1e07a92f3_pharmacy_order_inventory_reservation_fk.py`.
  That migration exists because the original Pharmacies migration omitted
  it, leaving the FK declared on the model but absent from the database —
  drift that made every autogenerate run propose creating it, and forced
  three later migrations to strip the proposal by hand. Model and database
  now agree; `alembic check` passes.

## Dormant, Orders-superseded tables — do not build on these

`MarketplaceCart`, `MarketplaceCartItem`, `PharmacyOrder`,
`PharmacyOrderItem`, `PharmacyOrderPrescription`,
`PharmacyOrderItemPrescriptionAllocation`, `PharmacyInventoryReservation`,
`PharmacyInventoryReservationItem`,
`PharmacyInventoryReservationAllocation`, `PharmacyOrderPaymentReference`,
`PharmacyOrderStatusHistory`, `PharmacyOrderCancellation`,
`PharmacyFulfilment`, `PharmacyFulfilmentItem`, and
`PharmacyFulfilmentBatchAllocation` are **migrated but dead**: no
repository, service, or route was ever built on any of them, and no code
anywhere has ever written a row to one. They are transcribed schema, not a
system.

The marketplace ordering they describe is implemented by the **Orders**
module (`app.modules.orders`) against its own fresh tables (`orders`,
`seller_orders`, `order_items`, `order_cancellations`, ...), which is what
the Orders spec's own section 2.8 prescribes for exactly this situation:
keep Pharmacies authoritative for listing, inventory, picking, packing,
dispensing, and branch fulfilment; give the order lifecycle to Orders;
prevent dual writers. Because nothing ever wrote to these tables there was
nothing to migrate or backfill.

What Orders *does* use from this module is real and live:
`pharmacy_listings`, `pharmacy_listing_prices`, `pharmacy_branches`,
`pharmacies`, `pharmacy_inventory_balances`, and
`pharmacy_inventory_movements` — read and written through Pharmacies' own
repositories by `app.modules.orders.infrastructure.pharmacies_adapter`.
Notably, stock reservation lives on `pharmacy_inventory_balances`'
`reserved_quantity`/`available_quantity`, **not** on
`PharmacyInventoryReservation`.

They are left in place rather than deleted: dropping fifteen tables from
another module's schema is a bigger unilateral change than documenting
them, and this repo has concurrent work in flight. But treat them as
deleted — if you find yourself reaching for one, you want the Orders
module. One name collision is already load-bearing:
`pharmacy_order_cancellations` owns the index name
`ix_order_cancellations_order`, so Orders' own equivalent had to be called
`ix_orders_cancellations_order`.

No ORM `relationship()` graph, same reasoning as every other module's
`models.py`: repositories query with explicit `select().join(...)` where
needed, and each model stays a self-contained mapping to its own table.
"""

from __future__ import annotations

import datetime
import uuid

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Computed,
    Date,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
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

_CLASSIFICATION_VALUES = "'OTC','PRESCRIPTION_ONLY','PHARMACIST_ONLY','CONTROLLED','NOT_FOR_MARKETPLACE'"
_MARKETPLACE_STATUS_VALUES = "'UNPUBLISHED','PUBLISHED','HIDDEN','REMOVED'"
_FULFILMENT_MODE_VALUES = "'COLLECTION','DELIVERY'"
_FULFILMENT_STATUS_VALUES = (
    "'NOT_STARTED','PICKING','PACKED','READY_FOR_COLLECTION','READY_FOR_DISPATCH',"
    "'DISPATCHED','PARTIALLY_FULFILLED','COLLECTED','DELIVERED','FAILED','RETURNED','CANCELLED'"
)
_COMPENSATION_STATUS_VALUES = "'NOT_REQUIRED','PENDING','COMPLETED','FAILED'"


# --- 22.2 / 22.3 / 22.4 — pharmacy, branch, staff -------------------------------


class Pharmacy(Base):
    __tablename__ = "pharmacies"

    id: Mapped[uuid.UUID] = uuid_pk()

    onboarding_application_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    onboarding_approval_reference: Mapped[str] = mapped_column(String(150), nullable=False)

    legal_name: Mapped[str] = mapped_column(String(255), nullable=False)
    trading_name: Mapped[str] = mapped_column(String(255), nullable=False)
    country_code: Mapped[str] = mapped_column(String(2), nullable=False)

    registration_number: Mapped[str | None] = mapped_column(String(180))
    licence_number: Mapped[str | None] = mapped_column(String(180))

    verification_status: Mapped[str] = mapped_column(String(50), nullable=False)
    operational_status: Mapped[str] = mapped_column(String(40), nullable=False, default="DRAFT")
    marketplace_status: Mapped[str] = mapped_column(String(40), nullable=False, default="UNPUBLISHED")

    customer_support_email: Mapped[str | None] = mapped_column(String(255))
    customer_support_number: Mapped[str | None] = mapped_column(String(30))
    marketplace_description: Mapped[str | None] = mapped_column(Text)
    logo_document_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))

    settlement_account_reference: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))

    approval_valid_until: Mapped[datetime.datetime | None] = mapped_column()

    regulatory_snapshot: Mapped[dict] = mapped_column(JSONB, nullable=False)

    activated_at: Mapped[datetime.datetime | None] = mapped_column()
    suspended_at: Mapped[datetime.datetime | None] = mapped_column()
    deactivated_at: Mapped[datetime.datetime | None] = mapped_column()

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now(), onupdate=func.now())
    deleted_at: Mapped[datetime.datetime | None] = mapped_column()

    version: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)

    __mapper_args__ = {"version_id_col": version}

    __table_args__ = (
        CheckConstraint(
            "verification_status IN "
            "('PENDING','VERIFIED','CONDITIONALLY_VERIFIED','REJECTED','SUSPENDED','EXPIRED','REVOKED')",
            name="pharmacy_verification_status_check",
        ),
        CheckConstraint(
            "operational_status IN ('DRAFT','INACTIVE','ACTIVE','SUSPENDED','DEACTIVATED','ARCHIVED')",
            name="pharmacy_operational_status_check",
        ),
        CheckConstraint(
            f"marketplace_status IN ({_MARKETPLACE_STATUS_VALUES})", name="pharmacy_marketplace_status_check"
        ),
        UniqueConstraint("onboarding_application_id", name="ux_pharmacies_onboarding_application"),
        UniqueConstraint("onboarding_approval_reference", name="ux_pharmacies_approval_reference"),
        Index(
            "ux_pharmacies_registration",
            "country_code",
            "registration_number",
            unique=True,
            postgresql_where=text("registration_number IS NOT NULL AND deleted_at IS NULL"),
        ),
        Index("ix_pharmacies_status", "verification_status", "operational_status", "marketplace_status"),
    )


class PharmacyBranch(Base):
    __tablename__ = "pharmacy_branches"

    id: Mapped[uuid.UUID] = uuid_pk()

    pharmacy_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("pharmacies.id"), nullable=False)

    branch_code: Mapped[str] = mapped_column(String(100), nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)

    branch_licence_reference: Mapped[str | None] = mapped_column(String(180))
    branch_approval_reference: Mapped[str | None] = mapped_column(String(180))
    approval_valid_until: Mapped[datetime.datetime | None] = mapped_column()

    status: Mapped[str] = mapped_column(String(40), nullable=False, default="DRAFT")
    marketplace_status: Mapped[str] = mapped_column(String(40), nullable=False, default="UNPUBLISHED")

    address_line_1: Mapped[str | None] = mapped_column(String(255))
    address_line_2: Mapped[str | None] = mapped_column(String(255))
    city: Mapped[str | None] = mapped_column(String(120))
    province: Mapped[str | None] = mapped_column(String(120))
    postal_code: Mapped[str | None] = mapped_column(String(30))
    country_code: Mapped[str] = mapped_column(String(2), nullable=False)

    latitude: Mapped[float | None] = mapped_column(Numeric(9, 6))
    longitude: Mapped[float | None] = mapped_column(Numeric(9, 6))
    timezone: Mapped[str] = mapped_column(String(80), nullable=False)

    contact_number: Mapped[str | None] = mapped_column(String(30))
    contact_email: Mapped[str | None] = mapped_column(String(255))

    operating_hours: Mapped[dict] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    service_zones: Mapped[list] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))

    collection_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    delivery_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    cold_chain_capable: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    controlled_medicine_capable: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    is_primary: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    activated_at: Mapped[datetime.datetime | None] = mapped_column()
    temporarily_closed_at: Mapped[datetime.datetime | None] = mapped_column()
    suspended_at: Mapped[datetime.datetime | None] = mapped_column()

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now(), onupdate=func.now())
    deleted_at: Mapped[datetime.datetime | None] = mapped_column()

    version: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)

    __mapper_args__ = {"version_id_col": version}

    __table_args__ = (
        CheckConstraint(
            "status IN ('DRAFT','ACTIVE','TEMPORARILY_CLOSED','SUSPENDED','DEACTIVATED','ARCHIVED')",
            name="pharmacy_branch_status_check",
        ),
        CheckConstraint(
            f"marketplace_status IN ({_MARKETPLACE_STATUS_VALUES})", name="pharmacy_branch_marketplace_status_check"
        ),
        CheckConstraint("latitude IS NULL OR latitude BETWEEN -90 AND 90", name="pharmacy_branch_latitude_check"),
        CheckConstraint("longitude IS NULL OR longitude BETWEEN -180 AND 180", name="pharmacy_branch_longitude_check"),
        UniqueConstraint("pharmacy_id", "branch_code", name="ux_pharmacy_branch_code"),
        Index(
            "ux_pharmacy_primary_branch",
            "pharmacy_id",
            unique=True,
            postgresql_where=text("is_primary = TRUE AND deleted_at IS NULL"),
        ),
        Index("ix_pharmacy_branches_status", "pharmacy_id", "status", "marketplace_status"),
        Index(
            "ix_pharmacy_branches_location",
            "country_code",
            "province",
            "city",
            postgresql_where=text("deleted_at IS NULL"),
        ),
    )


class PharmacyStaffAssignment(Base):
    __tablename__ = "pharmacy_staff_assignments"

    id: Mapped[uuid.UUID] = uuid_pk()

    pharmacy_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("pharmacies.id"), nullable=False)
    branch_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("pharmacy_branches.id"))

    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    provider_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))

    assignment_role: Mapped[str] = mapped_column(String(60), nullable=False)
    status: Mapped[str] = mapped_column(String(30), nullable=False, default="PENDING")

    effective_from: Mapped[datetime.date] = mapped_column(Date, nullable=False)
    effective_until: Mapped[datetime.date | None] = mapped_column(Date)

    assigned_by: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    assigned_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())

    ended_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    ended_at: Mapped[datetime.datetime | None] = mapped_column()
    end_reason: Mapped[str | None] = mapped_column(String(500))

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now(), onupdate=func.now())

    version: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)

    __mapper_args__ = {"version_id_col": version}

    __table_args__ = (
        CheckConstraint(
            "assignment_role IN ('PHARMACY_OWNER','PHARMACY_ADMIN','BRANCH_MANAGER','PHARMACIST',"
            "'INVENTORY_MANAGER','ORDER_FULFILMENT_AGENT','CUSTOMER_SUPPORT','FINANCE_VIEWER')",
            name="pharmacy_staff_role_check",
        ),
        CheckConstraint(
            "status IN ('PENDING','ACTIVE','SUSPENDED','ENDED','REVOKED')", name="pharmacy_staff_status_check"
        ),
        CheckConstraint(
            "effective_until IS NULL OR effective_until >= effective_from", name="pharmacy_staff_date_check"
        ),
        Index(
            "ux_pharmacy_active_staff_assignment",
            "pharmacy_id",
            text("COALESCE(branch_id, '00000000-0000-0000-0000-000000000000'::uuid)"),
            "user_id",
            "assignment_role",
            unique=True,
            postgresql_where=text("status IN ('PENDING','ACTIVE','SUSPENDED')"),
        ),
        Index("ix_pharmacy_staff_user", "user_id", "status"),
        Index("ix_pharmacy_staff_branch", "branch_id", "assignment_role", "status"),
    )


# --- 22.5 / 22.6 — listings, prices ----------------------------------------------


class PharmacyListing(Base):
    __tablename__ = "pharmacy_listings"

    id: Mapped[uuid.UUID] = uuid_pk()

    pharmacy_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("pharmacies.id"), nullable=False)
    branch_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("pharmacy_branches.id"), nullable=False)

    medication_catalogue_item_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    medication_catalogue_version: Mapped[int] = mapped_column(BigInteger, nullable=False)

    seller_sku: Mapped[str] = mapped_column(String(150), nullable=False)

    sale_unit_code: Mapped[str] = mapped_column(String(80), nullable=False)
    units_per_sale_unit: Mapped[float] = mapped_column(_QTY, nullable=False, default=1)

    prescription_classification: Mapped[str] = mapped_column(String(50), nullable=False)
    controlled_medicine: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    status: Mapped[str] = mapped_column(String(40), nullable=False, default="DRAFT")
    moderation_status: Mapped[str] = mapped_column(String(40), nullable=False, default="PENDING")

    publicly_visible: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    collection_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    delivery_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    maximum_quantity_per_order: Mapped[float | None] = mapped_column(_QTY)

    pharmacy_notes: Mapped[str | None] = mapped_column(Text)

    catalogue_snapshot: Mapped[dict] = mapped_column(JSONB, nullable=False)
    restriction_snapshot: Mapped[dict] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))

    activated_at: Mapped[datetime.datetime | None] = mapped_column()
    deactivated_at: Mapped[datetime.datetime | None] = mapped_column()
    recalled_at: Mapped[datetime.datetime | None] = mapped_column()

    created_by: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    updated_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now(), onupdate=func.now())
    deleted_at: Mapped[datetime.datetime | None] = mapped_column()

    version: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)

    __mapper_args__ = {"version_id_col": version}

    __table_args__ = (
        CheckConstraint(
            f"prescription_classification IN ({_CLASSIFICATION_VALUES})", name="pharmacy_listing_classification_check"
        ),
        CheckConstraint(
            "status IN ('DRAFT','PENDING_REVIEW','ACTIVE','INACTIVE','SUSPENDED','RECALLED','ARCHIVED')",
            name="pharmacy_listing_status_check",
        ),
        CheckConstraint(
            "moderation_status IN ('NOT_REQUIRED','PENDING','APPROVED','REJECTED','CHANGES_REQUIRED')",
            name="pharmacy_listing_moderation_check",
        ),
        CheckConstraint("units_per_sale_unit > 0", name="pharmacy_listing_units_check"),
        CheckConstraint(
            "maximum_quantity_per_order IS NULL OR maximum_quantity_per_order > 0",
            name="pharmacy_listing_max_order_check",
        ),
        UniqueConstraint("branch_id", "seller_sku", name="ux_pharmacy_listing_sku"),
        Index(
            "ux_pharmacy_listing_offer",
            "branch_id",
            "medication_catalogue_item_id",
            "sale_unit_code",
            "units_per_sale_unit",
            unique=True,
            postgresql_where=text("deleted_at IS NULL AND status <> 'ARCHIVED'"),
        ),
        Index(
            "ix_pharmacy_listings_public",
            "status",
            "publicly_visible",
            "prescription_classification",
            postgresql_where=text("deleted_at IS NULL"),
        ),
        Index("ix_pharmacy_listings_catalogue", "medication_catalogue_item_id", "status"),
    )


class PharmacyListingPrice(Base):
    __tablename__ = "pharmacy_listing_prices"

    id: Mapped[uuid.UUID] = uuid_pk()

    listing_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("pharmacy_listings.id"), nullable=False
    )

    amount: Mapped[float] = mapped_column(_MONEY, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)

    tax_class_code: Mapped[str | None] = mapped_column(String(100))
    tax_included: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    effective_from: Mapped[datetime.datetime] = mapped_column(nullable=False)
    effective_until: Mapped[datetime.datetime | None] = mapped_column()
    is_current: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    reason_code: Mapped[str] = mapped_column(String(120), nullable=False)

    created_by: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())

    __table_args__ = (
        CheckConstraint("amount >= 0", name="pharmacy_listing_price_amount_check"),
        CheckConstraint(
            "effective_until IS NULL OR effective_until > effective_from", name="pharmacy_listing_price_date_check"
        ),
        Index(
            "ux_pharmacy_listing_current_price",
            "listing_id",
            "currency",
            unique=True,
            postgresql_where=text("is_current = TRUE"),
        ),
        Index("ix_pharmacy_listing_price_history", "listing_id", text("effective_from DESC")),
    )


# --- 22.7 / 22.8 / 22.9 — inventory ----------------------------------------------


class PharmacyInventoryBalance(Base):
    __tablename__ = "pharmacy_inventory_balances"

    listing_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("pharmacy_listings.id"), primary_key=True
    )

    pharmacy_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("pharmacies.id"), nullable=False)
    branch_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("pharmacy_branches.id"), nullable=False)

    quantity_unit_code: Mapped[str] = mapped_column(String(80), nullable=False)

    on_hand_quantity: Mapped[float] = mapped_column(_QTY, nullable=False, default=0)
    reserved_quantity: Mapped[float] = mapped_column(_QTY, nullable=False, default=0)
    quarantined_quantity: Mapped[float] = mapped_column(_QTY, nullable=False, default=0)

    available_quantity: Mapped[float] = mapped_column(
        _QTY, Computed("on_hand_quantity - reserved_quantity - quarantined_quantity", persisted=True)
    )

    reorder_level: Mapped[float | None] = mapped_column(_QTY)

    last_reconciled_at: Mapped[datetime.datetime | None] = mapped_column()
    last_movement_at: Mapped[datetime.datetime | None] = mapped_column()
    updated_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now(), onupdate=func.now())

    version: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)

    __mapper_args__ = {"version_id_col": version}

    __table_args__ = (
        CheckConstraint(
            "on_hand_quantity >= 0 AND reserved_quantity >= 0 AND quarantined_quantity >= 0 "
            "AND reserved_quantity + quarantined_quantity <= on_hand_quantity",
            name="pharmacy_inventory_balance_check",
        ),
        CheckConstraint("reorder_level IS NULL OR reorder_level >= 0", name="pharmacy_inventory_reorder_check"),
        Index("ix_pharmacy_inventory_branch", "branch_id", "available_quantity"),
        Index(
            "ix_pharmacy_inventory_low_stock",
            "branch_id",
            "reorder_level",
            "available_quantity",
            postgresql_where=text("reorder_level IS NOT NULL"),
        ),
    )


class PharmacyInventoryBatch(Base):
    __tablename__ = "pharmacy_inventory_batches"

    id: Mapped[uuid.UUID] = uuid_pk()

    listing_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("pharmacy_listings.id"), nullable=False
    )
    pharmacy_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("pharmacies.id"), nullable=False)
    branch_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("pharmacy_branches.id"), nullable=False)

    batch_number: Mapped[str] = mapped_column(String(180), nullable=False)
    product_expiry_date: Mapped[datetime.date] = mapped_column(Date, nullable=False)
    received_date: Mapped[datetime.date | None] = mapped_column(Date)

    supplier_reference: Mapped[str | None] = mapped_column(String(255))
    storage_condition_code: Mapped[str | None] = mapped_column(String(100))

    on_hand_quantity: Mapped[float] = mapped_column(_QTY, nullable=False, default=0)
    reserved_quantity: Mapped[float] = mapped_column(_QTY, nullable=False, default=0)
    quarantined_quantity: Mapped[float] = mapped_column(_QTY, nullable=False, default=0)

    available_quantity: Mapped[float] = mapped_column(
        _QTY, Computed("on_hand_quantity - reserved_quantity - quarantined_quantity", persisted=True)
    )

    status: Mapped[str] = mapped_column(String(30), nullable=False, default="AVAILABLE")

    quarantine_reason_code: Mapped[str | None] = mapped_column(String(120))
    recall_reference: Mapped[str | None] = mapped_column(String(255))

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now(), onupdate=func.now())

    version: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)

    __mapper_args__ = {"version_id_col": version}

    __table_args__ = (
        CheckConstraint(
            "status IN ('AVAILABLE','QUARANTINED','RECALLED','EXPIRED','DEPLETED','DISPOSED')",
            name="pharmacy_batch_status_check",
        ),
        CheckConstraint(
            "on_hand_quantity >= 0 AND reserved_quantity >= 0 AND quarantined_quantity >= 0 "
            "AND reserved_quantity + quarantined_quantity <= on_hand_quantity",
            name="pharmacy_batch_balance_check",
        ),
        UniqueConstraint("listing_id", "batch_number", "product_expiry_date", name="ux_pharmacy_inventory_batch"),
        Index("ix_pharmacy_batches_fefo", "listing_id", "status", "product_expiry_date"),
        Index(
            "ix_pharmacy_batches_expiry", "status", "product_expiry_date", postgresql_where=text("status = 'AVAILABLE'")
        ),
    )


class PharmacyInventoryMovement(Base):
    __tablename__ = "pharmacy_inventory_movements"

    id: Mapped[uuid.UUID] = uuid_pk()

    pharmacy_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("pharmacies.id"), nullable=False)
    branch_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("pharmacy_branches.id"), nullable=False)
    listing_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("pharmacy_listings.id"), nullable=False
    )
    batch_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("pharmacy_inventory_batches.id"))

    movement_type: Mapped[str] = mapped_column(String(50), nullable=False)

    on_hand_delta: Mapped[float] = mapped_column(_QTY, nullable=False, default=0)
    reserved_delta: Mapped[float] = mapped_column(_QTY, nullable=False, default=0)
    quarantined_delta: Mapped[float] = mapped_column(_QTY, nullable=False, default=0)

    quantity_unit_code: Mapped[str] = mapped_column(String(80), nullable=False)

    source_type: Mapped[str] = mapped_column(String(80), nullable=False)
    source_reference: Mapped[str | None] = mapped_column(String(255))

    reason_code: Mapped[str] = mapped_column(String(120), nullable=False)
    comments: Mapped[str | None] = mapped_column(Text)

    performed_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    request_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    correlation_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))

    occurred_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())

    __table_args__ = (
        CheckConstraint(
            "movement_type IN ('RECEIPT','SALE','RETURN_TO_STOCK','CUSTOMER_RETURN_QUARANTINE','ADJUSTMENT_IN',"
            "'ADJUSTMENT_OUT','TRANSFER_IN','TRANSFER_OUT','RESERVATION','RESERVATION_RELEASE','QUARANTINE',"
            "'QUARANTINE_RELEASE','EXPIRY','RECALL','DAMAGE','DISPOSAL','RECONCILIATION')",
            name="pharmacy_inventory_movement_type_check",
        ),
        CheckConstraint(
            "on_hand_delta <> 0 OR reserved_delta <> 0 OR quarantined_delta <> 0",
            name="pharmacy_inventory_movement_nonzero_check",
        ),
        Index("ix_inventory_movements_listing", "listing_id", text("occurred_at DESC")),
        Index("ix_inventory_movements_source", "source_type", "source_reference"),
        Index("ix_inventory_movements_correlation", "correlation_id"),
    )


# --- 22.10 / 22.11 — catalogue import ---------------------------------------------


class PharmacyCatalogueImportJob(Base):
    __tablename__ = "pharmacy_catalogue_import_jobs"

    id: Mapped[uuid.UUID] = uuid_pk()

    pharmacy_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("pharmacies.id"), nullable=False)
    branch_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("pharmacy_branches.id"), nullable=False)

    document_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    file_checksum: Mapped[str | None] = mapped_column(String(255))

    import_type: Mapped[str] = mapped_column(String(60), nullable=False)
    mode: Mapped[str] = mapped_column(String(30), nullable=False)
    status: Mapped[str] = mapped_column(String(40), nullable=False, default="PENDING_UPLOAD")

    total_rows: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    valid_rows: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    warning_rows: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error_rows: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    error_report_document_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))

    idempotency_key: Mapped[str | None] = mapped_column(String(255))
    request_hash: Mapped[str | None] = mapped_column(String(255))

    submitted_by: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    submitted_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())

    processing_started_at: Mapped[datetime.datetime | None] = mapped_column()
    validated_at: Mapped[datetime.datetime | None] = mapped_column()
    committed_at: Mapped[datetime.datetime | None] = mapped_column()
    failed_at: Mapped[datetime.datetime | None] = mapped_column()

    last_error_code: Mapped[str | None] = mapped_column(String(120))
    last_error_message: Mapped[str | None] = mapped_column(String(500))

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now(), onupdate=func.now())

    version: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)

    __mapper_args__ = {"version_id_col": version}

    __table_args__ = (
        CheckConstraint(
            "import_type IN ('LISTINGS','PRICES','STOCK','LISTING_PRICE_AND_STOCK')", name="pharmacy_import_type_check"
        ),
        CheckConstraint("mode IN ('VALIDATE_ONLY','UPSERT')", name="pharmacy_import_mode_check"),
        CheckConstraint(
            "status IN ('PENDING_UPLOAD','UPLOADED','SCANNING','QUEUED','VALIDATING','VALIDATED','COMMITTING',"
            "'COMPLETED','FAILED','CANCELLED')",
            name="pharmacy_import_status_check",
        ),
        CheckConstraint(
            "total_rows >= 0 AND valid_rows >= 0 AND warning_rows >= 0 AND error_rows >= 0",
            name="pharmacy_import_counts_check",
        ),
        Index(
            "ux_pharmacy_import_idempotency",
            "submitted_by",
            "idempotency_key",
            unique=True,
            postgresql_where=text("idempotency_key IS NOT NULL"),
        ),
        Index("ix_pharmacy_import_jobs_status", "status", "submitted_at"),
    )


class PharmacyCatalogueImportRow(Base):
    __tablename__ = "pharmacy_catalogue_import_rows"

    id: Mapped[uuid.UUID] = uuid_pk()

    import_job_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("pharmacy_catalogue_import_jobs.id"), nullable=False
    )

    row_number: Mapped[int] = mapped_column(Integer, nullable=False)
    row_hash: Mapped[str] = mapped_column(String(255), nullable=False)

    parsed_data: Mapped[dict | None] = mapped_column(JSONB)

    validation_status: Mapped[str] = mapped_column(String(30), nullable=False, default="PENDING")
    validation_errors: Mapped[list | dict | None] = mapped_column(JSONB)
    validation_warnings: Mapped[list | dict | None] = mapped_column(JSONB)

    resulting_listing_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("pharmacy_listings.id")
    )

    committed_at: Mapped[datetime.datetime | None] = mapped_column()

    __table_args__ = (
        CheckConstraint(
            "validation_status IN ('PENDING','VALID','VALID_WITH_WARNINGS','INVALID','COMMITTED','SKIPPED')",
            name="pharmacy_import_row_status_check",
        ),
        UniqueConstraint("import_job_id", "row_number", name="ux_pharmacy_import_row"),
        Index("ix_pharmacy_import_rows_status", "import_job_id", "validation_status"),
    )


# --- 22.12 / 22.13 — marketplace cart ---------------------------------------------


class MarketplaceCart(Base):
    __tablename__ = "marketplace_carts"

    id: Mapped[uuid.UUID] = uuid_pk()

    customer_user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    patient_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    dependant_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))

    guest_session_hash: Mapped[str | None] = mapped_column(String(255))

    pharmacy_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("pharmacies.id"), nullable=False)
    branch_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("pharmacy_branches.id"), nullable=False)

    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    order_type: Mapped[str] = mapped_column(String(30), nullable=False, default="OTC")
    status: Mapped[str] = mapped_column(String(30), nullable=False, default="ACTIVE")

    fulfilment_mode: Mapped[str | None] = mapped_column(String(30))
    delivery_address_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    delivery_quote_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))

    estimated_subtotal: Mapped[float] = mapped_column(_MONEY, nullable=False, default=0)
    estimated_discount: Mapped[float] = mapped_column(_MONEY, nullable=False, default=0)
    estimated_tax: Mapped[float] = mapped_column(_MONEY, nullable=False, default=0)
    estimated_delivery_fee: Mapped[float] = mapped_column(_MONEY, nullable=False, default=0)
    estimated_total: Mapped[float] = mapped_column(_MONEY, nullable=False, default=0)

    expires_at: Mapped[datetime.datetime] = mapped_column(nullable=False)
    converted_order_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now(), onupdate=func.now())

    version: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)

    __mapper_args__ = {"version_id_col": version}

    __table_args__ = (
        CheckConstraint(
            "customer_user_id IS NOT NULL OR guest_session_hash IS NOT NULL", name="marketplace_cart_owner_check"
        ),
        CheckConstraint("order_type IN ('OTC','PRESCRIPTION_ONLY','MIXED')", name="marketplace_cart_type_check"),
        CheckConstraint(
            "status IN ('ACTIVE','CHECKOUT_IN_PROGRESS','CONVERTED','EXPIRED','ABANDONED')",
            name="marketplace_cart_status_check",
        ),
        CheckConstraint(
            f"fulfilment_mode IS NULL OR fulfilment_mode IN ({_FULFILMENT_MODE_VALUES})",
            name="marketplace_cart_fulfilment_check",
        ),
        CheckConstraint(
            "estimated_subtotal >= 0 AND estimated_discount >= 0 AND estimated_tax >= 0 "
            "AND estimated_delivery_fee >= 0 AND estimated_total >= 0",
            name="marketplace_cart_amount_check",
        ),
        Index(
            "ix_marketplace_carts_customer",
            "customer_user_id",
            "status",
            text("updated_at DESC"),
            postgresql_where=text("customer_user_id IS NOT NULL"),
        ),
        Index(
            "ix_marketplace_carts_expiry",
            "status",
            "expires_at",
            postgresql_where=text("status IN ('ACTIVE', 'CHECKOUT_IN_PROGRESS')"),
        ),
    )


class MarketplaceCartItem(Base):
    __tablename__ = "marketplace_cart_items"

    id: Mapped[uuid.UUID] = uuid_pk()

    cart_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("marketplace_carts.id"), nullable=False)
    listing_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("pharmacy_listings.id"), nullable=False
    )

    quantity: Mapped[float] = mapped_column(_QTY, nullable=False)
    quantity_unit_code: Mapped[str] = mapped_column(String(80), nullable=False)

    prescription_required: Mapped[bool] = mapped_column(Boolean, nullable=False)

    estimated_unit_price: Mapped[float | None] = mapped_column(_MONEY)
    estimated_currency: Mapped[str | None] = mapped_column(String(3))

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now(), onupdate=func.now())

    version: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)

    __mapper_args__ = {"version_id_col": version}

    __table_args__ = (
        CheckConstraint("quantity > 0", name="marketplace_cart_item_quantity_check"),
        CheckConstraint(
            "estimated_unit_price IS NULL OR estimated_unit_price >= 0", name="marketplace_cart_item_price_check"
        ),
        UniqueConstraint("cart_id", "listing_id", name="ux_marketplace_cart_item"),
        Index("ix_marketplace_cart_items_cart", "cart_id"),
    )


# --- 22.14 / 22.15 — orders ---------------------------------------------------------


class PharmacyOrder(Base):
    __tablename__ = "pharmacy_orders"

    id: Mapped[uuid.UUID] = uuid_pk()

    order_number: Mapped[str] = mapped_column(String(80), nullable=False, unique=True)

    source_cart_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("marketplace_carts.id"), nullable=False, unique=True
    )

    pharmacy_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("pharmacies.id"), nullable=False)
    branch_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("pharmacy_branches.id"), nullable=False)

    customer_user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    patient_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    dependant_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    guest_checkout_reference: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))

    order_type: Mapped[str] = mapped_column(String(30), nullable=False)

    order_status: Mapped[str] = mapped_column(String(50), nullable=False, default="CREATED")
    prescription_status: Mapped[str] = mapped_column(String(50), nullable=False, default="NOT_REQUIRED")
    payment_status: Mapped[str] = mapped_column(String(40), nullable=False, default="NOT_REQUIRED")
    fulfilment_status: Mapped[str] = mapped_column(String(50), nullable=False, default="NOT_STARTED")

    currency: Mapped[str] = mapped_column(String(3), nullable=False)

    subtotal_amount: Mapped[float] = mapped_column(_MONEY, nullable=False)
    discount_amount: Mapped[float] = mapped_column(_MONEY, nullable=False, default=0)
    tax_amount: Mapped[float] = mapped_column(_MONEY, nullable=False, default=0)
    delivery_fee_amount: Mapped[float] = mapped_column(_MONEY, nullable=False, default=0)
    service_fee_amount: Mapped[float] = mapped_column(_MONEY, nullable=False, default=0)
    total_amount: Mapped[float] = mapped_column(_MONEY, nullable=False)

    fulfilment_mode: Mapped[str] = mapped_column(String(30), nullable=False)

    inventory_reservation_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(
            "pharmacy_inventory_reservations.id", use_alter=True, name="fk_pharmacy_order_inventory_reservation"
        ),
    )
    reservation_expires_at: Mapped[datetime.datetime | None] = mapped_column()

    delivery_address_reference: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    delivery_address_snapshot_encrypted: Mapped[bytes | None] = mapped_column(LargeBinary)
    customer_contact_snapshot_encrypted: Mapped[bytes | None] = mapped_column(LargeBinary)
    delivery_quote_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    shipment_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))

    pharmacy_snapshot: Mapped[dict] = mapped_column(JSONB, nullable=False)
    branch_snapshot: Mapped[dict] = mapped_column(JSONB, nullable=False)
    pricing_snapshot: Mapped[dict] = mapped_column(JSONB, nullable=False)
    tax_snapshot: Mapped[dict] = mapped_column(JSONB, nullable=False)
    promotion_snapshot: Mapped[dict] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    cancellation_policy_snapshot: Mapped[dict] = mapped_column(JSONB, nullable=False)
    fulfilment_policy_snapshot: Mapped[dict] = mapped_column(JSONB, nullable=False)

    confirmed_at: Mapped[datetime.datetime | None] = mapped_column()
    completed_at: Mapped[datetime.datetime | None] = mapped_column()
    cancelled_at: Mapped[datetime.datetime | None] = mapped_column()
    expired_at: Mapped[datetime.datetime | None] = mapped_column()

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now(), onupdate=func.now())

    version: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)

    __mapper_args__ = {"version_id_col": version}

    __table_args__ = (
        CheckConstraint(
            "customer_user_id IS NOT NULL OR guest_checkout_reference IS NOT NULL", name="pharmacy_order_customer_check"
        ),
        CheckConstraint("order_type IN ('OTC','PRESCRIPTION_ONLY','MIXED')", name="pharmacy_order_type_check"),
        CheckConstraint(
            "order_status IN ('CREATED','PENDING_PRESCRIPTION_REVIEW','CLARIFICATION_REQUIRED','PENDING_PAYMENT',"
            "'PAYMENT_PROCESSING','CONFIRMED','PROCESSING','COMPLETED','CANCELLED','EXPIRED','REJECTED')",
            name="pharmacy_order_status_check",
        ),
        CheckConstraint(
            "prescription_status IN ('NOT_REQUIRED','REQUIRED','SUBMITTED','UNDER_REVIEW','CLARIFICATION_REQUIRED',"
            "'APPROVED','REJECTED','CLAIMED','DISPENSED','RELEASED')",
            name="pharmacy_order_prescription_status_check",
        ),
        CheckConstraint(
            "payment_status IN ('NOT_REQUIRED','PENDING','AUTHORISED','PAID','FAILED','CANCELLED','REFUND_PENDING',"
            "'PARTIALLY_REFUNDED','REFUNDED')",
            name="pharmacy_order_payment_status_check",
        ),
        CheckConstraint(
            f"fulfilment_status IN ({_FULFILMENT_STATUS_VALUES})", name="pharmacy_order_fulfilment_status_check"
        ),
        CheckConstraint(f"fulfilment_mode IN ({_FULFILMENT_MODE_VALUES})", name="pharmacy_order_fulfilment_mode_check"),
        CheckConstraint(
            "subtotal_amount >= 0 AND discount_amount >= 0 AND tax_amount >= 0 AND delivery_fee_amount >= 0 "
            "AND service_fee_amount >= 0 AND total_amount >= 0",
            name="pharmacy_order_amount_check",
        ),
        CheckConstraint(
            "order_type = 'OTC' OR (customer_user_id IS NOT NULL AND patient_id IS NOT NULL)",
            name="pharmacy_order_rx_customer_check",
        ),
        Index(
            "ix_pharmacy_orders_customer",
            "customer_user_id",
            text("created_at DESC"),
            postgresql_where=text("customer_user_id IS NOT NULL"),
        ),
        Index("ix_pharmacy_orders_branch_queue", "branch_id", "order_status", "prescription_status", "created_at"),
        Index(
            "ix_pharmacy_orders_reservation_expiry",
            "order_status",
            "reservation_expires_at",
            postgresql_where=text(
                "order_status IN ('CREATED','PENDING_PRESCRIPTION_REVIEW','CLARIFICATION_REQUIRED',"
                "'PENDING_PAYMENT','PAYMENT_PROCESSING')"
            ),
        ),
        Index("ix_pharmacy_orders_shipment", "shipment_id", postgresql_where=text("shipment_id IS NOT NULL")),
    )


class PharmacyOrderItem(Base):
    __tablename__ = "pharmacy_order_items"

    id: Mapped[uuid.UUID] = uuid_pk()

    order_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("pharmacy_orders.id"), nullable=False)
    listing_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("pharmacy_listings.id"), nullable=False
    )

    medication_catalogue_item_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    medication_catalogue_version: Mapped[int] = mapped_column(BigInteger, nullable=False)

    seller_sku: Mapped[str] = mapped_column(String(150), nullable=False)

    prescription_classification: Mapped[str] = mapped_column(String(50), nullable=False)
    prescription_required: Mapped[bool] = mapped_column(Boolean, nullable=False)

    ordered_quantity: Mapped[float] = mapped_column(_QTY, nullable=False)
    approved_quantity: Mapped[float] = mapped_column(_QTY, nullable=False, default=0)
    rejected_quantity: Mapped[float] = mapped_column(_QTY, nullable=False, default=0)
    fulfilled_quantity: Mapped[float] = mapped_column(_QTY, nullable=False, default=0)
    cancelled_quantity: Mapped[float] = mapped_column(_QTY, nullable=False, default=0)
    quantity_unit_code: Mapped[str] = mapped_column(String(80), nullable=False)

    inventory_units_per_sale_unit: Mapped[float] = mapped_column(_QTY, nullable=False)
    inventory_quantity_unit_code: Mapped[str] = mapped_column(String(80), nullable=False)

    clinical_units_per_sale_unit: Mapped[float | None] = mapped_column(_QTY)
    clinical_quantity_unit_code: Mapped[str | None] = mapped_column(String(80))

    unit_price: Mapped[float] = mapped_column(_MONEY, nullable=False)
    discount_amount: Mapped[float] = mapped_column(_MONEY, nullable=False, default=0)
    tax_amount: Mapped[float] = mapped_column(_MONEY, nullable=False, default=0)
    line_total: Mapped[float] = mapped_column(_MONEY, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)

    medicine_snapshot: Mapped[dict] = mapped_column(JSONB, nullable=False)
    listing_snapshot: Mapped[dict] = mapped_column(JSONB, nullable=False)
    price_snapshot: Mapped[dict] = mapped_column(JSONB, nullable=False)
    restriction_snapshot: Mapped[dict] = mapped_column(JSONB, nullable=False)
    unit_conversion_snapshot: Mapped[dict] = mapped_column(JSONB, nullable=False)

    original_order_item_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("pharmacy_order_items.id")
    )

    substitution_status: Mapped[str | None] = mapped_column(String(40))
    substitution_reference: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now(), onupdate=func.now())

    version: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)

    __mapper_args__ = {"version_id_col": version}

    __table_args__ = (
        CheckConstraint(
            f"prescription_classification IN ({_CLASSIFICATION_VALUES})",
            name="pharmacy_order_item_classification_check",
        ),
        CheckConstraint(
            "ordered_quantity > 0 AND approved_quantity >= 0 AND rejected_quantity >= 0 AND fulfilled_quantity >= 0 "
            "AND cancelled_quantity >= 0 AND approved_quantity + rejected_quantity <= ordered_quantity "
            "AND fulfilled_quantity + cancelled_quantity <= approved_quantity AND inventory_units_per_sale_unit > 0",
            name="pharmacy_order_item_quantity_check",
        ),
        CheckConstraint(
            "(clinical_units_per_sale_unit IS NULL AND clinical_quantity_unit_code IS NULL) "
            "OR (clinical_units_per_sale_unit > 0 AND clinical_quantity_unit_code IS NOT NULL)",
            name="pharmacy_order_item_clinical_unit_check",
        ),
        CheckConstraint(
            "unit_price >= 0 AND discount_amount >= 0 AND tax_amount >= 0 AND line_total >= 0",
            name="pharmacy_order_item_amount_check",
        ),
        CheckConstraint(
            "substitution_status IS NULL OR substitution_status IN "
            "('PROPOSED','PENDING_APPROVAL','APPROVED','REJECTED','APPLIED')",
            name="pharmacy_order_item_substitution_check",
        ),
        UniqueConstraint("order_id", "listing_id", name="ux_pharmacy_order_listing"),
        Index("ix_pharmacy_order_items_order", "order_id"),
        Index("ix_pharmacy_order_items_catalogue", "medication_catalogue_item_id", text("created_at DESC")),
    )


# --- 22.16 / 22.17 / 22.18 — prescription coordination -----------------------------


class PharmacyExternalPrescriptionSubmission(Base):
    __tablename__ = "pharmacy_external_prescription_submissions"

    id: Mapped[uuid.UUID] = uuid_pk()

    cart_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("marketplace_carts.id"))
    order_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("pharmacy_orders.id"))

    patient_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    submitted_by_user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)

    document_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    document_hash: Mapped[str] = mapped_column(String(255), nullable=False)

    external_intake_reference: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))

    processing_status: Mapped[str] = mapped_column(String(40), nullable=False, default="PENDING_UPLOAD")
    review_status: Mapped[str] = mapped_column(String(40), nullable=False, default="NOT_STARTED")

    source_country_code: Mapped[str | None] = mapped_column(String(2))

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now(), onupdate=func.now())

    __table_args__ = (
        CheckConstraint(
            "processing_status IN ('PENDING_UPLOAD','UPLOADED','SCANNING','AVAILABLE','REJECTED')",
            name="external_prescription_processing_check",
        ),
        CheckConstraint(
            "review_status IN "
            "('NOT_STARTED','PENDING','IN_REVIEW','APPROVED','REJECTED','CLARIFICATION_REQUIRED','EXPIRED')",
            name="external_prescription_review_check",
        ),
        Index("ix_external_prescriptions_document_hash", "document_hash", text("created_at DESC")),
        Index("ix_external_prescriptions_order", "order_id", postgresql_where=text("order_id IS NOT NULL")),
    )


class PharmacyOrderPrescription(Base):
    __tablename__ = "pharmacy_order_prescriptions"

    id: Mapped[uuid.UUID] = uuid_pk()

    order_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("pharmacy_orders.id"), nullable=False)

    source_type: Mapped[str] = mapped_column(String(40), nullable=False)

    prescription_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    external_submission_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("pharmacy_external_prescription_submissions.id")
    )

    access_grant_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    pharmacy_review_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    clarification_case_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    dispense_claim_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    dispensation_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))

    coordination_status: Mapped[str] = mapped_column(String(50), nullable=False, default="SUBMITTED")

    last_verified_at: Mapped[datetime.datetime | None] = mapped_column()
    claim_expires_at: Mapped[datetime.datetime | None] = mapped_column()

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now(), onupdate=func.now())

    version: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)

    __mapper_args__ = {"version_id_col": version}

    __table_args__ = (
        CheckConstraint(
            "source_type IN ('PLATFORM_E_PRESCRIPTION','EXTERNAL_PRESCRIPTION')", name="order_prescription_source_check"
        ),
        CheckConstraint(
            "(source_type = 'PLATFORM_E_PRESCRIPTION' AND prescription_id IS NOT NULL AND external_submission_id IS "
            "NULL) "
            "OR (source_type = 'EXTERNAL_PRESCRIPTION' AND prescription_id IS NULL AND external_submission_id IS NOT "
            "NULL)",
            name="order_prescription_reference_check",
        ),
        CheckConstraint(
            "coordination_status IN ('SUBMITTED','UNDER_REVIEW','CLARIFICATION_REQUIRED','APPROVED','REJECTED',"
            "'CLAIMED','DISPENSED','RELEASED')",
            name="order_prescription_coordination_check",
        ),
        Index(
            "ux_order_platform_prescription",
            "order_id",
            "prescription_id",
            unique=True,
            postgresql_where=text("prescription_id IS NOT NULL"),
        ),
        Index(
            "ux_order_external_prescription",
            "order_id",
            "external_submission_id",
            unique=True,
            postgresql_where=text("external_submission_id IS NOT NULL"),
        ),
        Index(
            "ix_order_prescription_claim", "dispense_claim_id", postgresql_where=text("dispense_claim_id IS NOT NULL")
        ),
    )


class PharmacyOrderItemPrescriptionAllocation(Base):
    __tablename__ = "pharmacy_order_item_prescription_allocations"

    id: Mapped[uuid.UUID] = uuid_pk()

    order_item_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("pharmacy_order_items.id"), nullable=False
    )
    order_prescription_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("pharmacy_order_prescriptions.id"), nullable=False
    )

    prescription_item_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    external_prescription_item_reference: Mapped[str | None] = mapped_column(String(255))

    authorised_quantity: Mapped[float] = mapped_column(_QTY, nullable=False)
    quantity_unit_code: Mapped[str] = mapped_column(String(80), nullable=False)

    substitution_reference: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())

    __table_args__ = (
        CheckConstraint("authorised_quantity > 0", name="order_item_prescription_quantity_check"),
        CheckConstraint(
            "prescription_item_id IS NOT NULL OR external_prescription_item_reference IS NOT NULL",
            name="order_item_prescription_reference_check",
        ),
        UniqueConstraint("order_item_id", "order_prescription_id", name="ux_order_item_prescription_allocation"),
        Index("ix_order_item_prescription_source", "order_prescription_id"),
    )


# --- 22.19 / 22.20 / 22.21 — inventory reservations ---------------------------------


class PharmacyInventoryReservation(Base):
    __tablename__ = "pharmacy_inventory_reservations"

    id: Mapped[uuid.UUID] = uuid_pk()

    pharmacy_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("pharmacies.id"), nullable=False)
    branch_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("pharmacy_branches.id"), nullable=False)

    cart_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("marketplace_carts.id"))
    order_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("pharmacy_orders.id"))

    status: Mapped[str] = mapped_column(String(30), nullable=False, default="ACTIVE")
    expires_at: Mapped[datetime.datetime] = mapped_column(nullable=False)

    idempotency_key: Mapped[str | None] = mapped_column(String(255))
    request_hash: Mapped[str | None] = mapped_column(String(255))

    consumed_at: Mapped[datetime.datetime | None] = mapped_column()
    released_at: Mapped[datetime.datetime | None] = mapped_column()

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now(), onupdate=func.now())

    version: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)

    __mapper_args__ = {"version_id_col": version}

    __table_args__ = (
        CheckConstraint(
            "cart_id IS NOT NULL OR order_id IS NOT NULL", name="pharmacy_inventory_reservation_owner_check"
        ),
        CheckConstraint(
            "status IN ('ACTIVE','PARTIALLY_CONSUMED','CONSUMED','RELEASED','EXPIRED','CANCELLED','INVALIDATED')",
            name="pharmacy_inventory_reservation_status_check",
        ),
        Index(
            "ux_inventory_reservation_idempotency",
            "branch_id",
            "idempotency_key",
            unique=True,
            postgresql_where=text("idempotency_key IS NOT NULL"),
        ),
        Index(
            "ux_active_order_inventory_reservation",
            "order_id",
            unique=True,
            postgresql_where=text("order_id IS NOT NULL AND status IN ('ACTIVE', 'PARTIALLY_CONSUMED')"),
        ),
        Index(
            "ix_inventory_reservations_expiry",
            "status",
            "expires_at",
            postgresql_where=text("status IN ('ACTIVE', 'PARTIALLY_CONSUMED')"),
        ),
    )


class PharmacyInventoryReservationItem(Base):
    __tablename__ = "pharmacy_inventory_reservation_items"

    id: Mapped[uuid.UUID] = uuid_pk()

    reservation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("pharmacy_inventory_reservations.id"), nullable=False
    )
    listing_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("pharmacy_listings.id"), nullable=False
    )

    reserved_quantity: Mapped[float] = mapped_column(_QTY, nullable=False)
    quantity_unit_code: Mapped[str] = mapped_column(String(80), nullable=False)

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())

    __table_args__ = (
        CheckConstraint("reserved_quantity > 0", name="inventory_reservation_item_quantity_check"),
        UniqueConstraint("reservation_id", "listing_id", name="ux_inventory_reservation_item"),
        Index("ix_inventory_reservation_items_listing", "listing_id"),
    )


class PharmacyInventoryReservationAllocation(Base):
    __tablename__ = "pharmacy_inventory_reservation_allocations"

    id: Mapped[uuid.UUID] = uuid_pk()

    reservation_item_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("pharmacy_inventory_reservation_items.id"), nullable=False
    )
    batch_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("pharmacy_inventory_batches.id"), nullable=False
    )

    allocated_quantity: Mapped[float] = mapped_column(_QTY, nullable=False)
    released_quantity: Mapped[float] = mapped_column(_QTY, nullable=False, default=0)
    consumed_quantity: Mapped[float] = mapped_column(_QTY, nullable=False, default=0)

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now(), onupdate=func.now())

    version: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)

    __mapper_args__ = {"version_id_col": version}

    __table_args__ = (
        CheckConstraint(
            "allocated_quantity > 0 AND released_quantity >= 0 AND consumed_quantity >= 0 "
            "AND released_quantity + consumed_quantity <= allocated_quantity",
            name="inventory_reservation_allocation_quantity_check",
        ),
        UniqueConstraint("reservation_item_id", "batch_id", name="ux_inventory_reservation_batch"),
        Index("ix_inventory_reservation_allocations_batch", "batch_id"),
    )


# --- 22.22 / 22.23 / 22.24 — payments, status history, cancellations ---------------


class PharmacyOrderPaymentReference(Base):
    __tablename__ = "pharmacy_order_payment_references"

    id: Mapped[uuid.UUID] = uuid_pk()

    order_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("pharmacy_orders.id"), nullable=False)

    payment_reference: Mapped[str] = mapped_column(String(255), nullable=False)
    payment_intent_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))

    payment_type: Mapped[str] = mapped_column(String(30), nullable=False)
    status: Mapped[str] = mapped_column(String(40), nullable=False)

    amount: Mapped[float] = mapped_column(_MONEY, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)

    provider_reference: Mapped[str | None] = mapped_column(String(255))

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now(), onupdate=func.now())

    __table_args__ = (
        CheckConstraint(
            "payment_type IN ('PAYMENT','ADDITIONAL_PAYMENT','REFUND','PARTIAL_REFUND')",
            name="order_payment_type_check",
        ),
        CheckConstraint(
            "status IN ('PENDING','AUTHORISED','COMPLETED','FAILED','CANCELLED','REFUNDED')",
            name="order_payment_status_check",
        ),
        CheckConstraint("amount >= 0", name="order_payment_amount_check"),
        UniqueConstraint("payment_reference", name="ux_order_payment_reference"),
        Index("ix_order_payment_order", "order_id", text("created_at DESC")),
    )


class PharmacyOrderStatusHistory(Base):
    __tablename__ = "pharmacy_order_status_history"

    id: Mapped[uuid.UUID] = uuid_pk()

    order_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("pharmacy_orders.id"), nullable=False)

    status_dimension: Mapped[str] = mapped_column(String(40), nullable=False)
    previous_status: Mapped[str | None] = mapped_column(String(60))
    new_status: Mapped[str] = mapped_column(String(60), nullable=False)

    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    actor_type: Mapped[str] = mapped_column(String(40), nullable=False)

    reason_code: Mapped[str | None] = mapped_column(String(120))
    comments: Mapped[str | None] = mapped_column(Text)

    source_type: Mapped[str | None] = mapped_column(String(80))
    source_reference: Mapped[str | None] = mapped_column(String(255))

    request_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    correlation_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())

    __table_args__ = (
        CheckConstraint(
            "status_dimension IN ('ORDER_STATUS','PRESCRIPTION_STATUS','PAYMENT_STATUS','FULFILMENT_STATUS')",
            name="order_status_history_dimension_check",
        ),
        CheckConstraint(
            "actor_type IN ('CUSTOMER','PHARMACIST','PHARMACY_STAFF','BACK_OFFICE','SYSTEM',"
            "'PAYMENT_PROVIDER','DELIVERY_PROVIDER')",
            name="order_status_history_actor_check",
        ),
        Index("ix_order_status_history", "order_id", "created_at"),
    )


class PharmacyOrderCancellation(Base):
    __tablename__ = "pharmacy_order_cancellations"

    id: Mapped[uuid.UUID] = uuid_pk()

    order_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("pharmacy_orders.id"), nullable=False)

    cancelled_by_user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    canceller_type: Mapped[str] = mapped_column(String(40), nullable=False)

    reason_code: Mapped[str] = mapped_column(String(120), nullable=False)
    comments: Mapped[str | None] = mapped_column(Text)

    stock_compensation_status: Mapped[str] = mapped_column(String(40), nullable=False)
    prescription_compensation_status: Mapped[str] = mapped_column(String(40), nullable=False)
    payment_compensation_status: Mapped[str] = mapped_column(String(40), nullable=False)
    delivery_compensation_status: Mapped[str] = mapped_column(String(40), nullable=False)

    refund_amount: Mapped[float | None] = mapped_column(_MONEY)
    currency: Mapped[str | None] = mapped_column(String(3))

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())
    completed_at: Mapped[datetime.datetime | None] = mapped_column()

    __table_args__ = (
        CheckConstraint(
            "canceller_type IN ('CUSTOMER','PHARMACY','BACK_OFFICE','SYSTEM')", name="order_cancellation_actor_check"
        ),
        CheckConstraint(
            f"stock_compensation_status IN ({_COMPENSATION_STATUS_VALUES})",
            name="order_cancellation_stock_status_check",
        ),
        CheckConstraint(
            f"prescription_compensation_status IN ({_COMPENSATION_STATUS_VALUES})",
            name="order_cancellation_prescription_status_check",
        ),
        CheckConstraint(
            f"payment_compensation_status IN ({_COMPENSATION_STATUS_VALUES})",
            name="order_cancellation_payment_status_check",
        ),
        CheckConstraint(
            f"delivery_compensation_status IN ({_COMPENSATION_STATUS_VALUES})",
            name="order_cancellation_delivery_status_check",
        ),
        CheckConstraint("refund_amount IS NULL OR refund_amount >= 0", name="order_cancellation_refund_check"),
        Index("ix_order_cancellations_order", "order_id", text("created_at DESC")),
    )


# --- 22.25 / 22.26 / 22.31 — fulfilment ----------------------------------------------


class PharmacyFulfilment(Base):
    __tablename__ = "pharmacy_fulfilments"

    id: Mapped[uuid.UUID] = uuid_pk()

    order_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("pharmacy_orders.id"), nullable=False, unique=True
    )

    pharmacy_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("pharmacies.id"), nullable=False)
    branch_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("pharmacy_branches.id"), nullable=False)

    fulfilment_mode: Mapped[str] = mapped_column(String(30), nullable=False)
    status: Mapped[str] = mapped_column(String(50), nullable=False, default="NOT_STARTED")

    assigned_picker_user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    verifying_pharmacist_user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))

    collection_token_hash: Mapped[str | None] = mapped_column(String(255))
    collection_token_expires_at: Mapped[datetime.datetime | None] = mapped_column()
    collection_token_used_at: Mapped[datetime.datetime | None] = mapped_column()

    shipment_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    proof_document_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))

    picking_started_at: Mapped[datetime.datetime | None] = mapped_column()
    packed_at: Mapped[datetime.datetime | None] = mapped_column()
    ready_at: Mapped[datetime.datetime | None] = mapped_column()
    dispatched_at: Mapped[datetime.datetime | None] = mapped_column()
    collected_at: Mapped[datetime.datetime | None] = mapped_column()
    delivered_at: Mapped[datetime.datetime | None] = mapped_column()
    failed_at: Mapped[datetime.datetime | None] = mapped_column()
    returned_at: Mapped[datetime.datetime | None] = mapped_column()

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now(), onupdate=func.now())

    version: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)

    __mapper_args__ = {"version_id_col": version}

    __table_args__ = (
        CheckConstraint(f"fulfilment_mode IN ({_FULFILMENT_MODE_VALUES})", name="pharmacy_fulfilment_mode_check"),
        CheckConstraint(f"status IN ({_FULFILMENT_STATUS_VALUES})", name="pharmacy_fulfilment_status_check"),
        Index(
            "ux_active_collection_token",
            "collection_token_hash",
            unique=True,
            postgresql_where=text("collection_token_hash IS NOT NULL AND collection_token_used_at IS NULL"),
        ),
        Index("ix_pharmacy_fulfilment_branch", "branch_id", "status", "created_at"),
    )


class PharmacyFulfilmentItem(Base):
    __tablename__ = "pharmacy_fulfilment_items"

    id: Mapped[uuid.UUID] = uuid_pk()

    fulfilment_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("pharmacy_fulfilments.id"), nullable=False
    )
    order_item_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("pharmacy_order_items.id"), nullable=False
    )

    intended_quantity: Mapped[float] = mapped_column(_QTY, nullable=False)
    packed_quantity: Mapped[float] = mapped_column(_QTY, nullable=False, default=0)
    handed_over_quantity: Mapped[float] = mapped_column(_QTY, nullable=False, default=0)
    quantity_unit_code: Mapped[str] = mapped_column(String(80), nullable=False)

    prescription_dispensation_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))

    item_status: Mapped[str] = mapped_column(String(40), nullable=False, default="PENDING")

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now(), onupdate=func.now())

    version: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)

    __mapper_args__ = {"version_id_col": version}

    __table_args__ = (
        CheckConstraint(
            "intended_quantity > 0 AND packed_quantity >= 0 AND handed_over_quantity >= 0 "
            "AND packed_quantity <= intended_quantity AND handed_over_quantity <= packed_quantity",
            name="fulfilment_item_quantity_check",
        ),
        CheckConstraint(
            "item_status IN "
            "('PENDING','PICKED','PACKED','HANDED_OVER','UNAVAILABLE','CANCELLED','RETURNED','QUARANTINED')",
            name="fulfilment_item_status_check",
        ),
        UniqueConstraint("fulfilment_id", "order_item_id", name="ux_fulfilment_order_item"),
        Index("ix_fulfilment_items_fulfilment", "fulfilment_id"),
    )


class PharmacyFulfilmentBatchAllocation(Base):
    __tablename__ = "pharmacy_fulfilment_batch_allocations"

    id: Mapped[uuid.UUID] = uuid_pk()

    fulfilment_item_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("pharmacy_fulfilment_items.id"), nullable=False
    )
    inventory_batch_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("pharmacy_inventory_batches.id"), nullable=False
    )

    quantity: Mapped[float] = mapped_column(Numeric(18, 4), nullable=False)
    quantity_unit: Mapped[str] = mapped_column(String(40), nullable=False)

    picked_by_user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    picked_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())

    __table_args__ = (
        CheckConstraint("quantity > 0", name="fulfilment_batch_quantity_check"),
        UniqueConstraint("fulfilment_item_id", "inventory_batch_id", name="ux_fulfilment_batch_allocation"),
        Index("ix_fulfilment_batch_allocations_batch", "inventory_batch_id", "fulfilment_item_id"),
    )


# --- 22.27 / 22.29 — processed events, outbox -----------------------------------------


class PharmacyProcessedEvent(Base):
    __tablename__ = "pharmacy_processed_events"

    event_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)

    event_type: Mapped[str] = mapped_column(String(150), nullable=False)
    aggregate_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    payload_hash: Mapped[str | None] = mapped_column(String(255))

    processed_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())


class EventOutbox(Base):
    """Pharmacies module's own transactional outbox (spec 4.2, 18). See
    module docstring for why this isn't literally named `event_outbox`.
    """

    __tablename__ = "pharmacies_event_outbox"

    id: Mapped[uuid.UUID] = uuid_pk()

    event_type: Mapped[str] = mapped_column(String(100), nullable=False)
    aggregate_type: Mapped[str] = mapped_column(String(100), nullable=False, default="PharmacyOrder")
    aggregate_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))

    payload: Mapped[dict] = mapped_column(JSONB, nullable=False)

    status: Mapped[str] = mapped_column(String(20), nullable=False, default="PENDING")
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_error: Mapped[str | None] = mapped_column(Text)

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())
    processed_at: Mapped[datetime.datetime | None] = mapped_column()

    __table_args__ = (
        CheckConstraint(
            "status IN ('PENDING','PROCESSING','PROCESSED','FAILED')", name="pharmacies_event_outbox_status_check"
        ),
        Index("ix_pharmacies_event_outbox_pending", "created_at", postgresql_where=text("status = 'PENDING'")),
    )
