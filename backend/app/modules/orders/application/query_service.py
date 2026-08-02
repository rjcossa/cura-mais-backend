"""Read-side queries for orders (Orders spec section 14.1, APIs 11.1-11.3,
13.1-13.2). Relationship-based access control (spec 20.4, 20.7): a
customer may only ever reach their own orders; nested seller-order IDs
are verified against the resolved parent, never trusted bare (BOLA
resistance) — a seller order requested under the wrong parent order ID
returns the same not-found error as a nonexistent one.
"""

from __future__ import annotations

import uuid

from app.modules.orders.domain.exceptions import OrderError
from app.modules.orders.domain.models import Order, OrderItem, SellerOrder


class OrderQueryService:
    def __init__(self, orders, seller_orders, order_items) -> None:
        self._orders = orders
        self._seller_orders = seller_orders
        self._order_items = order_items

    async def get_order_for_customer(self, order_id: uuid.UUID, *, customer_user_id: uuid.UUID) -> Order:
        order = await self._orders.get_by_id(order_id)
        if order is None or order.customer_user_id != customer_user_id:
            raise OrderError.for_code("ORDER_NOT_FOUND")
        return order

    async def get_order_for_back_office(self, order_id: uuid.UUID) -> Order:
        order = await self._orders.get_by_id(order_id)
        if order is None:
            raise OrderError.for_code("ORDER_NOT_FOUND")
        return order

    async def get_order_for_seller(self, order_id: uuid.UUID, *, seller_id: uuid.UUID) -> Order:
        """The parent of a seller order this pharmacy owns.

        A seller legitimately needs the parent (cancellation is scoped to an
        order plus one of its seller orders), but must not be able to reach
        an arbitrary parent by id. Access is derived from the children rather
        than asserted: if none of this order's seller orders belong to
        `seller_id`, the order is reported as not found — no separate 403,
        same non-enumerable shape as the customer path.
        """
        order = await self._orders.get_by_id(order_id)
        if order is None:
            raise OrderError.for_code("ORDER_NOT_FOUND")
        children = await self._seller_orders.list_for_order(order_id)
        if not any(child.seller_id == seller_id for child in children):
            raise OrderError.for_code("ORDER_NOT_FOUND")
        return order

    async def list_orders_for_customer(
        self, customer_user_id: uuid.UUID, *, status: str | None, page: int, size: int
    ) -> tuple[list[Order], int]:
        return await self._orders.search(customer_user_id=customer_user_id, status=status, page=page, size=size)

    async def search_back_office(
        self, *, status: str | None, order_number: str | None, page: int, size: int
    ) -> tuple[list[Order], int]:
        return await self._orders.search(status=status, order_number=order_number, page=page, size=size)

    async def get_seller_orders(self, order_id: uuid.UUID) -> list[SellerOrder]:
        return await self._seller_orders.list_for_order(order_id)

    async def get_seller_order_for_customer(
        self, order_id: uuid.UUID, seller_order_id: uuid.UUID, *, customer_user_id: uuid.UUID
    ) -> tuple[Order, SellerOrder, list[OrderItem]]:
        order = await self.get_order_for_customer(order_id, customer_user_id=customer_user_id)
        seller_order = await self._seller_orders.get_by_id(seller_order_id)
        if seller_order is None or seller_order.order_id != order.id:
            raise OrderError.for_code("SELLER_ORDER_NOT_FOUND")
        items = await self._order_items.list_for_seller_order(seller_order.id)
        return order, seller_order, items

    async def get_items_for_order(self, order_id: uuid.UUID) -> list[OrderItem]:
        return await self._order_items.list_for_order(order_id)

    async def search_seller_orders_for_seller(
        self, seller_id: uuid.UUID, *, commercial_status: str | None, page: int, size: int
    ) -> tuple[list[SellerOrder], int]:
        # Scoped to the caller's own pharmacy (`seller_id`), resolved the
        # same way Pharmacies' own self-service routes resolve it
        # (`require_pharmacy_staff`/`CurrentPharmacyId`) — covers every
        # branch of that pharmacy, matching spec 12.1's "seller endpoints"
        # framing rather than a single-branch scope.
        return await self._seller_orders.search(
            seller_id=seller_id, commercial_status=commercial_status, page=page, size=size
        )

    async def get_seller_order_for_seller(
        self, seller_order_id: uuid.UUID, *, seller_id: uuid.UUID
    ) -> tuple[SellerOrder, list[OrderItem]]:
        seller_order = await self._seller_orders.get_by_id(seller_order_id)
        if seller_order is None or seller_order.seller_id != seller_id:
            raise OrderError.for_code("SELLER_ORDER_SCOPE_DENIED")
        items = await self._order_items.list_for_seller_order(seller_order.id)
        return seller_order, items
