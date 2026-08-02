"""Periodic processing (spec section 31) — one consolidated background
loop per tick, same idiom as every other module's `scheduled_tasks.py`.

Three jobs per tick:

1. Provisioning scan+retry (`ProvisioningService.scan_and_provision`).
2. Access-grant expiry — rows from `list_expired_unrevoked` get
   `revoked_at`/`revoke_reason` set directly (no notification: expiry is
   routine, not a security event worth alerting on).
3. Overdue-documentation scan — rows from
   `list_documentation_overdue_candidates` move to
   `documentation_status = OVERDUE` (spec 5.4).

Lower-priority spec 31.1 jobs (recording-retention sweep, idempotency-
record cleanup) are not implemented — already listed as a known deferral
in the module handoff.
"""

from __future__ import annotations

import asyncio
import datetime
import logging

from sqlalchemy.exc import DBAPIError

from app.core.config import get_settings
from app.core.database import get_session_factory
from app.modules.consultations.application.provisioning_service import ProvisioningService
from app.modules.consultations.domain.enums import DocumentationStatus
from app.modules.consultations.infrastructure.realtime_adapter import get_realtime_adapter
from app.modules.consultations.infrastructure.repositories import (
    SqlAlchemyAccessGrantRepository,
    SqlAlchemyCommunicationSessionRepository,
    SqlAlchemyConsultationRepository,
    SqlAlchemyOutboxRepository,
    SqlAlchemyStatusHistoryRepository,
)

logger = logging.getLogger(__name__)

_UNDEFINED_TABLE_SQLSTATE = "42P01"


async def run_once() -> None:
    settings = get_settings()
    session_factory = get_session_factory()
    async with session_factory() as session:
        try:
            now = datetime.datetime.now(datetime.UTC)

            consultation_repo = SqlAlchemyConsultationRepository(session)
            communication_session_repo = SqlAlchemyCommunicationSessionRepository(session)
            status_history_repo = SqlAlchemyStatusHistoryRepository(session)
            outbox_repo = SqlAlchemyOutboxRepository(session)
            access_grant_repo = SqlAlchemyAccessGrantRepository(session)

            # 1. Provisioning scan+retry.
            provisioning = ProvisioningService(
                consultation_repo,
                communication_session_repo,
                status_history_repo,
                outbox_repo,
                get_realtime_adapter(),
                settings,
            )
            await provisioning.scan_and_provision(now=now)

            # 2. Access-grant expiry.
            for grant in await access_grant_repo.list_expired_unrevoked(now=now):
                grant.revoked_at = now
                grant.revoke_reason = "EXPIRED"

            # 3. Overdue-documentation scan.
            for consultation in await consultation_repo.list_documentation_overdue_candidates(now=now):
                consultation.documentation_status = DocumentationStatus.OVERDUE.value

            await session.commit()
        except DBAPIError as exc:
            if getattr(exc.orig, "sqlstate", None) == _UNDEFINED_TABLE_SQLSTATE:
                await session.rollback()
                return  # Schema not migrated yet — same tolerance as the outbox dispatcher.
            raise


async def run_polling_loop(interval_seconds: float | None = None, stop_event: asyncio.Event | None = None) -> None:
    interval = (
        interval_seconds
        if interval_seconds is not None
        else get_settings().consultation_scheduled_task_interval_seconds
    )
    logger.info("Consultations scheduled-task loop started (interval=%.0fs)", interval)
    while stop_event is None or not stop_event.is_set():
        try:
            await run_once()
        except Exception:  # noqa: BLE001 - never let the loop die
            logger.exception("Consultations scheduled task run failed")
        try:
            if stop_event is not None:
                await asyncio.wait_for(stop_event.wait(), timeout=interval)
            else:
                await asyncio.sleep(interval)
        except TimeoutError:
            pass
