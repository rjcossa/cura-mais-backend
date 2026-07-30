"""Repository ports (protocols) the Orders application layer depends on.
Same rationale as every other module's `domain/repositories.py`: services
depend on these Protocols, never on `infrastructure.repositories` directly,
so unit tests can substitute fakes/mocks for the database.

Scoped so far to Iterations 1-2 (checkout, placement, core order model,
read APIs). Prescription-allocation/inventory-reservation/payment-
allocation/fulfilment-group/cancellation/refund/return/dispute/saga
repository protocols are added once those services are built.
"""

from __future__ import annotations

import datetime
import uuid
from typing import Protocol

from app.modules.orders.domain.models import (
    Order,
    OrderCheckoutItem,
    OrderCheckoutSession,
    OrderInventoryReservation,
    OrderItem,
    OrderItemHistory,
    OrderParty,
    OrderPaymentAllocation,
    OrderPricingComponent,
    OrderStatusHistory,
    SellerOrder,
    SellerOrderStatusHistory,
)


class OrderCheckoutSessionRepository(Protocol):
    async def add(self, checkout: OrderCheckoutSession) -> None: ...
    async def get_by_id(self, checkout_id: uuid.UUID) -> OrderCheckoutSession | None: ...
    async def get_by_id_for_update(self, checkout_id: uuid.UUID) -> OrderCheckoutSession | None: ...
    async def next_number(self, *, now: datetime.datetime) -> str: ...


class OrderCheckoutItemRepository(Protocol):
    async def add_many(self, items: list[OrderCheckoutItem]) -> None: ...
    async def list_for_checkout(self, checkout_id: uuid.UUID) -> list[OrderCheckoutItem]: ...


class OrderRepository(Protocol):
    async def add(self, order: Order) -> None: ...
    async def get_by_id(self, order_id: uuid.UUID) -> Order | None: ...
    async def get_by_id_for_update(self, order_id: uuid.UUID) -> Order | None: ...
    async def get_by_checkout_id(self, checkout_id: uuid.UUID) -> Order | None: ...
    async def next_number(self, *, now: datetime.datetime) -> str: ...
    async def search(
        self,
        *,
        customer_user_id: uuid.UUID | None = None,
        status: str | None = None,
        order_number: str | None = None,
        page: int = 0,
        size: int = 20,
    ) -> tuple[list[Order], int]: ...


class SellerOrderRepository(Protocol):
    async def add(self, seller_order: SellerOrder) -> None: ...
    async def get_by_id(self, seller_order_id: uuid.UUID) -> SellerOrder | None: ...
    async def get_by_id_for_update(self, seller_order_id: uuid.UUID) -> SellerOrder | None: ...
    async def list_for_order(self, order_id: uuid.UUID) -> list[SellerOrder]: ...
    async def next_number(self, *, now: datetime.datetime) -> str: ...
    async def search(
        self,
        *,
        branch_id: uuid.UUID | None = None,
        seller_id: uuid.UUID | None = None,
        commercial_status: str | None = None,
        page: int = 0,
        size: int = 50,
    ) -> tuple[list[SellerOrder], int]: ...


class OrderItemRepository(Protocol):
    async def add_many(self, items: list[OrderItem]) -> None: ...
    async def list_for_order(self, order_id: uuid.UUID) -> list[OrderItem]: ...
    async def list_for_seller_order(self, seller_order_id: uuid.UUID) -> list[OrderItem]: ...


class OrderPartyRepository(Protocol):
    async def add_many(self, parties: list[OrderParty]) -> None: ...
    async def list_for_order(self, order_id: uuid.UUID) -> list[OrderParty]: ...


class OrderPricingComponentRepository(Protocol):
    async def add_many(self, components: list[OrderPricingComponent]) -> None: ...
    async def list_for_order(self, order_id: uuid.UUID) -> list[OrderPricingComponent]: ...


class OrderHistoryRepository(Protocol):
    """Covers all three append-only history tables (spec 19.22-19.24) —
    one narrow protocol since every method is a single `add`, and services
    always write all three together at a placement/transition boundary.
    """

    async def add_order_status(self, entry: OrderStatusHistory) -> None: ...
    async def add_seller_order_status(self, entry: SellerOrderStatusHistory) -> None: ...
    async def add_item_history(self, entry: OrderItemHistory) -> None: ...


class OrderInventoryReservationRepository(Protocol):
    async def add(self, reservation: OrderInventoryReservation) -> None: ...
    async def get_by_seller_order(self, seller_order_id: uuid.UUID) -> OrderInventoryReservation | None: ...
    async def get_by_seller_order_for_update(self, seller_order_id: uuid.UUID) -> OrderInventoryReservation | None: ...


class OrderPaymentAllocationRepository(Protocol):
    async def add(self, allocation: OrderPaymentAllocation) -> None: ...
    async def get_by_seller_order(self, seller_order_id: uuid.UUID) -> OrderPaymentAllocation | None: ...
    async def list_for_order(self, order_id: uuid.UUID) -> list[OrderPaymentAllocation]: ...


class OrderProcessedEventRepository(Protocol):
    async def has_processed(self, event_id: uuid.UUID) -> bool: ...
    async def mark_processed(self, event_id: uuid.UUID, event_type: str) -> None: ...


class OutboxRepository(Protocol):
    async def enqueue(
        self, event_type: str, payload: dict, *, aggregate_id: uuid.UUID | None = None, aggregate_type: str = "Order"
    ) -> None: ...
