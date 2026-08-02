"""Public availability search (spec section 11)."""

from __future__ import annotations

import dataclasses
import datetime
import uuid

from app.modules.appointments.application.slot_generation_service import SlotGenerationService
from app.modules.appointments.domain.exceptions import AppointmentError
from app.modules.appointments.domain.models import AppointmentSlot
from app.modules.appointments.domain.repositories import SlotRepository
from app.modules.appointments.infrastructure.providers_adapter import ProvidersAdapter
from app.modules.appointments.infrastructure.timezone_utils import resolve_timezone, utc_to_local


@dataclasses.dataclass(slots=True)
class AvailableSlotView:
    slot: AppointmentSlot
    local_start_at: datetime.datetime
    local_end_at: datetime.datetime
    available_capacity: int
    price: float | None
    currency: str | None
    pro_bono: bool


class AvailabilitySearchService:
    def __init__(
        self, slot_repo: SlotRepository, generation: SlotGenerationService, providers: ProvidersAdapter
    ) -> None:
        self._slots = slot_repo
        self._generation = generation
        self._providers = providers

    async def search(
        self,
        *,
        provider_id: uuid.UUID,
        service_id: uuid.UUID,
        date_from: datetime.date,
        date_to: datetime.date,
        delivery_mode: str | None,
        location_id: uuid.UUID | None,
        display_timezone: str,
        now: datetime.datetime,
        page: int = 0,
        size: int = 100,
    ) -> list[AvailableSlotView]:
        resolve_timezone(display_timezone)

        if not await self._providers.is_provider_bookable(provider_id):
            raise AppointmentError.for_code("APPOINTMENT_PROVIDER_NOT_BOOKABLE")
        service = await self._providers.get_service(service_id)
        if service is None or service.provider_id != provider_id or service.status != "ACTIVE":
            raise AppointmentError.for_code("APPOINTMENT_SERVICE_NOT_ACTIVE")

        await self._generation.ensure_generated_for_provider(provider_id, through_date=date_to, now=now)

        range_start = datetime.datetime.combine(date_from, datetime.time.min, tzinfo=datetime.UTC)
        range_end = datetime.datetime.combine(
            date_to + datetime.timedelta(days=1), datetime.time.min, tzinfo=datetime.UTC
        )
        slots = await self._slots.search(
            provider_id=provider_id,
            service_id=service_id,
            date_from=range_start,
            date_to=range_end,
            delivery_mode=delivery_mode,
            location_id=location_id,
        )

        views: list[AvailableSlotView] = []
        for slot in slots:
            # Public rules (spec 11.2): only bookable slots, minimum
            # booking notice re-applied at search time (not just baked
            # into `booking_closes_at` at generation time, since "now" has
            # moved on since generation ran), never expose blocked/full/
            # booked/expired/cancelled slots or their identities' reasons.
            if slot.status != "AVAILABLE":
                continue
            if slot.booking_closes_at is not None and slot.booking_closes_at <= now:
                continue
            available_capacity = slot.capacity - slot.held_capacity - slot.booked_capacity
            if available_capacity <= 0:
                continue

            views.append(
                AvailableSlotView(
                    slot=slot,
                    local_start_at=utc_to_local(slot.start_at, display_timezone),
                    local_end_at=utc_to_local(slot.end_at, display_timezone),
                    available_capacity=available_capacity,
                    price=service.price,
                    currency=service.currency,
                    pro_bono=service.pro_bono,
                )
            )

        start = page * size
        return views[start : start + size]
