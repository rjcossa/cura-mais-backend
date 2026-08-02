"""Business-number generation for engagements and assessments.

Uses dedicated PostgreSQL sequences (created in this module's Alembic
migration) rather than `SELECT COUNT(*) + 1`, which would race under
concurrent creation — `nextval()` is atomic and never blocks concurrent
callers. Numbers are not reset per calendar year (a global monotonic
counter formatted with the current year is simpler and avoids needing a
per-year sequence-reset job); the spec's illustrative number formats are
illustrative of format, not a mandate to reset numbering at each year
boundary — same reasoning `app.modules.orders.infrastructure.numbering`
documents.
"""

from __future__ import annotations

import datetime

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


async def _next(session: AsyncSession, sequence_name: str) -> int:
    return (await session.execute(text(f"SELECT nextval('{sequence_name}')"))).scalar_one()


async def next_engagement_number(session: AsyncSession, *, now: datetime.datetime) -> str:
    seq = await _next(session, "nutrition_engagement_number_seq")
    return f"NUT-{now.year}-{seq:06d}"


async def next_assessment_number(session: AsyncSession, *, now: datetime.datetime) -> str:
    seq = await _next(session, "nutrition_assessment_number_seq")
    return f"NASM-{now.year}-{seq:06d}"


async def next_recipe_number(session: AsyncSession, *, now: datetime.datetime) -> str:
    seq = await _next(session, "nutrition_recipe_number_seq")
    return f"NRCP-{now.year}-{seq:06d}"


async def next_plan_number(session: AsyncSession, *, now: datetime.datetime) -> str:
    seq = await _next(session, "nutrition_plan_number_seq")
    return f"NPLN-{now.year}-{seq:06d}"
