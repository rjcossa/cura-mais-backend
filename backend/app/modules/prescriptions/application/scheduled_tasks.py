"""Periodic processing (spec section 23) — one consolidated background
loop per tick, same idiom as every other module's `scheduled_tasks.py`.

Four jobs per tick:

1. Prescription expiry (`LifecycleService.expire_one`).
2. Dispense-claim expiry (`DispensingService.expire_claim`) — releases
   reserved quantity/fills back to the item balance.
3. Access-grant expiry — rows from `list_expired_active` get `status =
   EXPIRED` directly (no notification: routine expiry, not a security
   event).
4. Pharmacy-review/substitution-request expiry are not implemented —
   documented as a deferred lower-priority job in the module handoff
   (spec 23's own list has thirteen jobs; this module implements the
   three whose absence would leave real state stuck, matching
   Consultations' own "implement the highest-priority subset" precedent).
"""

from __future__ import annotations

import asyncio
import datetime
import logging

from sqlalchemy.exc import DBAPIError

from app.core.config import get_settings
from app.core.database import get_session_factory
from app.modules.prescriptions.application.dispensing_service import DispensingService
from app.modules.prescriptions.application.lifecycle_service import LifecycleService
from app.modules.prescriptions.infrastructure.consultations_adapter import ConsultationsAdapter
from app.modules.prescriptions.infrastructure.pharmacies_adapter import PharmaciesAdapter
from app.modules.prescriptions.infrastructure.providers_adapter import ProvidersAdapter
from app.modules.prescriptions.infrastructure.repositories import (
    SqlAlchemyAccessGrantRepository,
    SqlAlchemyDispensationItemRepository,
    SqlAlchemyDispensationRepository,
    SqlAlchemyDispensationReversalRepository,
    SqlAlchemyDispenseClaimItemRepository,
    SqlAlchemyDispenseClaimRepository,
    SqlAlchemyItemBalanceRepository,
    SqlAlchemyOutboxRepository,
    SqlAlchemyPharmacyReviewRepository,
    SqlAlchemyPrescriptionItemRepository,
    SqlAlchemyPrescriptionRepository,
    SqlAlchemyStatusHistoryRepository,
    SqlAlchemySubstitutionRepository,
)
from app.modules.providers.application.provider_ports import ProviderQueryService
from app.modules.providers.infrastructure.repositories import (
    SqlAlchemyLocationRepository,
    SqlAlchemyProviderRepository,
    SqlAlchemyServiceRepository,
)

logger = logging.getLogger(__name__)

_UNDEFINED_TABLE_SQLSTATE = "42P01"


async def run_once() -> None:
    settings = get_settings()
    session_factory = get_session_factory()
    async with session_factory() as session:
        try:
            now = datetime.datetime.now(datetime.UTC)

            prescription_repo = SqlAlchemyPrescriptionRepository(session)
            item_repo = SqlAlchemyPrescriptionItemRepository(session)
            balance_repo = SqlAlchemyItemBalanceRepository(session)
            claim_repo = SqlAlchemyDispenseClaimRepository(session)
            claim_item_repo = SqlAlchemyDispenseClaimItemRepository(session)
            access_grant_repo = SqlAlchemyAccessGrantRepository(session)
            status_history_repo = SqlAlchemyStatusHistoryRepository(session)
            outbox_repo = SqlAlchemyOutboxRepository(session)

            providers = ProvidersAdapter(
                ProviderQueryService(
                    SqlAlchemyProviderRepository(session),
                    SqlAlchemyServiceRepository(session),
                    SqlAlchemyLocationRepository(session),
                )
            )
            consultations = ConsultationsAdapter(session)

            # 1. Prescription expiry.
            lifecycle = LifecycleService(
                prescription_repo,
                item_repo,
                balance_repo,
                claim_repo,
                claim_item_repo,
                access_grant_repo,
                status_history_repo,
                outbox_repo,
                providers,
                consultations,
                settings,
            )
            for prescription in await prescription_repo.list_expiry_candidates(now=now):
                await lifecycle.expire_one(prescription, now=now)

            # 2. Dispense-claim expiry.
            dispensing = DispensingService(
                prescription_repo,
                item_repo,
                balance_repo,
                SqlAlchemyPharmacyReviewRepository(session),
                access_grant_repo,
                SqlAlchemySubstitutionRepository(session),
                claim_repo,
                claim_item_repo,
                SqlAlchemyDispensationRepository(session),
                SqlAlchemyDispensationItemRepository(session),
                SqlAlchemyDispensationReversalRepository(session),
                status_history_repo,
                outbox_repo,
                PharmaciesAdapter(session),
                settings,
            )
            for claim in await claim_repo.list_expired_active(now=now):
                await dispensing.expire_claim(claim, now=now)

            # 3. Access-grant expiry.
            for grant in await access_grant_repo.list_expired_active(now=now):
                grant.status = "EXPIRED"

            await session.commit()
        except DBAPIError as exc:
            if getattr(exc.orig, "sqlstate", None) == _UNDEFINED_TABLE_SQLSTATE:
                await session.rollback()
                return
            raise


async def run_polling_loop(interval_seconds: float | None = None, stop_event: asyncio.Event | None = None) -> None:
    interval = (
        interval_seconds
        if interval_seconds is not None
        else get_settings().prescription_scheduled_task_interval_seconds
    )
    logger.info("Prescriptions scheduled-task loop started (interval=%.0fs)", interval)
    while stop_event is None or not stop_event.is_set():
        try:
            await run_once()
        except Exception:  # noqa: BLE001 - never let the loop die
            logger.exception("Prescriptions scheduled task run failed")
        try:
            if stop_event is not None:
                await asyncio.wait_for(stop_event.wait(), timeout=interval)
            else:
                await asyncio.sleep(interval)
        except TimeoutError:
            pass
