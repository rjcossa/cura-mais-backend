"""SQLAlchemy implementations of the Orders module's repository protocols
(`app.modules.orders.domain.repositories`). Same conventions as every
other module: no `relationship()` graph, explicit `select()`, `flush()`
(never `commit()` — the request boundary in `app.core.database.get_db`
owns the single commit).
"""

from __future__ import annotations

import datetime
import uuid

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.orders.domain.enums import UNRESOLVED_REQUIRED_ACTION_STATUSES
from app.modules.orders.domain.models import (
    EventOutbox,
    Order,
    OrderCancellation,
    OrderCheckoutItem,
    OrderCheckoutSession,
    OrderExternalReference,
    OrderInventoryReservation,
    OrderItem,
    OrderItemHistory,
    OrderParty,
    OrderPaymentAllocation,
    OrderPrescriptionAllocation,
    OrderPricingComponent,
    OrderProcessedEvent,
    OrderRequiredAction,
    OrderStatusHistory,
    SellerOrder,
    SellerOrderStatusHistory,
)
from app.modules.orders.infrastructure import numbering


class SqlAlchemyOrderCheckoutSessionRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, checkout: OrderCheckoutSession) -> None:
        self._session.add(checkout)
        await self._session.flush()

    async def get_by_id(self, checkout_id: uuid.UUID) -> OrderCheckoutSession | None:
        stmt = select(OrderCheckoutSession).where(OrderCheckoutSession.id == checkout_id)
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_by_id_for_update(self, checkout_id: uuid.UUID) -> OrderCheckoutSession | None:
        stmt = select(OrderCheckoutSession).where(OrderCheckoutSession.id == checkout_id).with_for_update()
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def next_number(self, *, now: datetime.datetime) -> str:
        return await numbering.next_checkout_number(self._session, now=now)

    async def list_expired_candidates(self, *, now: datetime.datetime, limit: int) -> list[OrderCheckoutSession]:
        """Non-terminal checkouts past `expires_at`. `FOR UPDATE SKIP
        LOCKED` per spec 24.1 so concurrent workers don't collide.
        """
        stmt = (
            select(OrderCheckoutSession)
            .where(
                OrderCheckoutSession.status.in_(["CREATED", "VALIDATING", "ACTION_REQUIRED", "READY"]),
                OrderCheckoutSession.expires_at < now,
            )
            .order_by(OrderCheckoutSession.expires_at)
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
        return list((await self._session.execute(stmt)).scalars().all())


class SqlAlchemyOrderCheckoutItemRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add_many(self, items: list[OrderCheckoutItem]) -> None:
        self._session.add_all(items)
        await self._session.flush()

    async def list_for_checkout(self, checkout_id: uuid.UUID) -> list[OrderCheckoutItem]:
        stmt = (
            select(OrderCheckoutItem)
            .where(OrderCheckoutItem.checkout_id == checkout_id)
            .order_by(OrderCheckoutItem.created_at)
        )
        return list((await self._session.execute(stmt)).scalars().all())


class SqlAlchemyOrderRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, order: Order) -> None:
        self._session.add(order)
        await self._session.flush()

    async def get_by_id(self, order_id: uuid.UUID) -> Order | None:
        stmt = select(Order).where(Order.id == order_id)
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_by_id_for_update(self, order_id: uuid.UUID) -> Order | None:
        stmt = select(Order).where(Order.id == order_id).with_for_update()
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_by_checkout_id(self, checkout_id: uuid.UUID) -> Order | None:
        stmt = select(Order).where(Order.checkout_id == checkout_id)
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def next_number(self, *, now: datetime.datetime) -> str:
        return await numbering.next_order_number(self._session, now=now)

    async def search(
        self,
        *,
        customer_user_id: uuid.UUID | None = None,
        status: str | None = None,
        order_number: str | None = None,
        page: int = 0,
        size: int = 20,
    ) -> tuple[list[Order], int]:
        conditions = []
        if customer_user_id is not None:
            conditions.append(Order.customer_user_id == customer_user_id)
        if status is not None:
            conditions.append(Order.status == status)
        if order_number is not None:
            conditions.append(Order.order_number == order_number)

        count_stmt = select(func.count()).select_from(Order)
        list_stmt = select(Order).order_by(Order.created_at.desc()).offset(page * size).limit(size)
        for cond in conditions:
            count_stmt = count_stmt.where(cond)
            list_stmt = list_stmt.where(cond)

        total = (await self._session.execute(count_stmt)).scalar_one()
        rows = list((await self._session.execute(list_stmt)).scalars().all())
        return rows, total


class SqlAlchemySellerOrderRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, seller_order: SellerOrder) -> None:
        self._session.add(seller_order)
        await self._session.flush()

    async def get_by_id(self, seller_order_id: uuid.UUID) -> SellerOrder | None:
        stmt = select(SellerOrder).where(SellerOrder.id == seller_order_id)
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_by_id_for_update(self, seller_order_id: uuid.UUID) -> SellerOrder | None:
        stmt = select(SellerOrder).where(SellerOrder.id == seller_order_id).with_for_update()
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def list_for_order(self, order_id: uuid.UUID) -> list[SellerOrder]:
        stmt = select(SellerOrder).where(SellerOrder.order_id == order_id).order_by(SellerOrder.created_at)
        return list((await self._session.execute(stmt)).scalars().all())

    async def next_number(self, *, now: datetime.datetime) -> str:
        return await numbering.next_seller_order_number(self._session, now=now)

    async def list_payment_expired_candidates(self, *, now: datetime.datetime, limit: int) -> list[SellerOrder]:
        """Seller orders still awaiting payment past their
        `payment_deadline`. These are the rows that hold reserved stock
        hostage indefinitely if nothing expires them — the leak spec 24.1's
        "expire unpaid seller orders" job exists to close.
        """
        stmt = (
            select(SellerOrder)
            .where(
                SellerOrder.commercial_status == "AWAITING_PAYMENT",
                SellerOrder.payment_deadline.isnot(None),
                SellerOrder.payment_deadline < now,
            )
            .order_by(SellerOrder.payment_deadline)
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
        return list((await self._session.execute(stmt)).scalars().all())

    async def list_seller_response_expired_candidates(self, *, now: datetime.datetime, limit: int) -> list[SellerOrder]:
        """Prescription orders nobody at the pharmacy ever answered, past
        their `action_deadline` (Iteration 4).

        The same leak `list_payment_expired_candidates` closes, one state
        earlier: an `AWAITING_SELLER` group has reserved stock too, and
        before this query nothing ever gave it back if the dispensary simply
        never looked at the order.
        """
        stmt = (
            select(SellerOrder)
            .where(
                SellerOrder.commercial_status == "AWAITING_SELLER",
                SellerOrder.action_deadline.isnot(None),
                SellerOrder.action_deadline < now,
            )
            .order_by(SellerOrder.action_deadline)
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
        return list((await self._session.execute(stmt)).scalars().all())

    async def search(
        self,
        *,
        branch_id: uuid.UUID | None = None,
        seller_id: uuid.UUID | None = None,
        commercial_status: str | None = None,
        page: int = 0,
        size: int = 50,
    ) -> tuple[list[SellerOrder], int]:
        conditions = []
        if branch_id is not None:
            conditions.append(SellerOrder.branch_id == branch_id)
        if seller_id is not None:
            conditions.append(SellerOrder.seller_id == seller_id)
        if commercial_status is not None:
            conditions.append(SellerOrder.commercial_status == commercial_status)

        count_stmt = select(func.count()).select_from(SellerOrder)
        list_stmt = select(SellerOrder).order_by(SellerOrder.created_at.desc()).offset(page * size).limit(size)
        for cond in conditions:
            count_stmt = count_stmt.where(cond)
            list_stmt = list_stmt.where(cond)

        total = (await self._session.execute(count_stmt)).scalar_one()
        rows = list((await self._session.execute(list_stmt)).scalars().all())
        return rows, total


class SqlAlchemyOrderItemRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add_many(self, items: list[OrderItem]) -> None:
        self._session.add_all(items)
        await self._session.flush()

    async def list_for_order(self, order_id: uuid.UUID) -> list[OrderItem]:
        stmt = select(OrderItem).where(OrderItem.order_id == order_id).order_by(OrderItem.created_at)
        return list((await self._session.execute(stmt)).scalars().all())

    async def list_for_seller_order(self, seller_order_id: uuid.UUID) -> list[OrderItem]:
        stmt = select(OrderItem).where(OrderItem.seller_order_id == seller_order_id).order_by(OrderItem.created_at)
        return list((await self._session.execute(stmt)).scalars().all())


class SqlAlchemyOrderPartyRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add_many(self, parties: list[OrderParty]) -> None:
        self._session.add_all(parties)
        await self._session.flush()

    async def list_for_order(self, order_id: uuid.UUID) -> list[OrderParty]:
        stmt = select(OrderParty).where(OrderParty.order_id == order_id)
        return list((await self._session.execute(stmt)).scalars().all())


class SqlAlchemyOrderPricingComponentRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add_many(self, components: list[OrderPricingComponent]) -> None:
        self._session.add_all(components)
        await self._session.flush()

    async def list_for_order(self, order_id: uuid.UUID) -> list[OrderPricingComponent]:
        stmt = select(OrderPricingComponent).where(OrderPricingComponent.order_id == order_id)
        return list((await self._session.execute(stmt)).scalars().all())


class SqlAlchemyOrderHistoryRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add_order_status(self, entry: OrderStatusHistory) -> None:
        self._session.add(entry)
        await self._session.flush()

    async def add_seller_order_status(self, entry: SellerOrderStatusHistory) -> None:
        self._session.add(entry)
        await self._session.flush()

    async def add_item_history(self, entry: OrderItemHistory) -> None:
        self._session.add(entry)
        await self._session.flush()


class SqlAlchemyOrderInventoryReservationRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, reservation: OrderInventoryReservation) -> None:
        self._session.add(reservation)
        await self._session.flush()

    async def get_by_seller_order(self, seller_order_id: uuid.UUID) -> OrderInventoryReservation | None:
        stmt = select(OrderInventoryReservation).where(OrderInventoryReservation.seller_order_id == seller_order_id)
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_by_seller_order_for_update(self, seller_order_id: uuid.UUID) -> OrderInventoryReservation | None:
        stmt = (
            select(OrderInventoryReservation)
            .where(OrderInventoryReservation.seller_order_id == seller_order_id)
            .with_for_update()
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()


class SqlAlchemyOrderPrescriptionAllocationRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add_many(self, allocations: list[OrderPrescriptionAllocation]) -> None:
        self._session.add_all(allocations)
        await self._session.flush()

    async def list_for_seller_order(self, seller_order_id: uuid.UUID) -> list[OrderPrescriptionAllocation]:
        stmt = (
            select(OrderPrescriptionAllocation)
            .where(OrderPrescriptionAllocation.seller_order_id == seller_order_id)
            .order_by(OrderPrescriptionAllocation.created_at)
        )
        return list((await self._session.execute(stmt)).scalars().all())

    async def list_for_seller_order_for_update(self, seller_order_id: uuid.UUID) -> list[OrderPrescriptionAllocation]:
        """Locked variant for the transition paths (accept/claim/dispense/
        release). The seller order itself is already locked by the time
        these run, so this is belt-and-braces against a second writer
        reaching an allocation by another route — but it costs one row lock
        and removes the need to reason about whether such a route exists.
        """
        stmt = (
            select(OrderPrescriptionAllocation)
            .where(OrderPrescriptionAllocation.seller_order_id == seller_order_id)
            .order_by(OrderPrescriptionAllocation.created_at)
            .with_for_update()
        )
        return list((await self._session.execute(stmt)).scalars().all())

    async def list_for_order(self, order_id: uuid.UUID) -> list[OrderPrescriptionAllocation]:
        stmt = (
            select(OrderPrescriptionAllocation)
            .where(OrderPrescriptionAllocation.order_id == order_id)
            .order_by(OrderPrescriptionAllocation.created_at)
        )
        return list((await self._session.execute(stmt)).scalars().all())


class SqlAlchemyOrderPaymentAllocationRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, allocation: OrderPaymentAllocation) -> None:
        self._session.add(allocation)
        await self._session.flush()

    async def get_by_seller_order(self, seller_order_id: uuid.UUID) -> OrderPaymentAllocation | None:
        stmt = (
            select(OrderPaymentAllocation)
            .where(OrderPaymentAllocation.seller_order_id == seller_order_id)
            .order_by(OrderPaymentAllocation.created_at.desc())
        )
        return (await self._session.execute(stmt)).scalars().first()

    async def list_for_order(self, order_id: uuid.UUID) -> list[OrderPaymentAllocation]:
        stmt = select(OrderPaymentAllocation).where(OrderPaymentAllocation.order_id == order_id)
        return list((await self._session.execute(stmt)).scalars().all())


class SqlAlchemyOrderRequiredActionRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, action: OrderRequiredAction) -> None:
        self._session.add(action)
        await self._session.flush()

    async def get_by_id(self, action_id: uuid.UUID) -> OrderRequiredAction | None:
        stmt = select(OrderRequiredAction).where(OrderRequiredAction.id == action_id)
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_by_id_for_update(self, action_id: uuid.UUID) -> OrderRequiredAction | None:
        stmt = select(OrderRequiredAction).where(OrderRequiredAction.id == action_id).with_for_update()
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def list_for_order(self, order_id: uuid.UUID, *, unresolved_only: bool = False) -> list[OrderRequiredAction]:
        stmt = select(OrderRequiredAction).where(OrderRequiredAction.order_id == order_id)
        if unresolved_only:
            stmt = stmt.where(OrderRequiredAction.status.in_(UNRESOLVED_REQUIRED_ACTION_STATUSES))
        return list((await self._session.execute(stmt.order_by(OrderRequiredAction.created_at))).scalars().all())

    async def list_unresolved_for_seller_order(
        self, seller_order_id: uuid.UUID, *, action_type: str | None = None
    ) -> list[OrderRequiredAction]:
        stmt = select(OrderRequiredAction).where(
            OrderRequiredAction.seller_order_id == seller_order_id,
            OrderRequiredAction.status.in_(UNRESOLVED_REQUIRED_ACTION_STATUSES),
        )
        if action_type is not None:
            stmt = stmt.where(OrderRequiredAction.action_type == action_type)
        return list((await self._session.execute(stmt)).scalars().all())

    async def list_overdue(self, *, now: datetime.datetime, limit: int) -> list[OrderRequiredAction]:
        """Claimed with `FOR UPDATE SKIP LOCKED` per spec 24.1's
        multiple-worker safety requirement, so two scheduled-task workers
        never expire the same action twice.
        """
        stmt = (
            select(OrderRequiredAction)
            .where(
                OrderRequiredAction.status.in_(UNRESOLVED_REQUIRED_ACTION_STATUSES),
                OrderRequiredAction.required_by.isnot(None),
                OrderRequiredAction.required_by < now,
            )
            .order_by(OrderRequiredAction.required_by)
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
        return list((await self._session.execute(stmt)).scalars().all())


class SqlAlchemyOrderExternalReferenceRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, reference: OrderExternalReference) -> None:
        self._session.add(reference)
        await self._session.flush()

    async def list_for_order(self, order_id: uuid.UUID) -> list[OrderExternalReference]:
        stmt = (
            select(OrderExternalReference)
            .where(OrderExternalReference.order_id == order_id)
            .order_by(OrderExternalReference.created_at)
        )
        return list((await self._session.execute(stmt)).scalars().all())

    async def get(
        self, *, external_system: str, reference_type: str, external_reference: str
    ) -> OrderExternalReference | None:
        stmt = select(OrderExternalReference).where(
            OrderExternalReference.external_system == external_system,
            OrderExternalReference.reference_type == reference_type,
            OrderExternalReference.external_reference == external_reference,
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def register(
        self,
        *,
        order_id: uuid.UUID,
        reference_type: str,
        external_system: str,
        external_reference: str,
        seller_order_id: uuid.UUID | None = None,
        order_item_id: uuid.UUID | None = None,
        status: str | None = None,
        metadata: dict | None = None,
    ) -> OrderExternalReference:
        """Upsert on the natural key `ux_order_external_reference`
        (`external_system`, `reference_type`, `external_reference`).

        Registration happens on paths that can legitimately be retried (a
        replayed payment event, a re-attempted cancellation), and the
        unique constraint would turn the second attempt into an
        `IntegrityError` that aborts the whole request transaction. Written
        as a read-then-write rather than `ON CONFLICT DO UPDATE` because the
        caller wants the row object back to keep mutating (`status`), and a
        concurrent duplicate insert on this key means two workers are
        processing the same external event — which the callers' own
        `FOR UPDATE` locking already serialises.
        """
        existing = await self.get(
            external_system=external_system, reference_type=reference_type, external_reference=external_reference
        )
        if existing is not None:
            if status is not None:
                existing.status = status
            if metadata:
                existing.reference_metadata = {**existing.reference_metadata, **metadata}
            await self._session.flush()
            return existing

        reference = OrderExternalReference(
            order_id=order_id,
            seller_order_id=seller_order_id,
            order_item_id=order_item_id,
            reference_type=reference_type,
            external_system=external_system,
            external_reference=external_reference,
            status=status,
            reference_metadata=metadata or {},
        )
        await self.add(reference)
        return reference


class SqlAlchemyOrderCancellationRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, cancellation: OrderCancellation) -> None:
        self._session.add(cancellation)
        await self._session.flush()

    async def get_by_id(self, cancellation_id: uuid.UUID) -> OrderCancellation | None:
        stmt = select(OrderCancellation).where(OrderCancellation.id == cancellation_id)
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def list_for_order(self, order_id: uuid.UUID) -> list[OrderCancellation]:
        stmt = (
            select(OrderCancellation)
            .where(OrderCancellation.order_id == order_id)
            .order_by(OrderCancellation.created_at.desc())
        )
        return list((await self._session.execute(stmt)).scalars().all())


class SqlAlchemyOrderProcessedEventRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def has_processed(self, event_id: uuid.UUID) -> bool:
        stmt = select(OrderProcessedEvent.event_id).where(OrderProcessedEvent.event_id == event_id)
        return (await self._session.execute(stmt)).scalar_one_or_none() is not None

    async def mark_processed(self, event_id: uuid.UUID, event_type: str) -> None:
        self._session.add(OrderProcessedEvent(event_id=event_id, event_type=event_type))
        await self._session.flush()


class SqlAlchemyOutboxRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def enqueue(
        self, event_type: str, payload: dict, *, aggregate_id: uuid.UUID | None = None, aggregate_type: str = "Order"
    ) -> None:
        self._session.add(
            EventOutbox(
                event_type=event_type, aggregate_type=aggregate_type, aggregate_id=aggregate_id, payload=payload
            )
        )
        await self._session.flush()
