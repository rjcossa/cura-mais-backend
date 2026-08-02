"""Customer order read, payment, required-action, and cancellation APIs
(Orders spec 11.1-11.8).

Return requests and disputes (11.9-11.10) need the returns/disputes
aggregates, which don't exist — see ORDERS_MODULE_HANDOFF.md.
"""

from __future__ import annotations

import datetime
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.core.envelope import ErrorEnvelope, success
from app.modules.identity.api.deps import CurrentAuth
from app.modules.identity.domain.enums import PermissionCode
from app.modules.orders.api.deps import (
    CancellationServiceDep,
    DbSession,
    PaymentServiceDep,
    PrescriptionAllocationRepoDep,
    RequiredActionServiceDep,
    flush_and_refresh,
    get_query_service,
    require_permission,
)
from app.modules.orders.api.dto import (
    cancellation_out,
    prescription_allocation_out,
    required_action_out,
    seller_order_out,
)
from app.modules.orders.application.query_service import OrderQueryService
from app.modules.orders.application.schemas import (
    CancelRequest,
    InitiatePaymentRequest,
    OrderDetailOut,
    OrderSummaryOut,
    OrderTotalsOut,
    PageMetaOut,
)
from app.modules.orders.domain.enums import CancellationRequesterType

router = APIRouter(prefix="/orders", tags=["Orders — Customer"], responses={401: {"model": ErrorEnvelope}})

QueryService = Annotated[OrderQueryService, Depends(get_query_service)]


def _totals_out(order) -> OrderTotalsOut:
    return OrderTotalsOut(
        subtotal=order.subtotal_amount,
        discount=order.discount_amount,
        tax=order.tax_amount,
        delivery=order.delivery_amount,
        total=order.total_amount,
        paid=order.captured_amount,
        refunded=order.refunded_amount,
    )


def _order_detail_out(order, seller_orders, items_by_seller_order) -> dict:
    return OrderDetailOut(
        id=order.id,
        order_number=order.order_number,
        status=order.status,
        currency=order.currency,
        totals=_totals_out(order),
        seller_orders=[seller_order_out(so, items_by_seller_order.get(so.id, [])) for so in seller_orders],
        version=order.version,
        created_at=order.placed_at,
    ).model_dump(by_alias=True, mode="json")


@router.get("/me", summary="List current user's orders")
async def list_my_orders(
    auth: CurrentAuth,
    service: QueryService,
    status: Annotated[str | None, Query()] = None,
    page: Annotated[int, Query(ge=0)] = 0,
    size: Annotated[int, Query(ge=1, le=100)] = 20,
):
    require_permission(auth, PermissionCode.ORDER_READ_SELF.value)
    orders, total = await service.list_orders_for_customer(auth.user.id, status=status, page=page, size=size)
    return success(
        {
            "orders": [
                OrderSummaryOut(
                    id=o.id,
                    order_number=o.order_number,
                    status=o.status,
                    currency=o.currency,
                    total_amount=o.total_amount,
                    created_at=o.placed_at,
                ).model_dump(by_alias=True, mode="json")
                for o in orders
            ],
            "meta": PageMetaOut(page=page, size=size, total=total).model_dump(by_alias=True, mode="json"),
        }
    )


@router.get("/{order_id}", summary="Get order")
async def get_order(order_id: uuid.UUID, auth: CurrentAuth, service: QueryService):
    require_permission(auth, PermissionCode.ORDER_READ_SELF.value)
    order = await service.get_order_for_customer(order_id, customer_user_id=auth.user.id)
    seller_orders = await service.get_seller_orders(order.id)
    all_items = await service.get_items_for_order(order.id)
    items_by_seller_order: dict[uuid.UUID, list] = {}
    for item in all_items:
        items_by_seller_order.setdefault(item.seller_order_id, []).append(item)
    return success(_order_detail_out(order, seller_orders, items_by_seller_order))


@router.get("/{order_id}/seller-orders/{seller_order_id}", summary="Get seller order")
async def get_seller_order(order_id: uuid.UUID, seller_order_id: uuid.UUID, auth: CurrentAuth, service: QueryService):
    require_permission(auth, PermissionCode.ORDER_READ_SELF.value)
    _, seller_order, items = await service.get_seller_order_for_customer(
        order_id, seller_order_id, customer_user_id=auth.user.id
    )
    return success(seller_order_out(seller_order, items).model_dump(by_alias=True, mode="json"))


@router.post("/{order_id}/payments", summary="Initiate payment")
async def initiate_payment(
    order_id: uuid.UUID,
    body: InitiatePaymentRequest,
    auth: CurrentAuth,
    query_service: QueryService,
    payment_service: PaymentServiceDep,
):
    require_permission(auth, PermissionCode.ORDER_PAYMENT_INITIATE_SELF.value)
    order = await query_service.get_order_for_customer(order_id, customer_user_id=auth.user.id)
    seller_orders = await payment_service.initiate_payment(
        order,
        seller_order_ids=body.seller_order_ids,
        actor_user_id=auth.user.id,
        now=datetime.datetime.now(datetime.UTC),
    )
    return success(
        {
            "orderId": str(order.id),
            "sellerOrders": [
                {"id": str(so.id), "sellerOrderNumber": so.seller_order_number, "paymentStatus": so.payment_status}
                for so in seller_orders
            ],
        }
    )


@router.get("/{order_id}/prescription-allocations", summary="List prescription allocations for an order")
async def list_prescription_allocations(
    order_id: uuid.UUID,
    auth: CurrentAuth,
    query_service: QueryService,
    allocations: PrescriptionAllocationRepoDep,
):
    """Spec 11.3 — how a customer sees which prescription each prescribed
    line is drawing on and how far it has got (`PENDING_REVIEW` while the
    pharmacist decides, `DISPENSED` after collection).

    The order lookup runs first and is customer-scoped, so this inherits the
    same 404-not-403 BOLA behaviour as every other nested read.
    """
    require_permission(auth, PermissionCode.ORDER_READ_SELF.value)
    order = await query_service.get_order_for_customer(order_id, customer_user_id=auth.user.id)
    rows = await allocations.list_for_order(order.id)
    return success(
        {"allocations": [prescription_allocation_out(row).model_dump(by_alias=True, mode="json") for row in rows]}
    )


@router.get("/{order_id}/required-actions", summary="List required actions for an order")
async def list_required_actions(
    order_id: uuid.UUID,
    auth: CurrentAuth,
    query_service: QueryService,
    actions: RequiredActionServiceDep,
    unresolved_only: Annotated[bool, Query(alias="unresolvedOnly")] = False,
):
    """Spec 11.4. Reads use `ORDER_READ_SELF` rather than
    `ORDER_ACTION_RESOLVE_SELF`: listing what you're waiting on is a read of
    your own order, and gating it behind the *resolve* permission would hide
    the list from a caller who can see the order it belongs to.
    """
    require_permission(auth, PermissionCode.ORDER_READ_SELF.value)
    await query_service.get_order_for_customer(order_id, customer_user_id=auth.user.id)
    rows = await actions.list_for_order(order_id, unresolved_only=unresolved_only)
    return success({"requiredActions": [required_action_out(a).model_dump(by_alias=True, mode="json") for a in rows]})


@router.post("/{order_id}/seller-orders/{seller_order_id}/cancel", summary="Cancel a seller order")
async def cancel_seller_order(
    order_id: uuid.UUID,
    seller_order_id: uuid.UUID,
    body: CancelRequest,
    auth: CurrentAuth,
    db: DbSession,
    query_service: QueryService,
    cancellations: CancellationServiceDep,
):
    """Spec 11.6. A customer may cancel while `AWAITING_PAYMENT` or
    `CONFIRMED`; once the pharmacy has started picking, cancellation has to
    come from the seller or back office — see
    `application/cancellation_service.py`'s eligibility table.
    """
    require_permission(auth, PermissionCode.ORDER_CANCEL_SELF.value)
    order = await query_service.get_order_for_customer(order_id, customer_user_id=auth.user.id)
    cancellation, seller_order = await cancellations.cancel_seller_order(
        order,
        seller_order_id,
        requester_type=CancellationRequesterType.CUSTOMER.value,
        requested_by_user_id=auth.user.id,
        reason_code=body.reason_code,
        customer_comments=body.comments,
        now=datetime.datetime.now(datetime.UTC),
    )
    await flush_and_refresh(db, cancellation, seller_order)
    return success(
        {
            "cancellation": cancellation_out(cancellation).model_dump(by_alias=True, mode="json"),
            "sellerOrder": seller_order_out(seller_order, []).model_dump(by_alias=True, mode="json"),
        }
    )


@router.post("/{order_id}/cancel", summary="Cancel a whole order")
async def cancel_order(
    order_id: uuid.UUID,
    body: CancelRequest,
    auth: CurrentAuth,
    db: DbSession,
    query_service: QueryService,
    cancellations: CancellationServiceDep,
):
    """Spec 11.7 — cancels every *eligible* seller order and reports
    per-seller outcomes. Ineligible siblings are skipped, not fatal.
    """
    require_permission(auth, PermissionCode.ORDER_CANCEL_SELF.value)
    order = await query_service.get_order_for_customer(order_id, customer_user_id=auth.user.id)
    cancellation, outcomes = await cancellations.cancel_order(
        order,
        requester_type=CancellationRequesterType.CUSTOMER.value,
        requested_by_user_id=auth.user.id,
        reason_code=body.reason_code,
        customer_comments=body.comments,
        now=datetime.datetime.now(datetime.UTC),
    )
    await flush_and_refresh(db, cancellation)
    return success(
        {
            "cancellation": cancellation_out(cancellation).model_dump(by_alias=True, mode="json"),
            "sellerOrders": outcomes,
        }
    )


@router.get("/{order_id}/cancellations/{cancellation_id}", summary="Get cancellation status")
async def get_cancellation(
    order_id: uuid.UUID,
    cancellation_id: uuid.UUID,
    auth: CurrentAuth,
    query_service: QueryService,
    cancellations: CancellationServiceDep,
):
    """Spec 11.8."""
    require_permission(auth, PermissionCode.ORDER_READ_SELF.value)
    order = await query_service.get_order_for_customer(order_id, customer_user_id=auth.user.id)
    cancellation = await cancellations.get_cancellation(order, cancellation_id)
    return success(cancellation_out(cancellation).model_dump(by_alias=True, mode="json"))
