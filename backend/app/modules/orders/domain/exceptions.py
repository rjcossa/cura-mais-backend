"""Orders module error codes mapped to HTTP status codes (Orders spec
section 23), following the exact same pattern as every other module's
`domain/exceptions.py` (e.g. `app.modules.pharmacies.domain.exceptions.PharmacyError`).

Scoped so far to what's actually implemented (checkout creation/read,
placement, customer/seller/back-office read APIs, OTC payment, required
actions, cancellation with refund, collection fulfilment, and — Iteration 4
— prescription attachment, pharmacist acceptance, claiming, and
dispensation). Return/dispute codes are added additively as those
iterations are built — see ORDERS_MODULE_HANDOFF.md.
"""

from __future__ import annotations

from app.core.exceptions import AppError, ErrorField

_REGISTRY: dict[str, tuple[int, str]] = {
    # Checkout (spec 23.1)
    "ORDER_CHECKOUT_NOT_FOUND": (404, "The checkout session was not found."),
    "ORDER_CHECKOUT_EXPIRED": (410, "This checkout session has expired."),
    "ORDER_CHECKOUT_STATE_INVALID": (409, "This action is not allowed in the checkout's current state."),
    "ORDER_CHECKOUT_VERSION_CONFLICT": (409, "The checkout was modified elsewhere. Please refresh and try again."),
    "ORDER_CHECKOUT_EMPTY": (422, "The checkout has no valid items."),
    "ORDER_CHECKOUT_MODE_NOT_SUPPORTED": (422, "This checkout mode is not supported yet."),
    "ORDER_CHECKOUT_ALL_OR_NOTHING_UNAVAILABLE": (
        409,
        "This checkout requires every item to be placeable, and at least one is not.",
    ),
    "ORDER_CURRENCY_MISMATCH": (422, "All items in a checkout must use the same currency."),
    # Order / seller order / item (spec 23.2)
    "ORDER_NOT_FOUND": (404, "The order was not found."),
    "ORDER_ACCESS_DENIED": (403, "You are not authorised to access this order."),
    "ORDER_STATE_INVALID": (409, "This action is not allowed in the order's current state."),
    "ORDER_VERSION_CONFLICT": (409, "The order was modified elsewhere. Please refresh and try again."),
    "SELLER_ORDER_NOT_FOUND": (404, "The seller order was not found."),
    "SELLER_ORDER_SCOPE_DENIED": (403, "You are not authorised to access this seller order."),
    "ORDER_ITEM_NOT_FOUND": (404, "The order item was not found."),
    # Seller, product, and inventory (spec 23.3)
    "ORDER_SELLER_NOT_ACTIVE": (422, "This pharmacy is not active."),
    "ORDER_BRANCH_NOT_ACTIVE": (422, "This branch is not active."),
    "ORDER_OFFER_NOT_FOUND": (404, "This listing was not found or is not available."),
    "ORDER_PRODUCT_NOT_ELIGIBLE": (422, "This product is not eligible for marketplace sale."),
    "ORDER_FULFILMENT_MODE_NOT_SUPPORTED": (422, "This fulfilment mode is not supported yet."),
    # Prescription (spec 23.4)
    "ORDER_PRESCRIPTION_NOT_FOUND": (404, "The prescription was not found."),
    "ORDER_PRESCRIPTION_NOT_DISPENSABLE": (422, "This prescription cannot currently be dispensed."),
    "ORDER_PRESCRIPTION_ITEM_NOT_FOUND": (
        422,
        "This prescription has no active line authorising the requested medication.",
    ),
    "ORDER_PRESCRIPTION_QUANTITY_EXCEEDED": (
        422,
        "The requested quantity exceeds what this prescription still authorises.",
    ),
    "ORDER_PRESCRIPTION_UNIT_MISMATCH": (
        422,
        "The listing's sale unit does not match the unit this prescription authorises.",
    ),
    "ORDER_PRESCRIPTION_NOT_REQUIRED": (422, "This item does not require a prescription."),
    "ORDER_PRESCRIPTION_REQUIRED": (422, "This item requires a prescription before it can be ordered."),
    "ORDER_PRESCRIPTION_ALREADY_ATTACHED": (409, "A prescription is already attached to this checkout item."),
    "ORDER_PRESCRIPTION_PHARMACIST_REQUIRED": (
        403,
        "Only a pharmacist assigned to this branch may act on a prescription order.",
    ),
    "ORDER_PRESCRIPTION_ATTESTATION_REQUIRED": (
        422,
        "Pharmacist attestation, patient identity confirmation, and signature confirmation are all required.",
    ),
    "ORDER_PRESCRIPTION_CLAIM_FAILED": (409, "The prescription could not be claimed for dispensing."),
    "ORDER_PRESCRIPTION_DISPENSATION_FAILED": (409, "The dispensation could not be recorded."),
    # Inventory (spec 23.3)
    "ORDER_INVENTORY_RESERVATION_FAILED": (409, "Insufficient stock is available to reserve this order."),
    # Payment (spec 23.5)
    "ORDER_PAYMENT_REQUIRED": (409, "This seller order is not awaiting payment."),
    "ORDER_PAYMENT_NOT_RESERVED": (409, "Stock must be reserved before payment can be initiated."),
    "ORDER_PAYMENT_AMOUNT_MISMATCH": (409, "The payment amount does not match the seller order total."),
    "ORDER_PAYMENT_CURRENCY_MISMATCH": (409, "The payment currency does not match the seller order currency."),
    "ORDER_PAYMENT_REFERENCE_MISMATCH": (409, "This payment event does not belong to this seller order."),
    # Required actions (spec 23.2 / 6.7)
    "ORDER_REQUIRED_ACTION_NOT_FOUND": (404, "The required action was not found."),
    "ORDER_REQUIRED_ACTION_NOT_OPEN": (409, "This required action has already been resolved or is no longer open."),
    # Cancellation (spec 23.6)
    "ORDER_CANCELLATION_NOT_FOUND": (404, "The cancellation record was not found."),
    "ORDER_CANCELLATION_NOT_ALLOWED": (409, "This seller order can no longer be cancelled."),
    "ORDER_CANCELLATION_NOTHING_ELIGIBLE": (
        409,
        "No seller order on this order is currently eligible for cancellation.",
    ),
    "ORDER_REFUND_FAILED": (502, "The refund could not be requested. Please retry or escalate."),
    # Seller and fulfilment actions (spec 23.2 / 12.4-12.9)
    "SELLER_ORDER_ACTION_NOT_ALLOWED": (409, "This action is not allowed in the seller order's current state."),
    "SELLER_ORDER_VERSION_CONFLICT": (409, "The seller order was modified elsewhere. Please refresh and try again."),
    # Platform (spec 23.7)
    "PERMISSION_DENIED": (403, "You do not have permission to perform this action."),
}


class OrderError(AppError):
    @classmethod
    def for_code(
        cls,
        code: str,
        message: str | None = None,
        *,
        fields: list[ErrorField] | None = None,
        details: dict | None = None,
    ) -> OrderError:
        status_code, default_message = _REGISTRY.get(code, (400, "The request could not be completed."))
        return cls(
            code=code, message=message or default_message, status_code=status_code, fields=fields, details=details
        )
