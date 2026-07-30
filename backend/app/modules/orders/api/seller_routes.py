"""Seller/pharmacy operations APIs (Orders spec 12.1, 12.2, 12.4, 12.6,
12.8, 12.9, plus the collection half of 12.7).

Scoped to `CurrentPharmacyId` — the caller's own pharmacy, resolved from
their active `pharmacy_staff_assignments` row, exactly like Pharmacies'
own self-service routes (`app.modules.pharmacies.api.deps.require_pharmacy_staff`).

`accept` (12.3) exists again since Iteration 4 made `AWAITING_SELLER`
reachable — it is a pharmacist's prescription-review decision, not a generic
acknowledgement; see `application/fulfilment_service.py`'s module docstring.
Still not built: `proposeChange` (12.5), which needs a requote path, and
`returns/{returnId}/decision` (12.10), which needs the returns aggregate.

`If-Match` is honoured on every write here, same optimistic-locking idiom
as the checkout submit route: pass the seller order's `version` to be told
about a concurrent change instead of silently overwriting it.
"""

from __future__ import annotations

import datetime
import uuid
from typing import Annotated

from fastapi import APIRouter, Header, Query

from app.core.envelope import ErrorEnvelope, success
from app.modules.identity.api.deps import CurrentAuth
from app.modules.identity.domain.enums import PermissionCode
from app.modules.orders.api.deps import (
    CancellationServiceDep,
    CurrentPharmacyId,
    DbSession,
    FulfilmentServiceDep,
    QueryServiceDep,
    flush_and_refresh,
    require_permission,
)
from app.modules.orders.api.deps import PrescriptionAllocationRepoDep
from app.modules.orders.api.dto import cancellation_out, prescription_allocation_out, seller_order_out
from app.modules.orders.application.schemas import (
    AcceptSellerOrderRequest,
    RejectSellerOrderRequest,
    SellerCancelRequest,
)
from app.modules.orders.domain.enums import CancellationRequesterType
from app.modules.orders.domain.exceptions import OrderError

router = APIRouter(prefix="/seller-orders", tags=["Orders — Seller"], responses={401: {"model": ErrorEnvelope}})

IfMatch = Annotated[str | None, Header(alias="If-Match")]


def _expected_version(if_match: str | None) -> int | None:
    """Parses a strong or weak ETag into a version number.

    Absent means "no optimistic-lock assertion" (`None`), so a client that
    doesn't do ETags can still call these endpoints. A *present but
    malformed* header is rejected rather than quietly treated as absent:
    silently ignoring it would turn a client's attempt to guard against
    concurrent modification into an unguarded write, which is the opposite
    of what it asked for.
    """
    if not if_match:
        return None
    candidate = if_match.strip()
    if candidate.startswith("W/"):
        candidate = candidate[2:]
    try:
        return int(candidate.strip('"'))
    except ValueError as exc:
        raise OrderError.for_code(
            "SELLER_ORDER_VERSION_CONFLICT",
            message="The If-Match header must contain the seller order's version number.",
            details={"ifMatch": if_match},
        ) from exc


@router.get("", summary="Search seller orders")
async def search_seller_orders(
    auth: CurrentAuth,
    seller_id: CurrentPharmacyId,
    service: QueryServiceDep,
    commercial_status: Annotated[str | None, Query()] = None,
    page: Annotated[int, Query(ge=0)] = 0,
    size: Annotated[int, Query(ge=1, le=200)] = 50,
):
    require_permission(auth, PermissionCode.SELLER_ORDER_SEARCH.value)
    seller_orders, total = await service.search_seller_orders_for_seller(
        seller_id, commercial_status=commercial_status, page=page, size=size
    )
    return success(
        {
            "sellerOrders": [seller_order_out(so, []).model_dump(by_alias=True, mode="json") for so in seller_orders],
            "meta": {"page": page, "size": size, "total": total},
        }
    )


@router.get("/{seller_order_id}", summary="Get seller order")
async def get_seller_order(seller_order_id: uuid.UUID, auth: CurrentAuth, seller_id: CurrentPharmacyId, service: QueryServiceDep):
    require_permission(auth, PermissionCode.SELLER_ORDER_READ.value)
    seller_order, items = await service.get_seller_order_for_seller(seller_order_id, seller_id=seller_id)
    return success(seller_order_out(seller_order, items).model_dump(by_alias=True, mode="json"))


async def _respond(db, service: QueryServiceDep, seller_order, seller_id: uuid.UUID) -> dict:
    """Flushes the mutation, then re-reads the items so the response shows
    the *post*-transition item statuses and quantities rather than the
    values the service loaded before mutating them.
    """
    await flush_and_refresh(db, seller_order)
    _, items = await service.get_seller_order_for_seller(seller_order.id, seller_id=seller_id)
    return seller_order_out(seller_order, items).model_dump(by_alias=True, mode="json")


@router.get("/{seller_order_id}/prescription-allocations", summary="List this seller order's prescription allocations")
async def list_seller_order_prescription_allocations(
    seller_order_id: uuid.UUID,
    auth: CurrentAuth,
    seller_id: CurrentPharmacyId,
    service: QueryServiceDep,
    allocations: PrescriptionAllocationRepoDep,
):
    """What the dispensing queue reads: which prescribed lines this order
    covers and how far each has got. Scope-checked through the seller-order
    read first, so a pharmacy can't enumerate another's allocations.
    """
    require_permission(auth, PermissionCode.SELLER_ORDER_READ.value)
    await service.get_seller_order_for_seller(seller_order_id, seller_id=seller_id)
    rows = await allocations.list_for_seller_order(seller_order_id)
    return success(
        {"allocations": [prescription_allocation_out(row).model_dump(by_alias=True, mode="json") for row in rows]}
    )


@router.post("/{seller_order_id}/accept", summary="Accept seller order (pharmacist prescription review)")
async def accept_seller_order(
    seller_order_id: uuid.UUID,
    body: AcceptSellerOrderRequest,
    auth: CurrentAuth,
    seller_id: CurrentPharmacyId,
    db: DbSession,
    query_service: QueryServiceDep,
    fulfilment: FulfilmentServiceDep,
    if_match: IfMatch = None,
):
    """Spec 12.3. `AWAITING_SELLER -> AWAITING_PAYMENT`.

    Only prescription orders reach `AWAITING_SELLER`, so this is in practice
    the pharmacist's review decision: it writes a real
    `PrescriptionPharmacyReview` into the Prescriptions module and is
    refused with `ORDER_PRESCRIPTION_PHARMACIST_REQUIRED` (403) for branch
    staff who aren't pharmacists — a stricter check than the
    `CurrentPharmacyId` scoping every other seller route relies on.
    """
    require_permission(auth, PermissionCode.SELLER_ORDER_ACCEPT.value)
    seller_order = await fulfilment.accept(
        seller_order_id,
        seller_id=seller_id,
        actor_user_id=auth.user.id,
        patient_identity_confirmed=body.patient_identity_confirmed,
        signature_confirmed=body.signature_confirmed,
        pharmacist_attestation=body.pharmacist_attestation,
        comments=body.comments,
        expected_version=_expected_version(if_match),
        now=datetime.datetime.now(datetime.UTC),
    )
    return success(await _respond(db, query_service, seller_order, seller_id))


@router.post("/{seller_order_id}/reject", summary="Reject seller order")
async def reject_seller_order(
    seller_order_id: uuid.UUID,
    body: RejectSellerOrderRequest,
    auth: CurrentAuth,
    seller_id: CurrentPharmacyId,
    db: DbSession,
    query_service: QueryServiceDep,
    fulfilment: FulfilmentServiceDep,
    if_match: IfMatch = None,
):
    """Spec 12.4. Valid only while the order is `AWAITING_PAYMENT` — a paid
    order has to be cancelled (which refunds), not rejected.
    """
    require_permission(auth, PermissionCode.SELLER_ORDER_REJECT.value)
    seller_order = await fulfilment.reject(
        seller_order_id,
        seller_id=seller_id,
        actor_user_id=auth.user.id,
        reason_code=body.reason_code,
        customer_message=body.customer_message,
        internal_comments=body.internal_comments,
        expected_version=_expected_version(if_match),
        now=datetime.datetime.now(datetime.UTC),
    )
    return success(await _respond(db, query_service, seller_order, seller_id))


@router.post("/{seller_order_id}/fulfilment/start", summary="Start fulfilment")
async def start_fulfilment(
    seller_order_id: uuid.UUID,
    auth: CurrentAuth,
    seller_id: CurrentPharmacyId,
    db: DbSession,
    query_service: QueryServiceDep,
    fulfilment: FulfilmentServiceDep,
    if_match: IfMatch = None,
):
    """Spec 12.6. `CONFIRMED -> PROCESSING`.

    Reuses `SELLER_ORDER_ACCEPT` rather than adding a new permission code:
    the Orders spec's own permission list (20.2) has no
    fulfilment-start/ready entries, and "may progress a seller order this
    pharmacy owns" is the closest existing grant. Same reasoning the
    back-office simulate-payment endpoint reuses `ORDER_CORRECT`.
    """
    require_permission(auth, PermissionCode.SELLER_ORDER_ACCEPT.value)
    seller_order = await fulfilment.start_fulfilment(
        seller_order_id,
        seller_id=seller_id,
        actor_user_id=auth.user.id,
        expected_version=_expected_version(if_match),
        now=datetime.datetime.now(datetime.UTC),
    )
    return success(await _respond(db, query_service, seller_order, seller_id))


@router.post("/{seller_order_id}/ready", summary="Mark ready for collection")
async def mark_ready(
    seller_order_id: uuid.UUID,
    auth: CurrentAuth,
    seller_id: CurrentPharmacyId,
    db: DbSession,
    query_service: QueryServiceDep,
    fulfilment: FulfilmentServiceDep,
    if_match: IfMatch = None,
):
    """Spec 12.8. `PROCESSING -> READY`."""
    require_permission(auth, PermissionCode.SELLER_ORDER_ACCEPT.value)
    seller_order = await fulfilment.mark_ready(
        seller_order_id,
        seller_id=seller_id,
        actor_user_id=auth.user.id,
        expected_version=_expected_version(if_match),
        now=datetime.datetime.now(datetime.UTC),
    )
    return success(await _respond(db, query_service, seller_order, seller_id))


@router.post("/{seller_order_id}/collected", summary="Record collection (completes the seller order)")
async def mark_collected(
    seller_order_id: uuid.UUID,
    auth: CurrentAuth,
    seller_id: CurrentPharmacyId,
    db: DbSession,
    query_service: QueryServiceDep,
    fulfilment: FulfilmentServiceDep,
    if_match: IfMatch = None,
):
    """The collection half of spec 12.7. `READY -> COMPLETED` — the edge
    that lets the parent order finally derive `FULFILLED`.

    Exposed as a seller route rather than the spec's service-authenticated
    `/api/v1/internal/...` fulfilment-events endpoint: there is no
    service-to-service auth scheme in this codebase, and for a
    collection-only build the person recording the handover is branch staff.
    """
    require_permission(auth, PermissionCode.SELLER_ORDER_ACCEPT.value)
    seller_order = await fulfilment.mark_collected(
        seller_order_id,
        seller_id=seller_id,
        actor_user_id=auth.user.id,
        expected_version=_expected_version(if_match),
        now=datetime.datetime.now(datetime.UTC),
    )
    return success(await _respond(db, query_service, seller_order, seller_id))


@router.post("/{seller_order_id}/cancel", summary="Request seller cancellation")
async def seller_cancel(
    seller_order_id: uuid.UUID,
    body: SellerCancelRequest,
    auth: CurrentAuth,
    seller_id: CurrentPharmacyId,
    db: DbSession,
    query_service: QueryServiceDep,
    cancellations: CancellationServiceDep,
    if_match: IfMatch = None,
):
    """Spec 12.9. Unlike the customer's own cancel (11.6), a seller may
    cancel work already underway (`PROCESSING`/`READY`) — they're the ones
    who can actually stop it. Committed stock is returned to on-hand and any
    captured payment is refunded.
    """
    require_permission(auth, PermissionCode.SELLER_ORDER_CANCELLATION_REQUEST.value)
    # Both lookups are seller-scoped, so a pharmacy can never reach a seller
    # order — or its parent order — belonging to another pharmacy.
    seller_order, _ = await query_service.get_seller_order_for_seller(seller_order_id, seller_id=seller_id)
    order = await query_service.get_order_for_seller(seller_order.order_id, seller_id=seller_id)
    cancellation, seller_order = await cancellations.cancel_seller_order(
        order,
        seller_order_id,
        requester_type=CancellationRequesterType.SELLER.value,
        requested_by_user_id=auth.user.id,
        reason_code=body.reason_code,
        customer_comments=body.customer_message,
        internal_comments=body.internal_comments,
        expected_version=_expected_version(if_match),
        now=datetime.datetime.now(datetime.UTC),
    )
    await flush_and_refresh(db, cancellation, seller_order)
    return success(
        {
            "cancellation": cancellation_out(cancellation).model_dump(by_alias=True, mode="json"),
            "sellerOrder": seller_order_out(seller_order, []).model_dump(by_alias=True, mode="json"),
        }
    )
