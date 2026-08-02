"""Parent-order status derivation (Orders spec sections 7.2, 7.12, 16.8).

A pure, deterministic function of seller-order commercial statuses only —
no I/O, no side effects — so it can be property-tested independently of
persistence (spec 27.13: "table-driven and property-based tests"), and so
callers never assign parent status directly (spec 7.2: "cannot be
directly assigned by a client").

Only seller *commercial* status feeds this derivation. The full spec
additionally derives from unresolved required actions, fulfilled/cancelled
quantities, and blocking payment/refund/dispute state (16.8). Payment,
cancellation, and collection fulfilment now all transition commercial
status, so every value this function can return is genuinely reachable —
including `FULFILLED`, which needs a `COMPLETED` seller order and only
became possible with the fulfilment lifecycle.

Required actions are deliberately *not* folded in even though
`order_required_actions` now exists: the only action type this build opens
is `PAYMENT_REQUIRED`, and its seller order is `AWAITING_PAYMENT` for
exactly as long as the action is open — which already maps to
`ACTION_REQUIRED` here. Adding an action lookup would make this function
do I/O (it is pure by design, so it can be property-tested without
persistence) in exchange for no new information. That changes the moment an
action type exists whose seller-order status *doesn't* imply it — the
prescription and requote types, both Iteration 4.

Extend this function, don't replace it — the spec's own worked example
(8.2: one seller CONFIRMED, one AWAITING_PRESCRIPTION, one REJECTED ->
parent PARTIALLY_CONFIRMED) must keep resolving the same way; it's the
basis for this function's test coverage.
"""

from __future__ import annotations

from app.modules.orders.domain.enums import ParentOrderStatus, SellerCommercialStatus

_TERMINAL_FAILURE = frozenset(
    {
        SellerCommercialStatus.REJECTED.value,
        SellerCommercialStatus.CANCELLED.value,
        SellerCommercialStatus.EXPIRED.value,
    }
)

# AWAITING_PAYMENT is deliberately classed as "needs customer action", not
# merely "in progress" — spec section 6.7 lists PAYMENT_REQUIRED as a
# customer-audience required action, so a seller order sitting in
# AWAITING_PAYMENT means the parent genuinely has something for the
# customer to do next.
_CUSTOMER_ACTION_STATUSES = frozenset(
    {
        SellerCommercialStatus.AWAITING_PRESCRIPTION.value,
        SellerCommercialStatus.AWAITING_SELLER.value,
        SellerCommercialStatus.AWAITING_CUSTOMER.value,
        SellerCommercialStatus.AWAITING_PAYMENT.value,
    }
)

_UNCONFIRMED_ACTIVE = frozenset(
    {SellerCommercialStatus.CREATED.value, SellerCommercialStatus.VALIDATING.value} | _CUSTOMER_ACTION_STATUSES
)

_CONFIRMED_OR_BEYOND = frozenset(
    {
        SellerCommercialStatus.CONFIRMED.value,
        SellerCommercialStatus.PROCESSING.value,
        SellerCommercialStatus.READY.value,
        SellerCommercialStatus.COMPLETED.value,
    }
)


def derive_parent_status(seller_commercial_statuses: list[str]) -> str:
    if not seller_commercial_statuses:
        raise ValueError("An order must have at least one seller order to derive a parent status.")

    statuses = set(seller_commercial_statuses)

    if SellerCommercialStatus.ON_HOLD.value in statuses:
        return ParentOrderStatus.ON_HOLD.value

    if statuses <= _TERMINAL_FAILURE:
        return ParentOrderStatus.CANCELLED.value

    if statuses == {SellerCommercialStatus.COMPLETED.value}:
        return ParentOrderStatus.FULFILLED.value

    has_confirmed_or_beyond = bool(statuses & _CONFIRMED_OR_BEYOND)
    has_unconfirmed = bool(statuses & _UNCONFIRMED_ACTIVE)
    has_failure = bool(statuses & _TERMINAL_FAILURE)
    has_completed = SellerCommercialStatus.COMPLETED.value in statuses

    if has_confirmed_or_beyond and (has_unconfirmed or has_failure):
        return (
            ParentOrderStatus.PARTIALLY_FULFILLED.value
            if has_completed
            else ParentOrderStatus.PARTIALLY_CONFIRMED.value
        )

    if has_confirmed_or_beyond:
        # No unconfirmed, no failure: everything is CONFIRMED/PROCESSING/
        # READY/COMPLETED. A pure mix of those (no plain CONFIRMED left)
        # reads as still-processing; only the all-COMPLETED case (handled
        # above) is fully FULFILLED.
        return ParentOrderStatus.PROCESSING.value if not has_completed else ParentOrderStatus.PARTIALLY_FULFILLED.value

    if has_failure and has_unconfirmed:
        return ParentOrderStatus.ACTION_REQUIRED.value

    if statuses & _CUSTOMER_ACTION_STATUSES:
        return ParentOrderStatus.ACTION_REQUIRED.value

    return ParentOrderStatus.CREATED.value
