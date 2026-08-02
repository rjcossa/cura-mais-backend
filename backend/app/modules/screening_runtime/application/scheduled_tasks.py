"""Periodic processing (spec sections 17, 25.9) — one consolidated
background loop per tick, same idiom as every other module's
`scheduled_tasks.py`. Runs at the platform's default interval (60s),
matching Appointments' cadence rather than Onboarding/Providers' hourly
one — screening assignments can carry appointment-driven due dates as
tight as this session's own scheduling granularity.
"""

from __future__ import annotations

import asyncio
import datetime
import logging

from sqlalchemy.exc import DBAPIError

from app.core.config import get_settings
from app.core.database import get_session_factory
from app.modules.identity.application.identity_ports import IdentityQueryService
from app.modules.identity.infrastructure.repositories import (
    SqlAlchemyRoleRepository,
    SqlAlchemyUserRepository,
)
from app.modules.screening_runtime.application.assignment_service import AssignmentService
from app.modules.screening_runtime.application.session_service import SessionService
from app.modules.screening_runtime.infrastructure.definition_adapter import DefinitionAdapter
from app.modules.screening_runtime.infrastructure.patients_adapter import PatientsAdapter
from app.modules.screening_runtime.infrastructure.providers_adapter import ProvidersAdapter
from app.modules.screening_runtime.infrastructure.repositories import (
    SqlAlchemyAnswerRepository,
    SqlAlchemyAssignmentRepository,
    SqlAlchemyOutboxRepository,
    SqlAlchemySessionRepository,
    SqlAlchemySessionSectionRepository,
    SqlAlchemyStatusHistoryRepository,
)

logger = logging.getLogger(__name__)

_UNDEFINED_TABLE_SQLSTATE = "42P01"
_DUE_SOON_WINDOW = datetime.timedelta(hours=24)


async def run_once() -> None:
    session_factory = get_session_factory()
    async with session_factory() as session:
        try:
            now = datetime.datetime.now(datetime.UTC)

            assignment_repo = SqlAlchemyAssignmentRepository(session)
            status_history_repo = SqlAlchemyStatusHistoryRepository(session)
            outbox_repo = SqlAlchemyOutboxRepository(session)
            identity_query = IdentityQueryService(SqlAlchemyUserRepository(session), SqlAlchemyRoleRepository(session))

            assignments = AssignmentService(
                assignment_repo,
                status_history_repo,
                outbox_repo,
                DefinitionAdapter(),
                PatientsAdapter(identity_query),
                ProvidersAdapter(session),
            )
            sessions = SessionService(
                SqlAlchemySessionRepository(session),
                assignment_repo,
                SqlAlchemySessionSectionRepository(session),
                SqlAlchemyAnswerRepository(session),
                status_history_repo,
                outbox_repo,
                DefinitionAdapter(),
                PatientsAdapter(identity_query),
                get_settings(),
            )

            await assignments.expire_due_assignments(now=now)
            await assignments.notify_due_soon(now=now, window=_DUE_SOON_WINDOW)
            await assignments.notify_overdue(now=now)
            await sessions.expire_sessions(now=now)

            await session.commit()
        except DBAPIError as exc:
            if getattr(exc.orig, "sqlstate", None) == _UNDEFINED_TABLE_SQLSTATE:
                await session.rollback()
                return  # Schema not migrated yet — same tolerance as the outbox dispatcher.
            raise


async def run_polling_loop(interval_seconds: float | None = None, stop_event: asyncio.Event | None = None) -> None:
    interval = (
        interval_seconds if interval_seconds is not None else get_settings().screening_scheduled_task_interval_seconds
    )
    logger.info("Screening runtime scheduled-task loop started (interval=%.0fs)", interval)
    while stop_event is None or not stop_event.is_set():
        try:
            await run_once()
        except Exception:  # noqa: BLE001 - never let the loop die
            logger.exception("Screening runtime scheduled task run failed")
        try:
            if stop_event is not None:
                await asyncio.wait_for(stop_event.wait(), timeout=interval)
            else:
                await asyncio.sleep(interval)
        except TimeoutError:
            pass
