"""Shared ORM-object -> response-DTO conversion helpers, used by more than
one Orders route file (checkout submission and order read both return a
seller order's full shape).
"""

from __future__ import annotations

from app.modules.orders.application.schemas import (
    CancellationOut,
    ExternalReferenceOut,
    OrderItemOut,
    PrescriptionAllocationOut,
    RequiredActionOut,
    SellerOrderOut,
)


def required_action_out(action) -> RequiredActionOut:
    return RequiredActionOut.model_validate(action, from_attributes=True)


def prescription_allocation_out(allocation) -> PrescriptionAllocationOut:
    """Deliberately omits `prescription_snapshot` and `access_grant_id`. The
    snapshot carries the medication detail the prescriber wrote, which
    belongs to the Prescriptions module's own access-controlled reads, and
    the grant id is an internal handle — neither is something an order view
    needs to hand out.
    """
    return PrescriptionAllocationOut.model_validate(allocation, from_attributes=True)


def cancellation_out(cancellation) -> CancellationOut:
    return CancellationOut.model_validate(cancellation, from_attributes=True)


def external_reference_out(reference) -> ExternalReferenceOut:
    """Built field-by-field rather than via `from_attributes`: the model's
    `metadata` column is mapped to the Python attribute
    `reference_metadata` (SQLAlchemy reserves `metadata` on declarative
    classes), and this DTO deliberately doesn't expose it at all — the
    payloads can carry internal reasoning.
    """
    return ExternalReferenceOut(
        id=reference.id,
        seller_order_id=reference.seller_order_id,
        reference_type=reference.reference_type,
        external_system=reference.external_system,
        external_reference=reference.external_reference,
        status=reference.status,
        created_at=reference.created_at,
    )


def seller_order_out(seller_order, items) -> SellerOrderOut:
    return SellerOrderOut(
        id=seller_order.id,
        seller_order_number=seller_order.seller_order_number,
        seller_id=seller_order.seller_id,
        branch_id=seller_order.branch_id,
        currency=seller_order.currency,
        fulfilment_mode=seller_order.fulfilment_mode,
        commercial_status=seller_order.commercial_status,
        validation_status=seller_order.validation_status,
        inventory_status=seller_order.inventory_status,
        prescription_status=seller_order.prescription_status,
        payment_status=seller_order.payment_status,
        fulfilment_status=seller_order.fulfilment_status,
        refund_status=seller_order.refund_status,
        subtotal_amount=seller_order.subtotal_amount,
        tax_amount=seller_order.tax_amount,
        total_amount=seller_order.total_amount,
        seller_snapshot=seller_order.seller_snapshot,
        branch_snapshot=seller_order.branch_snapshot,
        version=seller_order.version,
        items=[OrderItemOut.model_validate(i, from_attributes=True) for i in items],
    )
