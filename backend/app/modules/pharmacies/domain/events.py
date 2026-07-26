"""Domain events published by the Pharmacies module (spec section 18.1).

Same transactional-outbox pattern as every other module: written to this
module's own `pharmacies_event_outbox` table in the same transaction as
the business change, delivered by `app.core.outbox.OutboxDispatcher`
outside any request transaction. See `application/outbox_dispatcher.py`.

The full spec 18.1 vocabulary is listed here up front (cheap — just
string constants) even though only the profile/branch/staff/listing/
inventory events are actually enqueued by the services built so far;
order/fulfilment events will be enqueued once sections 14-16 are built.
"""

from __future__ import annotations


class PharmacyEvent:
    PROFILE_CREATED = "PharmacyOperationalProfileCreated"
    ACTIVATED = "PharmacyActivated"
    SUSPENDED = "PharmacySuspended"
    REINSTATED = "PharmacyReinstated"
    MARKETPLACE_PUBLISHED = "PharmacyMarketplacePublished"
    MARKETPLACE_HIDDEN = "PharmacyMarketplaceHidden"

    BRANCH_CREATED = "PharmacyBranchCreated"
    BRANCH_ACTIVATED = "PharmacyBranchActivated"
    BRANCH_TEMPORARILY_CLOSED = "PharmacyBranchTemporarilyClosed"
    BRANCH_SUSPENDED = "PharmacyBranchSuspended"

    STAFF_ASSIGNED = "PharmacyStaffAssigned"
    STAFF_ASSIGNMENT_REVOKED = "PharmacyStaffAssignmentRevoked"

    LISTING_CREATED = "PharmacyListingCreated"
    LISTING_UPDATED = "PharmacyListingUpdated"
    LISTING_ACTIVATED = "PharmacyListingActivated"
    LISTING_DEACTIVATED = "PharmacyListingDeactivated"
    LISTING_RECALLED = "PharmacyListingRecalled"
    LISTING_PRICE_CHANGED = "PharmacyListingPriceChanged"
    LISTING_MODERATION_APPROVED = "PharmacyListingModerationApproved"
    LISTING_MODERATION_REJECTED = "PharmacyListingModerationRejected"

    INVENTORY_RECEIVED = "PharmacyInventoryReceived"
    INVENTORY_ADJUSTED = "PharmacyInventoryAdjusted"
    INVENTORY_LOW = "PharmacyInventoryLow"
    INVENTORY_BATCH_EXPIRING = "PharmacyInventoryBatchExpiring"
    INVENTORY_BATCH_EXPIRED = "PharmacyInventoryBatchExpired"
    INVENTORY_BATCH_QUARANTINED = "PharmacyInventoryBatchQuarantined"
    INVENTORY_RECONCILED = "PharmacyInventoryReconciled"

    CATALOGUE_IMPORT_SUBMITTED = "PharmacyCatalogueImportSubmitted"
    CATALOGUE_IMPORT_VALIDATED = "PharmacyCatalogueImportValidated"
    CATALOGUE_IMPORT_COMPLETED = "PharmacyCatalogueImportCompleted"
    CATALOGUE_IMPORT_FAILED = "PharmacyCatalogueImportFailed"

    CART_CREATED = "MarketplaceCartCreated"
    CART_UPDATED = "MarketplaceCartUpdated"
    CART_EXPIRED = "MarketplaceCartExpired"

    ORDER_CREATED = "PharmacyOrderCreated"
    ORDER_PRESCRIPTION_REVIEW_REQUESTED = "PharmacyOrderPrescriptionReviewRequested"
    ORDER_CLARIFICATION_REQUIRED = "PharmacyOrderClarificationRequired"
    ORDER_PRESCRIPTION_APPROVED = "PharmacyOrderPrescriptionApproved"
    ORDER_PRESCRIPTION_REJECTED = "PharmacyOrderPrescriptionRejected"
    ORDER_PAYMENT_REQUESTED = "PharmacyOrderPaymentRequested"
    ORDER_CONFIRMED = "PharmacyOrderConfirmed"
    ORDER_PICKING_STARTED = "PharmacyOrderPickingStarted"
    ORDER_PACKED = "PharmacyOrderPacked"
    ORDER_READY_FOR_COLLECTION = "PharmacyOrderReadyForCollection"
    ORDER_READY_FOR_DISPATCH = "PharmacyOrderReadyForDispatch"
    ORDER_DISPATCHED = "PharmacyOrderDispatched"
    ORDER_COLLECTED = "PharmacyOrderCollected"
    ORDER_DELIVERED = "PharmacyOrderDelivered"
    ORDER_PARTIALLY_FULFILLED = "PharmacyOrderPartiallyFulfilled"
    ORDER_COMPLETED = "PharmacyOrderCompleted"
    ORDER_CANCELLED = "PharmacyOrderCancelled"
    ORDER_EXPIRED = "PharmacyOrderExpired"
    ORDER_REFUND_REQUESTED = "PharmacyOrderRefundRequested"

    STOCK_RESERVED = "PharmacyStockReserved"
    STOCK_RESERVATION_RELEASED = "PharmacyStockReservationReleased"
    STOCK_RESERVATION_EXPIRED = "PharmacyStockReservationExpired"
