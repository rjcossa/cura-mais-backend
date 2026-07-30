"""Checkout session APIs (Orders spec 10.1, 10.2, 10.8).

`patientId` is accepted for forward compatibility with the spec's
purchaser/patient/dependant model, but Identity has no dependant support
yet (`app.modules.identity` — same gap Appointments' own age/proxy checks
already degrade around), so it must currently be omitted or equal the
caller's own user id.
"""

from __future__ import annotations

import datetime
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Request
from fastapi.responses import JSONResponse

from app.core.envelope import ErrorEnvelope, success
from app.core.idempotency import get_idempotent_response, save_idempotent_response
from app.modules.identity.api.deps import CurrentAuth
from app.modules.identity.domain.enums import PermissionCode
from app.modules.orders.api.deps import DbSession, get_checkout_service, get_query_service, require_permission
from app.modules.orders.api.dto import seller_order_out
from app.modules.orders.application.checkout_service import CheckoutService
from app.modules.orders.application.query_service import OrderQueryService
from app.modules.orders.application.schemas import (
    AttachPrescriptionRequest,
    CheckoutItemOut,
    CheckoutOut,
    CreateCheckoutRequest,
    SubmitCheckoutResponse,
)
from app.modules.orders.domain.exceptions import OrderError

router = APIRouter(prefix="/order-checkouts", tags=["Orders — Checkout"], responses={401: {"model": ErrorEnvelope}})


def _checkout_out(checkout, items) -> dict:
    return CheckoutOut(
        id=checkout.id,
        checkout_number=checkout.checkout_number,
        status=checkout.status,
        country_code=checkout.country_code,
        currency=checkout.currency,
        checkout_mode=checkout.checkout_mode,
        calculated_subtotal=checkout.calculated_subtotal,
        calculated_tax=checkout.calculated_tax,
        calculated_delivery=checkout.calculated_delivery,
        calculated_service_fee=checkout.calculated_service_fee,
        calculated_total=checkout.calculated_total,
        expires_at=checkout.expires_at,
        version=checkout.version,
        items=[CheckoutItemOut.model_validate(i, from_attributes=True) for i in items],
    ).model_dump(by_alias=True, mode="json")


@router.post("", summary="Create checkout session")
async def create_checkout(
    request: Request,
    auth: CurrentAuth,
    body: CreateCheckoutRequest,
    db: DbSession,
    service: Annotated[CheckoutService, Depends(get_checkout_service)],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
):
    require_permission(auth, PermissionCode.ORDER_CHECKOUT_CREATE_SELF.value)
    if body.patient_id is not None and body.patient_id != auth.user.id:
        raise OrderError.for_code(
            "ORDER_ACCESS_DENIED", message="Ordering for another patient or dependant is not supported yet."
        )

    raw_body = await request.body()
    if idempotency_key:
        cached = await get_idempotent_response(db, "orders.checkout.create", idempotency_key, raw_body)
        if cached is not None:
            return JSONResponse(status_code=cached.status, content=cached.body)

    checkout = await service.create_checkout(
        customer_user_id=auth.user.id,
        patient_id=body.patient_id,
        country_code=body.country_code,
        currency=body.currency,
        checkout_mode=body.checkout_mode,
        items=body.items,
        now=datetime.datetime.now(datetime.UTC),
    )
    await db.flush()
    _, items = await service.get_checkout(checkout.id)
    body_out = success(_checkout_out(checkout, items))

    if idempotency_key:
        await save_idempotent_response(db, "orders.checkout.create", idempotency_key, raw_body, 200, body_out)
    return body_out


@router.get("/{checkout_id}", summary="Get checkout")
async def get_checkout(
    checkout_id: uuid.UUID,
    auth: CurrentAuth,
    service: Annotated[CheckoutService, Depends(get_checkout_service)],
):
    require_permission(auth, PermissionCode.ORDER_CHECKOUT_READ_SELF.value)
    checkout, items = await service.get_checkout(checkout_id)
    if checkout.customer_user_id != auth.user.id:
        raise OrderError.for_code("ORDER_CHECKOUT_NOT_FOUND")
    return success(_checkout_out(checkout, items))


@router.post("/{checkout_id}/items/{checkout_item_id}/prescription", summary="Attach a prescription to a checkout item")
async def attach_prescription(
    checkout_id: uuid.UUID,
    checkout_item_id: uuid.UUID,
    body: AttachPrescriptionRequest,
    auth: CurrentAuth,
    db: DbSession,
    service: Annotated[CheckoutService, Depends(get_checkout_service)],
):
    """Spec 10.5 — the step that makes a prescription-required line
    placeable.

    Reuses `ORDER_CHECKOUT_CREATE_SELF` rather than adding a permission
    code: attaching a prescription is part of building one's own checkout,
    and the real authorisation boundary is object-level — the prescription
    must belong to this checkout's patient, checked against the
    Prescriptions module, not against anything in the token.
    """
    require_permission(auth, PermissionCode.ORDER_CHECKOUT_CREATE_SELF.value)
    checkout, _ = await service.get_checkout(checkout_id)
    await service.attach_prescription(
        checkout,
        checkout_item_id,
        prescription_id=body.prescription_id,
        actor_user_id=auth.user.id,
        now=datetime.datetime.now(datetime.UTC),
    )
    await db.flush()
    checkout, items = await service.get_checkout(checkout_id)
    return success(_checkout_out(checkout, items))


@router.post("/{checkout_id}/submit", summary="Submit checkout (place order)")
async def submit_checkout(
    checkout_id: uuid.UUID,
    auth: CurrentAuth,
    db: DbSession,
    service: Annotated[CheckoutService, Depends(get_checkout_service)],
    query_service: Annotated[OrderQueryService, Depends(get_query_service)],
    if_match: Annotated[str | None, Header(alias="If-Match")] = None,
):
    require_permission(auth, PermissionCode.ORDER_CREATE_SELF.value)
    checkout, _ = await service.get_checkout(checkout_id)
    if checkout.customer_user_id != auth.user.id:
        raise OrderError.for_code("ORDER_CHECKOUT_NOT_FOUND")

    expected_version = int(if_match.strip('"')) if if_match else checkout.version

    order = await service.submit_checkout(
        checkout, actor_user_id=auth.user.id, expected_version=expected_version, now=datetime.datetime.now(datetime.UTC)
    )
    await db.flush()

    seller_orders = await query_service.get_seller_orders(order.id)
    all_items = await query_service.get_items_for_order(order.id)
    seller_orders_out = [
        seller_order_out(so, [i for i in all_items if i.seller_order_id == so.id]) for so in seller_orders
    ]

    response = SubmitCheckoutResponse(
        order_id=order.id, order_number=order.order_number, status=order.status, seller_orders=seller_orders_out
    )
    return success(response.model_dump(by_alias=True, mode="json"))
