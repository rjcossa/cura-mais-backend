"""FastAPI dependency wiring for the Orders module. Same rationale as
every other module's `api/deps.py`: each factory builds a fresh set of
repositories/adapters bound to the current request's `AsyncSession`.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.database import get_db
from app.core.exceptions import PermissionDeniedError
from app.modules.identity.api.deps import CurrentAuth
from app.modules.orders.application.cancellation_service import CancellationService
from app.modules.orders.application.checkout_service import CheckoutService
from app.modules.orders.application.fulfilment_service import FulfilmentService
from app.modules.orders.application.payment_service import PaymentService
from app.modules.orders.application.query_service import OrderQueryService
from app.modules.orders.application.required_action_service import RequiredActionService
from app.modules.orders.infrastructure.pharmacies_adapter import PharmaciesAdapter
from app.modules.orders.infrastructure.prescriptions_adapter import PrescriptionsAdapter
from app.modules.orders.infrastructure.repositories import (
    SqlAlchemyOrderCancellationRepository,
    SqlAlchemyOrderCheckoutItemRepository,
    SqlAlchemyOrderCheckoutSessionRepository,
    SqlAlchemyOrderExternalReferenceRepository,
    SqlAlchemyOrderHistoryRepository,
    SqlAlchemyOrderInventoryReservationRepository,
    SqlAlchemyOrderItemRepository,
    SqlAlchemyOrderPartyRepository,
    SqlAlchemyOrderPaymentAllocationRepository,
    SqlAlchemyOrderPrescriptionAllocationRepository,
    SqlAlchemyOrderPricingComponentRepository,
    SqlAlchemyOrderProcessedEventRepository,
    SqlAlchemyOrderRepository,
    SqlAlchemyOrderRequiredActionRepository,
    SqlAlchemyOutboxRepository,
    SqlAlchemySellerOrderRepository,
)

# Reused directly rather than re-implemented: Orders' "seller" is always a
# pharmacy branch this session, and Pharmacies already owns the
# `pharmacy_staff_assignments`-backed scoping dependency for "which
# pharmacy does this caller act for" (same idiom
# `app.modules.appointments.api.deps.require_provider_id` sets for
# providers).
from app.modules.pharmacies.api.deps import CurrentPharmacyId
from app.shared.payments.port import get_payment_adapter

DbSession = Annotated[AsyncSession, Depends(get_db)]


async def flush_and_refresh(db: AsyncSession, *objects) -> None:
    """Call after a route mutates an already-persistent entity (not a
    fresh `add()`) and is about to serialize it in the response —
    required under async SQLAlchemy so `version`/`updated_at`/server-side
    defaults are current before the response is built.
    """
    await db.flush()
    for obj in objects:
        await db.refresh(obj)


def _repos(db: AsyncSession) -> dict:
    return {
        "checkouts": SqlAlchemyOrderCheckoutSessionRepository(db),
        "checkout_items": SqlAlchemyOrderCheckoutItemRepository(db),
        "orders": SqlAlchemyOrderRepository(db),
        "seller_orders": SqlAlchemySellerOrderRepository(db),
        "order_items": SqlAlchemyOrderItemRepository(db),
        "parties": SqlAlchemyOrderPartyRepository(db),
        "pricing_components": SqlAlchemyOrderPricingComponentRepository(db),
        "history": SqlAlchemyOrderHistoryRepository(db),
        "outbox": SqlAlchemyOutboxRepository(db),
        "inventory_reservations": SqlAlchemyOrderInventoryReservationRepository(db),
        "payment_allocations": SqlAlchemyOrderPaymentAllocationRepository(db),
        "processed_events": SqlAlchemyOrderProcessedEventRepository(db),
        "required_actions": SqlAlchemyOrderRequiredActionRepository(db),
        "external_references": SqlAlchemyOrderExternalReferenceRepository(db),
        "cancellations": SqlAlchemyOrderCancellationRepository(db),
        "prescription_allocations": SqlAlchemyOrderPrescriptionAllocationRepository(db),
    }


def _prescriptions_adapter(db: AsyncSession) -> PrescriptionsAdapter:
    """Built fresh per call site (never a module-level singleton) so it
    binds to this request's session — the same rule every other
    cross-module adapter in this codebase follows.
    """
    return PrescriptionsAdapter(db, get_settings())


def _required_action_service(r: dict) -> RequiredActionService:
    """Built per request from an already-constructed repo bundle, so every
    service that opens or closes an action in a single request shares one
    instance (and therefore one session) rather than each making its own.
    """
    return RequiredActionService(r["required_actions"], r["outbox"])


def get_checkout_service(db: DbSession) -> CheckoutService:
    r = _repos(db)
    return CheckoutService(
        r["checkouts"],
        r["checkout_items"],
        r["orders"],
        r["seller_orders"],
        r["order_items"],
        r["parties"],
        r["pricing_components"],
        r["history"],
        r["outbox"],
        PharmaciesAdapter(db),
        r["inventory_reservations"],
        r["external_references"],
        _required_action_service(r),
        _prescriptions_adapter(db),
        r["prescription_allocations"],
        get_settings(),
    )


def get_query_service(db: DbSession) -> OrderQueryService:
    r = _repos(db)
    return OrderQueryService(r["orders"], r["seller_orders"], r["order_items"])


def get_payment_service(db: DbSession) -> PaymentService:
    r = _repos(db)
    return PaymentService(
        r["orders"],
        r["seller_orders"],
        r["order_items"],
        r["payment_allocations"],
        r["inventory_reservations"],
        r["processed_events"],
        r["history"],
        r["outbox"],
        PharmaciesAdapter(db),
        get_payment_adapter(),
        r["external_references"],
        _required_action_service(r),
    )


def get_cancellation_service(db: DbSession) -> CancellationService:
    r = _repos(db)
    return CancellationService(
        r["orders"],
        r["seller_orders"],
        r["order_items"],
        r["payment_allocations"],
        r["inventory_reservations"],
        r["cancellations"],
        r["external_references"],
        r["history"],
        r["outbox"],
        PharmaciesAdapter(db),
        get_payment_adapter(),
        _required_action_service(r),
        _prescriptions_adapter(db),
        r["prescription_allocations"],
    )


def get_fulfilment_service(db: DbSession) -> FulfilmentService:
    r = _repos(db)
    return FulfilmentService(
        r["orders"],
        r["seller_orders"],
        r["order_items"],
        r["inventory_reservations"],
        r["history"],
        r["outbox"],
        PharmaciesAdapter(db),
        _required_action_service(r),
        _prescriptions_adapter(db),
        r["prescription_allocations"],
        r["external_references"],
        get_settings(),
    )


def get_prescription_allocation_repository(db: DbSession) -> SqlAlchemyOrderPrescriptionAllocationRepository:
    return SqlAlchemyOrderPrescriptionAllocationRepository(db)


def get_required_action_service(db: DbSession) -> RequiredActionService:
    return _required_action_service(_repos(db))


QueryServiceDep = Annotated[OrderQueryService, Depends(get_query_service)]
PaymentServiceDep = Annotated[PaymentService, Depends(get_payment_service)]
CancellationServiceDep = Annotated[CancellationService, Depends(get_cancellation_service)]
FulfilmentServiceDep = Annotated[FulfilmentService, Depends(get_fulfilment_service)]
RequiredActionServiceDep = Annotated[RequiredActionService, Depends(get_required_action_service)]
PrescriptionAllocationRepoDep = Annotated[
    SqlAlchemyOrderPrescriptionAllocationRepository, Depends(get_prescription_allocation_repository)
]


def require_permission(auth: CurrentAuth, code: str) -> None:
    if code not in auth.claims.permissions:
        raise PermissionDeniedError()


__all__ = [
    "CancellationServiceDep",
    "CurrentPharmacyId",
    "DbSession",
    "FulfilmentServiceDep",
    "PaymentServiceDep",
    "PrescriptionAllocationRepoDep",
    "QueryServiceDep",
    "RequiredActionServiceDep",
    "flush_and_refresh",
    "get_cancellation_service",
    "get_checkout_service",
    "get_fulfilment_service",
    "get_payment_service",
    "get_prescription_allocation_repository",
    "get_query_service",
    "get_required_action_service",
    "require_permission",
]
