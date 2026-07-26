"""Pydantic request/response DTOs for the Pharmacies module (sections
11-13 so far). All subclass `CamelModel` (`app.core.schema_base`) for
automatic camelCase aliasing, same convention as every other module's
`schemas.py`.
"""

from __future__ import annotations

import datetime
import uuid
from typing import Any

from pydantic import Field

from app.core.schema_base import CamelModel

# --- Pharmacy profile (spec 11.1, 11.2) -----------------------------------------


class PharmacyOut(CamelModel):
    id: uuid.UUID
    legal_name: str
    trading_name: str
    country_code: str
    registration_number: str | None
    licence_number: str | None
    verification_status: str
    operational_status: str
    marketplace_status: str
    customer_support_email: str | None
    customer_support_number: str | None
    marketplace_description: str | None
    approval_valid_until: datetime.datetime | None
    created_at: datetime.datetime
    updated_at: datetime.datetime
    version: int


class UpdatePharmacyProfileRequest(CamelModel):
    trading_name: str | None = None
    customer_support_email: str | None = None
    customer_support_number: str | None = None
    marketplace_description: str | None = None
    version: int


# --- Branches (spec 11.3-11.8) ----------------------------------------------------


class CreateBranchRequest(CamelModel):
    branch_code: str = Field(min_length=1, max_length=100)
    name: str = Field(min_length=1, max_length=255)
    address_line_1: str | None = None
    address_line_2: str | None = None
    city: str | None = None
    province: str | None = None
    postal_code: str | None = None
    country_code: str = Field(min_length=2, max_length=2)
    latitude: float | None = None
    longitude: float | None = None
    timezone: str
    contact_number: str | None = None
    contact_email: str | None = None
    collection_enabled: bool = False
    delivery_enabled: bool = False
    cold_chain_capable: bool = False
    controlled_medicine_capable: bool = False


class UpdateBranchRequest(CamelModel):
    name: str | None = None
    address_line_1: str | None = None
    address_line_2: str | None = None
    city: str | None = None
    province: str | None = None
    postal_code: str | None = None
    latitude: float | None = None
    longitude: float | None = None
    contact_number: str | None = None
    contact_email: str | None = None
    collection_enabled: bool | None = None
    delivery_enabled: bool | None = None
    cold_chain_capable: bool | None = None
    controlled_medicine_capable: bool | None = None
    version: int


class WeeklyHourEntry(CamelModel):
    day_of_week: str
    open_time: str
    close_time: str


class SetOperatingHoursRequest(CamelModel):
    timezone: str
    weekly_hours: list[WeeklyHourEntry] = Field(default_factory=list)
    exceptions: list[dict[str, Any]] = Field(default_factory=list)


class BranchOut(CamelModel):
    id: uuid.UUID
    pharmacy_id: uuid.UUID
    branch_code: str
    name: str
    status: str
    marketplace_status: str
    address_line_1: str | None
    address_line_2: str | None
    city: str | None
    province: str | None
    postal_code: str | None
    country_code: str
    latitude: float | None
    longitude: float | None
    timezone: str
    contact_number: str | None
    contact_email: str | None
    operating_hours: dict[str, Any]
    collection_enabled: bool
    delivery_enabled: bool
    cold_chain_capable: bool
    controlled_medicine_capable: bool
    is_primary: bool
    created_at: datetime.datetime
    updated_at: datetime.datetime
    version: int


# --- Staff assignments (spec 11.9, 11.10) -----------------------------------------


class CreateStaffAssignmentRequest(CamelModel):
    user_id: uuid.UUID
    provider_id: uuid.UUID | None = None
    assignment_role: str
    branch_ids: list[uuid.UUID] = Field(default_factory=list)
    effective_from: datetime.date
    effective_until: datetime.date | None = None


class StaffAssignmentOut(CamelModel):
    id: uuid.UUID
    pharmacy_id: uuid.UUID
    branch_id: uuid.UUID | None
    user_id: uuid.UUID
    provider_id: uuid.UUID | None
    assignment_role: str
    status: str
    effective_from: datetime.date
    effective_until: datetime.date | None
    assigned_at: datetime.datetime
    version: int


# --- Listings (spec 12.3, 12.4, 12.6, 12.7) ---------------------------------------


class CreateListingRequest(CamelModel):
    medication_catalogue_item_id: uuid.UUID
    seller_sku: str = Field(min_length=1, max_length=150)
    sale_unit_code: str = Field(min_length=1, max_length=80)
    units_per_sale_unit: float = Field(gt=0)
    maximum_quantity_per_order: float | None = Field(default=None, gt=0)
    collection_enabled: bool = True
    delivery_enabled: bool = False
    pharmacy_notes: str | None = None


class UpdateListingRequest(CamelModel):
    seller_sku: str | None = None
    maximum_quantity_per_order: float | None = None
    collection_enabled: bool | None = None
    delivery_enabled: bool | None = None
    pharmacy_notes: str | None = None
    version: int


class ListingOut(CamelModel):
    id: uuid.UUID
    pharmacy_id: uuid.UUID
    branch_id: uuid.UUID
    medication_catalogue_item_id: uuid.UUID
    medication_catalogue_version: int
    seller_sku: str
    sale_unit_code: str
    units_per_sale_unit: float
    prescription_classification: str
    controlled_medicine: bool
    status: str
    moderation_status: str
    publicly_visible: bool
    collection_enabled: bool
    delivery_enabled: bool
    maximum_quantity_per_order: float | None
    pharmacy_notes: str | None
    catalogue_snapshot: dict[str, Any]
    created_at: datetime.datetime
    updated_at: datetime.datetime
    version: int


# --- Prices (spec 12.5) -----------------------------------------------------------


class SetListingPriceRequest(CamelModel):
    amount: float = Field(ge=0)
    currency: str = Field(min_length=3, max_length=3)
    tax_class_code: str | None = None
    tax_included: bool = True
    effective_from: datetime.datetime
    reason_code: str


class ListingPriceOut(CamelModel):
    id: uuid.UUID
    listing_id: uuid.UUID
    amount: float
    currency: str
    tax_class_code: str | None
    tax_included: bool
    effective_from: datetime.datetime
    effective_until: datetime.datetime | None
    is_current: bool
    reason_code: str


# --- Inventory (spec 12.8-12.13) --------------------------------------------------


class ReceiveInventoryRequest(CamelModel):
    listing_id: uuid.UUID
    quantity: float = Field(gt=0)
    quantity_unit_code: str
    batch_number: str
    product_expiry_date: datetime.date
    received_date: datetime.date | None = None
    supplier_reference: str | None = None
    storage_condition_code: str | None = None
    reason_code: str = "SUPPLIER_RECEIPT"


class AdjustInventoryRequest(CamelModel):
    listing_id: uuid.UUID
    batch_id: uuid.UUID | None = None
    adjustment_type: str
    quantity: float = Field(gt=0)
    reason_code: str
    comments: str | None = None
    expected_balance_version: int


class QuarantineBatchRequest(CamelModel):
    reason_code: str
    comments: str | None = None


class ReconcileInventoryRequest(CamelModel):
    listing_id: uuid.UUID
    batch_id: uuid.UUID | None = None
    counted_on_hand_quantity: float = Field(ge=0)
    reason_code: str
    comments: str | None = None
    expected_balance_version: int


class InventoryBalanceOut(CamelModel):
    listing_id: uuid.UUID
    pharmacy_id: uuid.UUID
    branch_id: uuid.UUID
    quantity_unit_code: str
    on_hand_quantity: float
    reserved_quantity: float
    quarantined_quantity: float
    available_quantity: float
    reorder_level: float | None
    last_reconciled_at: datetime.datetime | None
    version: int


class InventoryBatchOut(CamelModel):
    id: uuid.UUID
    listing_id: uuid.UUID
    batch_number: str
    product_expiry_date: datetime.date
    received_date: datetime.date | None
    on_hand_quantity: float
    reserved_quantity: float
    quarantined_quantity: float
    available_quantity: float
    status: str
    version: int


class InventoryMovementOut(CamelModel):
    id: uuid.UUID
    listing_id: uuid.UUID
    batch_id: uuid.UUID | None
    movement_type: str
    on_hand_delta: float
    reserved_delta: float
    quarantined_delta: float
    reason_code: str
    comments: str | None
    occurred_at: datetime.datetime


# --- Bulk import (spec 12.14-12.17) -----------------------------------------------


class CreateImportUploadRequest(CamelModel):
    file_name: str
    mime_type: str
    file_size: int = Field(gt=0)
    import_type: str
    mode: str = "VALIDATE_ONLY"


class ImportUploadRequestOut(CamelModel):
    import_job_id: uuid.UUID
    document_id: uuid.UUID
    upload_url: str
    expires_at: datetime.datetime


class ConfirmImportRequest(CamelModel):
    checksum: str


class ImportJobOut(CamelModel):
    id: uuid.UUID
    pharmacy_id: uuid.UUID
    branch_id: uuid.UUID
    import_type: str
    mode: str
    status: str
    total_rows: int
    valid_rows: int
    warning_rows: int
    error_rows: int
    last_error_code: str | None
    last_error_message: str | None
    created_at: datetime.datetime
    updated_at: datetime.datetime
    version: int


# --- Public marketplace (spec 13) -------------------------------------------------


class PublicMedicineRef(CamelModel):
    brand_name: str
    generic_name: str
    strength: str | None = None
    dosage_form: str | None = None
    package_size: int | None = None


class PublicPharmacyRef(CamelModel):
    id: uuid.UUID
    name: str
    verified: bool


class PublicBranchRef(CamelModel):
    id: uuid.UUID
    name: str
    city: str | None


class PublicPriceOut(CamelModel):
    amount: float
    currency: str
    tax_included: bool


class PublicOfferOut(CamelModel):
    listing_id: uuid.UUID
    catalogue_item_id: uuid.UUID
    medicine: PublicMedicineRef
    prescription_classification: str
    prescription_required: bool
    pharmacy: PublicPharmacyRef
    branch: PublicBranchRef
    price: PublicPriceOut | None
    availability: str
    collection_enabled: bool
    delivery_enabled: bool
    sponsored: bool = False


class PagedOffersOut(CamelModel):
    content: list[PublicOfferOut]
    page: int
    size: int
    total_elements: int
    total_pages: int


# --- Back office (spec 16.1-16.6) --------------------------------------------------


class SuspendPharmacyRequest(CamelModel):
    reason_code: str
    comments: str | None = None


class ReinstatePharmacyRequest(CamelModel):
    approval_reference: str | None = None
    comments: str | None = None


class HidePharmacyRequest(CamelModel):
    reason_code: str | None = None


class SuspendBranchRequest(CamelModel):
    reason_code: str
    comments: str | None = None


class ApproveListingRequest(CamelModel):
    comments: str | None = None


class RejectListingRequest(CamelModel):
    comments: str
