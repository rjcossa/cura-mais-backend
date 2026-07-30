"""Business-number generation for checkouts, orders, and seller orders.

Uses dedicated PostgreSQL sequences (created in this module's Alembic
migration) rather than `SELECT COUNT(*) + 1`, which would race under
concurrent placement — `nextval()` is atomic and never blocks concurrent
callers. Numbers are not reset per calendar year (a global monotonic
counter formatted with the current year is simpler and avoids needing a
per-year sequence-reset job); the spec's `ORD-2026-000001` examples are
illustrative of the format, not a mandate to reset numbering at each
year boundary.
"""

from __future__ import annotations

import datetime

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


async def _next(session: AsyncSession, sequence_name: str) -> int:
    return (await session.execute(text(f"SELECT nextval('{sequence_name}')"))).scalar_one()


async def next_checkout_number(session: AsyncSession, *, now: datetime.datetime) -> str:
    seq = await _next(session, "order_checkout_number_seq")
    return f"CHK-{now.year}-{seq:06d}"


async def next_order_number(session: AsyncSession, *, now: datetime.datetime) -> str:
    seq = await _next(session, "order_number_seq")
    return f"ORD-{now.year}-{seq:06d}"


async def next_seller_order_number(session: AsyncSession, *, now: datetime.datetime) -> str:
    seq = await _next(session, "seller_order_number_seq")
    return f"SOR-{now.year}-{seq:06d}"
