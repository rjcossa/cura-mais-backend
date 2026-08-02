"""Periodic processing (spec section 35) — one consolidated background
loop per tick, same idiom as every other module's `scheduled_tasks.py`,
but at a much shorter default interval (60s, not Onboarding/Providers'
hourly) since holds expire in minutes and check-in windows open in
minutes, not days.

"Past-appointment archival" (spec 35) is not implemented — the spec gives
no separate archive table/DDL anywhere to move data into (unlike, say,
`provider_status_history`, which has an explicit target), so there is
nothing here to build against; appointments simply age in place. Outbox
event *publishing* is `outbox_dispatcher.py`'s own polling loop, not part
of this one, matching every other module.
"""

from __future__ import annotations

import asyncio
import datetime
import logging

from sqlalchemy import select
from sqlalchemy.exc import DBAPIError

from app.core.config import get_settings
from app.core.database import get_session_factory
from app.modules.appointments.application.checkin_service import CheckInService
from app.modules.appointments.application.external_calendar_service import ExternalCalendarService
from app.modules.appointments.application.no_show_service import NoShowService
from app.modules.appointments.application.payment_event_service import PaymentEventService
from app.modules.appointments.application.reminder_service import ReminderService
from app.modules.appointments.application.slot_generation_service import SlotGenerationService
from app.modules.appointments.application.slot_hold_service import SlotHoldService
from app.modules.appointments.domain.enums import AvailabilityRuleStatus
from app.modules.appointments.domain.models import ProviderAvailabilityRule
from app.modules.appointments.infrastructure.calendar_adapter import get_calendar_adapter
from app.modules.appointments.infrastructure.repositories import (
    SqlAlchemyAppointmentRepository,
    SqlAlchemyAvailabilityExceptionRepository,
    SqlAlchemyAvailabilityRuleRepository,
    SqlAlchemyExternalCalendarRepository,
    SqlAlchemyHoldRepository,
    SqlAlchemyOutboxRepository,
    SqlAlchemyParticipantRepository,
    SqlAlchemyProcessedEventRepository,
    SqlAlchemyReminderRepository,
    SqlAlchemySlotRepository,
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

            rule_repo = SqlAlchemyAvailabilityRuleRepository(session)
            exception_repo = SqlAlchemyAvailabilityExceptionRepository(session)
            slot_repo = SqlAlchemySlotRepository(session)
            hold_repo = SqlAlchemyHoldRepository(session)
            appointment_repo = SqlAlchemyAppointmentRepository(session)
            participant_repo = SqlAlchemyParticipantRepository(session)
            status_history_repo = SqlAlchemyStatusHistoryRepository(session)
            reminder_repo = SqlAlchemyReminderRepository(session)
            outbox_repo = SqlAlchemyOutboxRepository(session)
            calendar_repo = SqlAlchemyExternalCalendarRepository(session)
            reminders = ReminderService(reminder_repo, outbox_repo)

            # 1. Rolling slot generation.
            generation = SlotGenerationService(slot_repo, rule_repo, exception_repo, appointment_repo, outbox_repo)
            await generation.run_rolling_generation(
                now=now, window_days=settings.appointment_slot_generation_window_days
            )

            # 2. Slot expiry.
            for slot in await slot_repo.list_expired_candidates(now=now):
                slot.status = "EXPIRED"

            # 3. Hold expiry.
            await SlotHoldService(hold_repo, slot_repo, outbox_repo, settings).process_expired_holds(now=now)

            # 4. Payment-deadline expiry.
            payment_events = PaymentEventService(
                appointment_repo,
                status_history_repo,
                slot_repo,
                SqlAlchemyProcessedEventRepository(session),
                reminders,
                outbox_repo,
            )
            await payment_events.handle_payment_expiry(now=now)

            # 5. Check-in opening.
            await CheckInService(
                appointment_repo, participant_repo, status_history_repo, outbox_repo
            ).open_due_check_ins(now=now)

            # 6. Reminder dispatch.
            await reminders.process_due_reminders(now=now)

            # 7. No-show evaluation.
            await NoShowService(
                appointment_repo, participant_repo, status_history_repo, reminders, outbox_repo, settings
            ).process_no_show_candidates(now=now)

            # 8. External-calendar synchronisation retries.
            await ExternalCalendarService(calendar_repo, appointment_repo, get_calendar_adapter()).retry_failed(now=now)

            # 9. Availability-rule expiry.
            expiring_stmt = select(ProviderAvailabilityRule).where(
                ProviderAvailabilityRule.status.in_(["ACTIVE", "INACTIVE"]),
                ProviderAvailabilityRule.effective_until.isnot(None),
                ProviderAvailabilityRule.effective_until < now.date(),
                ProviderAvailabilityRule.deleted_at.is_(None),
            )
            for rule in (await session.execute(expiring_stmt)).scalars().all():
                rule.status = AvailabilityRuleStatus.EXPIRED.value

            await session.commit()
        except DBAPIError as exc:
            if getattr(exc.orig, "sqlstate", None) == _UNDEFINED_TABLE_SQLSTATE:
                await session.rollback()
                return  # Schema not migrated yet — same tolerance as the outbox dispatcher.
            raise


async def run_polling_loop(interval_seconds: float | None = None, stop_event: asyncio.Event | None = None) -> None:
    interval = (
        interval_seconds if interval_seconds is not None else get_settings().appointment_scheduled_task_interval_seconds
    )
    logger.info("Appointments scheduled-task loop started (interval=%.0fs)", interval)
    while stop_event is None or not stop_event.is_set():
        try:
            await run_once()
        except Exception:  # noqa: BLE001 - never let the loop die
            logger.exception("Appointments scheduled task run failed")
        try:
            if stop_event is not None:
                await asyncio.wait_for(stop_event.wait(), timeout=interval)
            else:
                await asyncio.sleep(interval)
        except TimeoutError:
            pass
