"""Public availability search (spec section 11) — unauthenticated."""

from __future__ import annotations

import datetime
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.core.envelope import success
from app.modules.appointments.api.deps import get_availability_search_service
from app.modules.appointments.application.availability_search_service import AvailabilitySearchService
from app.modules.appointments.application.schemas import AvailabilitySearchOut, AvailableSlotOut

router = APIRouter(prefix="/public/providers", tags=["Appointments — Public"])

# Spec section 7: "The platform default for Mozambique-based providers may
# be Africa/Maputo, but this must not be hard-coded for all providers" —
# this is only the fallback when a caller omits `timezone` entirely, never
# an override of an explicitly-requested display time zone.
_FALLBACK_DISPLAY_TIMEZONE = "Africa/Maputo"


@router.get("/{provider_id}/availability", summary="Search a provider's public availability")
async def search_availability(
    provider_id: uuid.UUID,
    service: Annotated[AvailabilitySearchService, Depends(get_availability_search_service)],
    service_id: uuid.UUID = Query(alias="serviceId"),
    date_from: datetime.date = Query(alias="dateFrom"),
    date_to: datetime.date = Query(alias="dateTo"),
    delivery_mode: str | None = Query(default=None, alias="deliveryMode"),
    location_id: uuid.UUID | None = Query(default=None, alias="locationId"),
    timezone: str = Query(default=None),
    page: int = Query(default=0, ge=0),
    size: int = Query(default=100, ge=1, le=200),
):
    display_timezone = timezone or _FALLBACK_DISPLAY_TIMEZONE
    views = await service.search(
        provider_id=provider_id,
        service_id=service_id,
        date_from=date_from,
        date_to=date_to,
        delivery_mode=delivery_mode,
        location_id=location_id,
        display_timezone=display_timezone,
        now=datetime.datetime.now(datetime.UTC),
        page=page,
        size=size,
    )
    out = AvailabilitySearchOut(
        provider_id=provider_id,
        service_id=service_id,
        timezone=display_timezone,
        slots=[
            AvailableSlotOut(
                slot_id=v.slot.id,
                start_at=v.slot.start_at,
                end_at=v.slot.end_at,
                local_start_at=v.local_start_at,
                local_end_at=v.local_end_at,
                delivery_mode=v.slot.delivery_mode,
                available_capacity=v.available_capacity,
                price=v.price,
                currency=v.currency,
                pro_bono=v.pro_bono,
            )
            for v in views
        ],
    )
    return success(out.model_dump(by_alias=True, mode="json"))
