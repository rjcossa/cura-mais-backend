"""Pydantic request/response DTOs for the Orders module (checkout,
placement, and read APIs — Iterations 1-2). All subclass `CamelModel`
(`app.core.schema_base`) for automatic camelCase aliasing, same
convention as every other module's `schemas.py`.
"""

from __future__ import annotations

import datetime
import uuid
from decimal import Decimal

from pydantic import Field

from app.core.schema_base import CamelModel

# --- Checkout (spec 10.1-10.9) ----------------------------------------------


class CheckoutItemRequest(CamelModel):
    listing_id: uuid.UUID
    quantity: Decimal = Field(gt=0)
    fulfilment_mode: str = "COLLECTION"


class CreateCheckoutRequest(CamelModel):
    patient_id: uuid.UUID | None = None
    country_code: str = Field(min_length=2, max_length=2)
    currency: str = Field(min_length=3, max_length=3)
    checkout_mode: str = "BEST_EFFORT"
    items: list[CheckoutItemRequest] = Field(min_length=1)


class SubmitCheckoutRequest(CamelModel):
    terms_accepted: bool
    cancellation_policy_accepted: bool


class AttachPrescriptionRequest(CamelModel):
    """Spec 10.5. Only the prescription id — *which line of it* authorises
    this item is resolved server-side by matching the listing's catalogue
    item, never taken from the client (see
    `CheckoutService.attach_prescription`).
    """

    prescription_id: uuid.UUID


class CheckoutItemOut(CamelModel):
    id: uuid.UUID
    seller_id: uuid.UUID
    branch_id: uuid.UUID
    listing_id: uuid.UUID
    requested_quantity: Decimal
    sale_unit_code: str
    prescription_classification: str
    prescription_required: bool
    prescription_id: uuid.UUID | None
    fulfilment_mode: str | None
    unit_price: Decimal | None
    currency: str
    status: str
    item_snapshot: dict


class CheckoutOut(CamelModel):
    id: uuid.UUID
    checkout_number: str
    status: str
    country_code: str
    currency: str
    checkout_mode: str
    calculated_subtotal: Decimal
    calculated_tax: Decimal
    calculated_delivery: Decimal
    calculated_service_fee: Decimal
    calculated_total: Decimal
    expires_at: datetime.datetime
    version: int
    items: list[CheckoutItemOut] = Field(default_factory=list)


# --- Orders (spec 11.1-11.10, 12.1-12.2, 13.1-13.2) -------------------------


class OrderItemOut(CamelModel):
    id: uuid.UUID
    seller_order_id: uuid.UUID
    listing_id: uuid.UUID
    seller_sku: str
    status: str
    prescription_classification: str
    prescription_required: bool
    ordered_quantity: Decimal
    approved_quantity: Decimal
    rejected_quantity: Decimal
    fulfilled_quantity: Decimal
    cancelled_quantity: Decimal
    returned_quantity: Decimal
    sale_unit_code: str
    unit_price: Decimal
    subtotal_amount: Decimal
    tax_amount: Decimal
    total_amount: Decimal
    currency: str
    product_snapshot: dict


class SellerOrderOut(CamelModel):
    id: uuid.UUID
    seller_order_number: str
    seller_id: uuid.UUID
    branch_id: uuid.UUID
    currency: str
    fulfilment_mode: str
    commercial_status: str
    validation_status: str
    inventory_status: str
    prescription_status: str
    payment_status: str
    fulfilment_status: str
    refund_status: str
    subtotal_amount: Decimal
    tax_amount: Decimal
    total_amount: Decimal
    seller_snapshot: dict
    branch_snapshot: dict
    version: int
    items: list[OrderItemOut] = Field(default_factory=list)


class OrderTotalsOut(CamelModel):
    subtotal: Decimal
    discount: Decimal
    tax: Decimal
    delivery: Decimal
    total: Decimal
    paid: Decimal
    refunded: Decimal


class OrderSummaryOut(CamelModel):
    id: uuid.UUID
    order_number: str
    status: str
    currency: str
    total_amount: Decimal
    created_at: datetime.datetime


class OrderDetailOut(CamelModel):
    id: uuid.UUID
    order_number: str
    status: str
    currency: str
    totals: OrderTotalsOut
    seller_orders: list[SellerOrderOut]
    version: int
    created_at: datetime.datetime


class SubmitCheckoutResponse(CamelModel):
    order_id: uuid.UUID
    order_number: str
    status: str
    seller_orders: list[SellerOrderOut]


class PageMetaOut(CamelModel):
    page: int
    size: int
    total: int


# --- Payment (spec 11.5) ----------------------------------------------------


class InitiatePaymentRequest(CamelModel):
    payment_method_token: str
    seller_order_ids: list[uuid.UUID] = Field(min_length=1)


class SimulatePaymentOutcomeRequest(CamelModel):
    """Stand-in for the missing Payments webhook — same pattern as
    `app.modules.appointments.application.schemas.SimulatePaymentEventRequest`.
    """

    outcome: str  # COMPLETED | FAILED
    payment_reference: str
    amount: Decimal | None = None
    currency: str | None = None
    reason: str | None = None


# --- Required actions (spec 6.7, 11.4, 19.10) --------------------------------


class RequiredActionOut(CamelModel):
    id: uuid.UUID
    order_id: uuid.UUID
    seller_order_id: uuid.UUID | None
    action_type: str
    audience: str
    status: str
    action_payload: dict
    resolution_payload: dict | None
    required_by: datetime.datetime | None
    resolved_at: datetime.datetime | None
    version: int


# --- Cancellation (spec 11.6-11.8, 12.9, 13.5) ------------------------------


class CancelRequest(CamelModel):
    reason_code: str = Field(min_length=1, max_length=120)
    comments: str | None = None


class SellerCancelRequest(CamelModel):
    """Spec 12.9 — "seller cancellation requires a reason and compensation
    plan". The compensation plan itself is computed by
    `CancellationService`, not supplied by the caller (Orders owns what has
    to be unwound); `internalComments` is where the seller records the
    operational reasoning that the customer never sees.
    """

    reason_code: str = Field(min_length=1, max_length=120)
    customer_message: str | None = None
    internal_comments: str | None = None


class AcceptSellerOrderRequest(CamelModel):
    """Spec 12.3. The three booleans are exactly what
    `PrescriptionPharmacyReview` records, and none of them defaults to
    `True`: Orders must not assert on a pharmacist's behalf that they
    checked a patient's identity or the prescriber's signature.
    """

    patient_identity_confirmed: bool
    signature_confirmed: bool
    pharmacist_attestation: bool
    comments: str | None = None


class PrescriptionAllocationOut(CamelModel):
    id: uuid.UUID
    seller_order_id: uuid.UUID
    order_item_id: uuid.UUID
    prescription_id: uuid.UUID
    prescription_item_id: uuid.UUID
    prescription_number: str
    status: str
    allocated_quantity: Decimal
    dispensed_quantity: Decimal
    quantity_unit_code: str
    dispense_claim_id: uuid.UUID | None
    dispensation_id: uuid.UUID | None
    version: int


class RejectSellerOrderRequest(CamelModel):
    """Spec 12.4. `customerMessage` and `internalComments` are stored and
    exposed separately — the customer-facing DTOs never surface the latter.
    """

    reason_code: str = Field(min_length=1, max_length=120)
    customer_message: str | None = None
    internal_comments: str | None = None


class CancellationOut(CamelModel):
    id: uuid.UUID
    order_id: uuid.UUID
    seller_order_id: uuid.UUID | None
    requester_type: str
    status: str
    reason_code: str
    requested_scope: dict
    policy_result: dict
    compensation_plan: dict
    cancellation_fee: Decimal
    refundable_amount: Decimal
    currency: str
    requested_at: datetime.datetime
    completed_at: datetime.datetime | None
    version: int


# --- External references (spec 6.8, 19.11) ----------------------------------


class ExternalReferenceOut(CamelModel):
    id: uuid.UUID
    seller_order_id: uuid.UUID | None
    reference_type: str
    external_system: str
    external_reference: str
    status: str | None
    created_at: datetime.datetime
