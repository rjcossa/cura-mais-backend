"""FastAPI dependency wiring for the Appointments module. Same rationale
as every other module's `api/deps.py`: each factory builds a fresh set of
repositories/adapters bound to the current request's `AsyncSession`.
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.database import get_db
from app.core.exceptions import PermissionDeniedError
from app.modules.appointments.application.appointment_query_service import AppointmentQueryService
from app.modules.appointments.application.availability_exception_service import AvailabilityExceptionService
from app.modules.appointments.application.availability_rule_service import AvailabilityRuleService
from app.modules.appointments.application.availability_search_service import AvailabilitySearchService
from app.modules.appointments.application.backoffice_service import BackOfficeService
from app.modules.appointments.application.booking_service import BookingService
from app.modules.appointments.application.cancellation_service import CancellationService
from app.modules.appointments.application.checkin_service import CheckInService
from app.modules.appointments.application.consultation_event_service import ConsultationEventService
from app.modules.appointments.application.external_calendar_service import ExternalCalendarService
from app.modules.appointments.application.no_show_service import NoShowService
from app.modules.appointments.application.payment_event_service import PaymentEventService
from app.modules.appointments.application.provider_decision_service import ProviderDecisionService
from app.modules.appointments.application.reminder_service import ReminderService
from app.modules.appointments.application.reschedule_service import RescheduleService
from app.modules.appointments.application.slot_generation_service import SlotGenerationService
from app.modules.appointments.application.slot_hold_service import SlotHoldService
from app.modules.appointments.application.waitlist_service import WaitlistService
from app.modules.appointments.infrastructure.calendar_adapter import get_calendar_adapter
from app.modules.appointments.infrastructure.identity_adapter import IdentityAdapter
from app.modules.appointments.infrastructure.providers_adapter import ProvidersAdapter
from app.modules.appointments.infrastructure.repositories import (
    SqlAlchemyAppointmentRepository,
    SqlAlchemyAvailabilityExceptionRepository,
    SqlAlchemyAvailabilityRuleRepository,
    SqlAlchemyCancellationRepository,
    SqlAlchemyExternalCalendarRepository,
    SqlAlchemyHoldRepository,
    SqlAlchemyOutboxRepository,
    SqlAlchemyParticipantRepository,
    SqlAlchemyProcessedEventRepository,
    SqlAlchemyReminderRepository,
    SqlAlchemyRescheduleHistoryRepository,
    SqlAlchemySlotRepository,
    SqlAlchemyStatusHistoryRepository,
    SqlAlchemyWaitlistRepository,
)
from app.modules.appointments.infrastructure.screening_adapter import AppointmentsScreeningAdapter
from app.modules.identity.api.deps import CurrentAuth
from app.modules.identity.application.identity_ports import IdentityQueryService
from app.modules.identity.infrastructure.repositories import (
    SqlAlchemyRoleRepository,
    SqlAlchemyUserRepository,
)

DbSession = Annotated[AsyncSession, Depends(get_db)]
SettingsDep = Annotated[Settings, Depends(get_settings)]


async def flush_and_refresh(db: AsyncSession, *objects) -> None:
    """Call after a route mutates an already-persistent entity (not a
    fresh `add()`) and is about to serialize it in the response. See
    `app.modules.providers.api.deps.flush_and_refresh`'s docstring for why
    this is a hard requirement, not a nice-to-have, under async SQLAlchemy.
    """
    await db.flush()
    for obj in objects:
        await db.refresh(obj)


def _repos(db: AsyncSession) -> dict:
    return {
        "rule": SqlAlchemyAvailabilityRuleRepository(db),
        "exception": SqlAlchemyAvailabilityExceptionRepository(db),
        "slot": SqlAlchemySlotRepository(db),
        "hold": SqlAlchemyHoldRepository(db),
        "appointment": SqlAlchemyAppointmentRepository(db),
        "participant": SqlAlchemyParticipantRepository(db),
        "status_history": SqlAlchemyStatusHistoryRepository(db),
        "reschedule_history": SqlAlchemyRescheduleHistoryRepository(db),
        "cancellation": SqlAlchemyCancellationRepository(db),
        "reminder": SqlAlchemyReminderRepository(db),
        "waitlist": SqlAlchemyWaitlistRepository(db),
        "calendar": SqlAlchemyExternalCalendarRepository(db),
        "processed_event": SqlAlchemyProcessedEventRepository(db),
        "outbox": SqlAlchemyOutboxRepository(db),
    }


def _providers_adapter(db: AsyncSession) -> ProvidersAdapter:
    return ProvidersAdapter(db)


def _identity_adapter(db: AsyncSession) -> IdentityAdapter:
    return IdentityAdapter(IdentityQueryService(SqlAlchemyUserRepository(db), SqlAlchemyRoleRepository(db)))


def _screening_adapter(db: AsyncSession) -> AppointmentsScreeningAdapter:
    return AppointmentsScreeningAdapter(db)


def get_reminder_service(db: DbSession) -> ReminderService:
    r = _repos(db)
    return ReminderService(r["reminder"], r["outbox"])


def get_availability_rule_service(db: DbSession) -> AvailabilityRuleService:
    r = _repos(db)
    return AvailabilityRuleService(r["rule"], r["slot"], _providers_adapter(db), r["outbox"])


def get_availability_exception_service(db: DbSession) -> AvailabilityExceptionService:
    r = _repos(db)
    return AvailabilityExceptionService(r["exception"], r["slot"], _providers_adapter(db), r["outbox"], db)


def get_slot_generation_service(db: DbSession) -> SlotGenerationService:
    r = _repos(db)
    return SlotGenerationService(r["slot"], r["rule"], r["exception"], r["appointment"], r["outbox"])


def get_availability_search_service(db: DbSession) -> AvailabilitySearchService:
    r = _repos(db)
    return AvailabilitySearchService(r["slot"], get_slot_generation_service(db), _providers_adapter(db))


def get_slot_hold_service(db: DbSession, settings: SettingsDep) -> SlotHoldService:
    r = _repos(db)
    return SlotHoldService(r["hold"], r["slot"], r["outbox"], settings)


def get_booking_service(db: DbSession, settings: SettingsDep) -> BookingService:
    r = _repos(db)
    return BookingService(
        r["appointment"],
        r["participant"],
        r["status_history"],
        r["hold"],
        r["slot"],
        r["outbox"],
        get_reminder_service(db),
        _providers_adapter(db),
        _identity_adapter(db),
        _screening_adapter(db),
        settings,
    )


def get_appointment_query_service(db: DbSession) -> AppointmentQueryService:
    r = _repos(db)
    return AppointmentQueryService(r["appointment"], r["participant"])


def get_payment_event_service(db: DbSession) -> PaymentEventService:
    r = _repos(db)
    return PaymentEventService(
        r["appointment"], r["status_history"], r["slot"], r["processed_event"], get_reminder_service(db), r["outbox"]
    )


def get_provider_decision_service(db: DbSession) -> ProviderDecisionService:
    r = _repos(db)
    return ProviderDecisionService(
        r["appointment"], r["status_history"], r["slot"], get_reminder_service(db), r["outbox"]
    )


def get_reschedule_service(db: DbSession, settings: SettingsDep) -> RescheduleService:
    r = _repos(db)
    return RescheduleService(
        r["appointment"],
        r["reschedule_history"],
        r["status_history"],
        r["hold"],
        r["slot"],
        get_reminder_service(db),
        r["outbox"],
        settings,
    )


def get_cancellation_service(db: DbSession) -> CancellationService:
    r = _repos(db)
    return CancellationService(
        r["appointment"], r["cancellation"], r["status_history"], r["slot"], get_reminder_service(db), r["outbox"]
    )


def get_checkin_service(db: DbSession) -> CheckInService:
    r = _repos(db)
    return CheckInService(r["appointment"], r["participant"], r["status_history"], r["outbox"])


def get_consultation_event_service(db: DbSession) -> ConsultationEventService:
    r = _repos(db)
    return ConsultationEventService(
        r["appointment"], r["status_history"], r["processed_event"], get_reminder_service(db), r["outbox"]
    )


def get_no_show_service(db: DbSession, settings: SettingsDep) -> NoShowService:
    r = _repos(db)
    return NoShowService(
        r["appointment"], r["participant"], r["status_history"], get_reminder_service(db), r["outbox"], settings
    )


def get_waitlist_service(db: DbSession) -> WaitlistService:
    r = _repos(db)
    return WaitlistService(r["waitlist"], r["outbox"])


def get_external_calendar_service(db: DbSession) -> ExternalCalendarService:
    r = _repos(db)
    return ExternalCalendarService(r["calendar"], r["appointment"], get_calendar_adapter())


def get_backoffice_service(db: DbSession, settings: SettingsDep) -> BackOfficeService:
    r = _repos(db)
    return BackOfficeService(
        r["appointment"],
        r["status_history"],
        r["exception"],
        r["outbox"],
        get_slot_hold_service(db, settings),
        get_booking_service(db, settings),
    )


async def require_provider_id(auth: CurrentAuth, db: DbSession) -> uuid.UUID:
    provider = await _providers_adapter(db).get_provider_by_user_id(auth.user.id)
    if provider is None:
        raise PermissionDeniedError("No provider profile exists for this account.")
    return provider.id


CurrentProviderId = Annotated[uuid.UUID, Depends(require_provider_id)]
