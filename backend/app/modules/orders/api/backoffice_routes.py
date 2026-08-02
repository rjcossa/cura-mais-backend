"""Back-office order APIs (Orders spec 13.1, 13.2, 13.5), plus a
"simulate-payment-outcome" endpoint standing in for the missing Payments
webhook — same pattern as
`app.modules.appointments.api.backoffice_routes.simulate_payment_event`.

Operational cancellation (13.5) is built. Saga detail and retry (13.3,
13.4), standalone refunds (13.6), corrections (13.7), reconciliation
(13.8), and export (13.9) still depend on things that don't exist — there
is no saga machinery, no refund aggregate independent of a cancellation,
and no reconciliation report table. The *scheduled* half of 13.8 does
exist: see `application/scheduled_tasks.py`'s parent-status reconciliation.
"""

from __future__ import annotations

import datetime
import uuid
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Query

from app.core.envelope import ErrorEnvelope, success
from app.modules.identity.api.deps import CurrentAuth
from app.modules.identity.domain.enums import PermissionCode
from app.modules.orders.api.deps import (
    CancellationServiceDep,
    DbSession,
    PaymentServiceDep,
    QueryServiceDep,
    RequiredActionServiceDep,
    flush_and_refresh,
    require_permission,
)
from app.modules.orders.api.dto import cancellation_out, external_reference_out, required_action_out, seller_order_out
from app.modules.orders.application.schemas import (
    CancelRequest,
    OrderSummaryOut,
    PageMetaOut,
    SimulatePaymentOutcomeRequest,
)
from app.modules.orders.domain.enums import CancellationRequesterType
from app.modules.orders.infrastructure.repositories import SqlAlchemyOrderExternalReferenceRepository

router = APIRouter(
    prefix="/back-office/orders", tags=["Orders — Back Office"], responses={401: {"model": ErrorEnvelope}}
)


@router.get("", summary="Search orders")
async def search_orders(
    auth: CurrentAuth,
    service: QueryServiceDep,
    status: Annotated[str | None, Query()] = None,
    order_number: Annotated[str | None, Query(alias="orderNumber")] = None,
    page: Annotated[int, Query(ge=0)] = 0,
    size: Annotated[int, Query(ge=1, le=100)] = 20,
):
    require_permission(auth, PermissionCode.ORDER_SEARCH.value)
    orders, total = await service.search_back_office(status=status, order_number=order_number, page=page, size=size)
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


@router.get("/{order_id}", summary="Get order detail")
async def get_order_detail(order_id: uuid.UUID, auth: CurrentAuth, service: QueryServiceDep):
    require_permission(auth, PermissionCode.ORDER_READ.value)
    order = await service.get_order_for_back_office(order_id)
    seller_orders = await service.get_seller_orders(order.id)
    all_items = await service.get_items_for_order(order.id)
    items_by_seller_order: dict[uuid.UUID, list] = {}
    for item in all_items:
        items_by_seller_order.setdefault(item.seller_order_id, []).append(item)

    return success(
        {
            "id": str(order.id),
            "orderNumber": order.order_number,
            "status": order.status,
            "currency": order.currency,
            "customerUserId": str(order.customer_user_id),
            "totals": {
                "subtotal": str(order.subtotal_amount),
                "discount": str(order.discount_amount),
                "tax": str(order.tax_amount),
                "delivery": str(order.delivery_amount),
                "total": str(order.total_amount),
                "captured": str(order.captured_amount),
                "refunded": str(order.refunded_amount),
            },
            "sellerOrders": [
                seller_order_out(so, items_by_seller_order.get(so.id, [])).model_dump(by_alias=True, mode="json")
                for so in seller_orders
            ],
            "version": order.version,
        }
    )


@router.post(
    "/{order_id}/seller-orders/{seller_order_id}/simulate-payment",
    summary="Simulate a payment webhook (stand-in for the Payments module)",
)
async def simulate_payment_outcome(
    order_id: uuid.UUID,
    seller_order_id: uuid.UUID,
    body: SimulatePaymentOutcomeRequest,
    auth: CurrentAuth,
    payment_service: PaymentServiceDep,
):
    require_permission(auth, PermissionCode.ORDER_CORRECT.value)
    now = datetime.datetime.now(datetime.UTC)
    if body.outcome == "COMPLETED":
        seller_order = await payment_service.handle_payment_completed(
            seller_order_id,
            payment_reference=body.payment_reference,
            amount=body.amount if body.amount is not None else Decimal("0"),
            currency=body.currency or "MZN",
            event_id=uuid.uuid4(),
            actor_user_id=auth.user.id,
            now=now,
        )
    else:
        seller_order = await payment_service.handle_payment_failed(
            seller_order_id,
            payment_reference=body.payment_reference,
            reason=body.reason,
            event_id=uuid.uuid4(),
            actor_user_id=auth.user.id,
            now=now,
        )
    return success(
        {
            "id": str(seller_order.id),
            "commercialStatus": seller_order.commercial_status,
            "paymentStatus": seller_order.payment_status,
        }
    )


@router.get("/{order_id}/timeline", summary="Get order support timeline")
async def get_order_timeline(
    order_id: uuid.UUID,
    auth: CurrentAuth,
    db: DbSession,
    service: QueryServiceDep,
    actions: RequiredActionServiceDep,
    cancellations: CancellationServiceDep,
):
    """The support view spec 13.2 describes: what this order is waiting on,
    what has been cancelled, and which external records it touches.

    This is where `order_external_references` (spec 19.11) earns its keep —
    a reviewer answering "did the refund actually go through" or "which
    reservation does this hold" previously had to join across the two
    module-specific projection tables by hand.
    """
    require_permission(auth, PermissionCode.ORDER_TIMELINE_READ.value)
    order = await service.get_order_for_back_office(order_id)
    references = await SqlAlchemyOrderExternalReferenceRepository(db).list_for_order(order.id)
    return success(
        {
            "orderId": str(order.id),
            "orderNumber": order.order_number,
            "status": order.status,
            "requiredActions": [
                required_action_out(a).model_dump(by_alias=True, mode="json")
                for a in await actions.list_for_order(order.id, unresolved_only=False)
            ],
            "cancellations": [
                cancellation_out(c).model_dump(by_alias=True, mode="json")
                for c in await cancellations.list_cancellations(order.id)
            ],
            "externalReferences": [
                external_reference_out(r).model_dump(by_alias=True, mode="json") for r in references
            ],
        }
    )


@router.post("/{order_id}/cancel", summary="Request operational cancellation")
async def operational_cancellation(
    order_id: uuid.UUID,
    body: CancelRequest,
    auth: CurrentAuth,
    db: DbSession,
    service: QueryServiceDep,
    cancellations: CancellationServiceDep,
    seller_order_id: Annotated[uuid.UUID | None, Query(alias="sellerOrderId")] = None,
):
    """Spec 13.5. Gated on `ORDER_CANCEL_OVERRIDE`, and with the widest
    eligibility of the three requester types — back office can also cancel
    from `PROCESSING`, `READY`, and `ON_HOLD`, which is the whole point of an
    *override*.

    Scope is one seller order when `sellerOrderId` is supplied, otherwise
    every eligible seller order on the parent.
    """
    require_permission(auth, PermissionCode.ORDER_CANCEL_OVERRIDE.value)
    order = await service.get_order_for_back_office(order_id)
    now = datetime.datetime.now(datetime.UTC)

    if seller_order_id is not None:
        cancellation, seller_order = await cancellations.cancel_seller_order(
            order,
            seller_order_id,
            requester_type=CancellationRequesterType.BACK_OFFICE.value,
            requested_by_user_id=auth.user.id,
            reason_code=body.reason_code,
            internal_comments=body.comments,
            now=now,
        )
        await flush_and_refresh(db, cancellation, seller_order)
        return success(
            {
                "cancellation": cancellation_out(cancellation).model_dump(by_alias=True, mode="json"),
                "sellerOrder": seller_order_out(seller_order, []).model_dump(by_alias=True, mode="json"),
            }
        )

    cancellation, outcomes = await cancellations.cancel_order(
        order,
        requester_type=CancellationRequesterType.BACK_OFFICE.value,
        requested_by_user_id=auth.user.id,
        reason_code=body.reason_code,
        internal_comments=body.comments,
        now=now,
    )
    await flush_and_refresh(db, cancellation)
    return success(
        {
            "cancellation": cancellation_out(cancellation).model_dump(by_alias=True, mode="json"),
            "sellerOrders": outcomes,
        }
    )
