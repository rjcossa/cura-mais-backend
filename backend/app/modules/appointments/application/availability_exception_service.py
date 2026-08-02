"""Provider availability-exception management (spec section 9)."""

from __future__ import annotations

import datetime
import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.appointments.domain.enums import (
    ACTIVE_APPOINTMENT_STATUSES,
    VIRTUAL_DELIVERY_MODES,
    AvailabilityExceptionType,
)
from app.modules.appointments.domain.events import AppointmentEvent
from app.modules.appointments.domain.exceptions import AppointmentError
from app.modules.appointments.domain.models import Appointment, ProviderAvailabilityException
from app.modules.appointments.domain.repositories import (
    AvailabilityExceptionRepository,
    OutboxRepository,
    SlotRepository,
)
from app.modules.appointments.infrastructure.providers_adapter import ProvidersAdapter
from app.modules.appointments.infrastructure.timezone_utils import resolve_timezone


class AvailabilityExceptionService:
    def __init__(
        self,
        exception_repo: AvailabilityExceptionRepository,
        slot_repo: SlotRepository,
        providers: ProvidersAdapter,
        outbox_repo: OutboxRepository,
        session: AsyncSession,
    ) -> None:
        self._exceptions = exception_repo
        self._slots = slot_repo
        self._providers = providers
        self._outbox = outbox_repo
        # Direct session access only for the read-only "affected
        # appointments" lookup (spec 9.4's own rule: "the API must return
        # the affected appointments" — a cross-cutting read that doesn't
        # belong to any single repository's narrow contract).
        self._session = session

    async def create_exception(
        self,
        *,
        provider_id: uuid.UUID,
        exception_type: str,
        start_at: datetime.datetime,
        end_at: datetime.datetime,
        timezone: str,
        service_id: uuid.UUID | None,
        location_id: uuid.UUID | None,
        delivery_mode: str | None,
        reason_code: str | None,
        reason: str | None,
        slot_duration_minutes: int | None,
        capacity: int | None,
        created_by: uuid.UUID,
    ) -> tuple[ProviderAvailabilityException, list[Appointment]]:
        resolve_timezone(timezone)
        if end_at <= start_at:
            raise AppointmentError.for_code("AVAILABILITY_RULE_INVALID", "The end time must be after the start time.")

        is_additive = exception_type == AvailabilityExceptionType.AVAILABLE_OVERRIDE.value
        if is_additive:
            if service_id is None or delivery_mode is None:
                raise AppointmentError.for_code(
                    "AVAILABILITY_RULE_INVALID", "serviceId and deliveryMode are required for additional availability."
                )
            service = await self._providers.get_service(service_id)
            if service is None or service.provider_id != provider_id:
                raise AppointmentError.for_code("APPOINTMENT_SERVICE_NOT_ACTIVE")
            if delivery_mode not in service.delivery_modes:
                raise AppointmentError.for_code("APPOINTMENT_DELIVERY_MODE_INVALID")
            if delivery_mode not in VIRTUAL_DELIVERY_MODES:
                if location_id is None:
                    raise AppointmentError.for_code(
                        "APPOINTMENT_LOCATION_INVALID", "A location is required for this delivery mode."
                    )
                locations = await self._providers.get_provider_locations(provider_id)
                if not any(loc.id == location_id for loc in locations):
                    raise AppointmentError.for_code("APPOINTMENT_LOCATION_INVALID")

        exception = ProviderAvailabilityException(
            provider_id=provider_id,
            service_id=service_id,
            location_id=location_id,
            delivery_mode=delivery_mode,
            exception_type=exception_type,
            reason_code=reason_code,
            reason=reason,
            start_at=start_at,
            end_at=end_at,
            timezone=timezone,
            slot_duration_minutes=slot_duration_minutes,
            capacity=capacity,
            source_type="PROVIDER",
            created_by=created_by,
        )
        await self._exceptions.add(exception)

        affected: list[Appointment] = []
        if not is_additive:
            affected = await self._find_affected_appointments(provider_id, start_at, end_at)
            # Spec 9.4: "must not silently cancel booked appointments" / "the
            # provider must explicitly reschedule or cancel affected
            # bookings" — this call only ever blocks *unbooked* slots
            # (`slot_generation_service` regenerates around the exception);
            # existing appointments are left untouched and simply reported.

        await self._outbox.enqueue(
            AppointmentEvent.EXCEPTION_CREATED,
            {
                "exceptionId": str(exception.id),
                "providerId": str(provider_id),
                "exceptionType": exception_type,
                "affectedAppointmentIds": [str(a.id) for a in affected],
            },
            aggregate_id=exception.id,
        )
        await self._outbox.enqueue(
            AppointmentEvent.AVAILABILITY_CHANGED,
            {"providerId": str(provider_id), "exceptionId": str(exception.id)},
            aggregate_id=exception.id,
        )
        return exception, affected

    async def _find_affected_appointments(
        self, provider_id: uuid.UUID, start_at: datetime.datetime, end_at: datetime.datetime
    ) -> list[Appointment]:
        stmt = select(Appointment).where(
            Appointment.provider_id == provider_id,
            Appointment.status.in_(list(ACTIVE_APPOINTMENT_STATUSES)),
            Appointment.start_at < end_at,
            Appointment.end_at > start_at,
        )
        return list((await self._session.execute(stmt)).scalars().all())

    async def list_exceptions(
        self, provider_id: uuid.UUID, *, active_only: bool = True
    ) -> list[ProviderAvailabilityException]:
        return await self._exceptions.list_for_provider(provider_id, active_only=active_only)

    async def get_exception(self, exception_id: uuid.UUID, provider_id: uuid.UUID) -> ProviderAvailabilityException:
        exception = await self._exceptions.get_by_id(exception_id)
        if exception is None or exception.provider_id != provider_id:
            raise AppointmentError.for_code("AVAILABILITY_EXCEPTION_NOT_FOUND")
        return exception

    async def cancel_exception(
        self, exception: ProviderAvailabilityException, *, now: datetime.datetime
    ) -> ProviderAvailabilityException:
        exception.active = False
        exception.cancelled_at = now

        future_slots = await self._slots.list_unbooked_future_for_exception(exception.id, after=now)
        for slot in future_slots:
            if slot.availability_exception_id == exception.id:
                slot.status = "CANCELLED"
        await self._slots.flush()

        await self._outbox.enqueue(
            AppointmentEvent.AVAILABILITY_CHANGED,
            {"providerId": str(exception.provider_id), "exceptionId": str(exception.id), "cancelled": True},
            aggregate_id=exception.id,
        )
        return exception
