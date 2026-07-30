"""Domain events published by the Orders module (Orders spec section 15.1).

Same transactional-outbox pattern as every other module: written to this
module's own `orders_event_outbox` table in the same transaction as the
business change, delivered by `app.core.outbox.OutboxDispatcher` outside
any request transaction. See `application/outbox_dispatcher.py`.

The full spec 15.1 vocabulary is listed here up front even though only the
checkout/placement events are actually enqueued by the services built so
far — prescription/inventory/payment/fulfilment/cancellation/refund/
return/dispute events will be enqueued once those iterations are built
(see ORDERS_MODULE_HANDOFF.md).
"""

from __future__ import annotations


class OrderEvent:
    CHECKOUT_CREATED = "OrderCheckoutCreated"
    CHECKOUT_ACTION_REQUIRED = "OrderCheckoutActionRequired"
    CHECKOUT_VALIDATED = "OrderCheckoutValidated"
    CHECKOUT_EXPIRED = "OrderCheckoutExpired"

    ORDER_PLACED = "OrderPlaced"
    SELLER_ORDER_CREATED = "SellerOrderCreated"
    SELLER_ORDER_VALIDATION_PASSED = "SellerOrderValidationPassed"
    SELLER_ORDER_ACTION_REQUIRED = "SellerOrderActionRequired"
    SELLER_ORDER_ACCEPTED = "SellerOrderAccepted"
    SELLER_ORDER_REJECTED = "SellerOrderRejected"
    SELLER_ORDER_ADJUSTMENT_PROPOSED = "SellerOrderAdjustmentProposed"
    SELLER_ORDER_ADJUSTMENT_ACCEPTED = "SellerOrderAdjustmentAccepted"
    SELLER_ORDER_ADJUSTMENT_REJECTED = "SellerOrderAdjustmentRejected"
    SELLER_ORDER_CONFIRMED = "SellerOrderConfirmed"
    SELLER_ORDER_PROCESSING_STARTED = "SellerOrderProcessingStarted"
    SELLER_ORDER_READY = "SellerOrderReady"
    SELLER_ORDER_PARTIALLY_FULFILLED = "SellerOrderPartiallyFulfilled"
    SELLER_ORDER_COMPLETED = "SellerOrderCompleted"
    SELLER_ORDER_ON_HOLD = "SellerOrderOnHold"
    SELLER_ORDER_EXPIRED = "SellerOrderExpired"

    REQUIRED_ACTION_OPENED = "OrderRequiredActionOpened"
    REQUIRED_ACTION_RESOLVED = "OrderRequiredActionResolved"

    INVENTORY_RESERVATION_REQUESTED = "OrderInventoryReservationRequested"
    INVENTORY_RESERVED = "OrderInventoryReserved"
    INVENTORY_RESERVATION_FAILED = "OrderInventoryReservationFailed"
    INVENTORY_RELEASE_REQUESTED = "OrderInventoryReleaseRequested"
    INVENTORY_COMMITTED = "OrderInventoryCommitted"

    PRESCRIPTION_REQUIRED = "OrderPrescriptionRequired"
    PRESCRIPTION_REVIEW_REQUESTED = "OrderPrescriptionReviewRequested"
    PRESCRIPTION_APPROVED = "OrderPrescriptionApproved"
    PRESCRIPTION_REJECTED = "OrderPrescriptionRejected"
    PRESCRIPTION_CLARIFICATION_REQUIRED = "OrderPrescriptionClarificationRequired"
    PRESCRIPTION_CLAIM_REQUESTED = "OrderPrescriptionClaimRequested"
    PRESCRIPTION_CLAIMED = "OrderPrescriptionClaimed"
    PRESCRIPTION_DISPENSED = "OrderPrescriptionDispensed"

    PAYMENT_REQUESTED = "OrderPaymentRequested"
    PAYMENT_AUTHORISED = "OrderPaymentAuthorised"
    PAYMENT_COMPLETED = "OrderPaymentCompleted"
    PAYMENT_FAILED = "OrderPaymentFailed"
    PAYMENT_RECONCILIATION_REQUIRED = "OrderPaymentReconciliationRequired"

    CANCELLATION_REQUESTED = "OrderCancellationRequested"
    CANCELLATION_COMPLETED = "OrderCancellationCompleted"
    CANCELLATION_PARTIALLY_COMPLETED = "OrderCancellationPartiallyCompleted"

    REFUND_REQUESTED = "OrderRefundRequested"
    REFUND_COMPLETED = "OrderRefundCompleted"

    RETURN_REQUESTED = "OrderReturnRequested"
    RETURN_APPROVED = "OrderReturnApproved"
    RETURN_REJECTED = "OrderReturnRejected"

    DISPUTE_OPENED = "OrderDisputeOpened"
    DISPUTE_RESOLVED = "OrderDisputeResolved"

    FULFILMENT_STARTED = "OrderFulfilmentStarted"
    READY_FOR_COLLECTION = "OrderReadyForCollection"
    READY_FOR_DISPATCH = "OrderReadyForDispatch"
    DISPATCHED = "OrderDispatched"
    COLLECTED = "OrderCollected"
    DELIVERED = "OrderDelivered"
    DELIVERY_FAILED = "OrderDeliveryFailed"

    CLOSED = "OrderClosed"
    RECONCILIATION_REQUIRED = "OrderReconciliationRequired"
    RECONCILED = "OrderReconciled"
