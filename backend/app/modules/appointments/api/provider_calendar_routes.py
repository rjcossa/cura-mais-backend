"""Provider calendar (spec section 16.3)."""

from __future__ import annotations

import datetime
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.core.envelope import ErrorEnvelope, success
from app.core.exceptions import PermissionDeniedError
from app.modules.appointments.api.deps import CurrentAuth, CurrentProviderId, get_appointment_query_service
from app.modules.appointments.application.appointment_query_service import AppointmentQueryService
from app.modules.appointments.application.schemas import ProviderCalendarEntryOut
from app.modules.identity.domain.enums import PermissionCode

router = APIRouter(
    prefix="/appointments/provider",
    tags=["Appointments — Provider"],
    responses={401: {"model": ErrorEnvelope}, 403: {"model": ErrorEnvelope}},
)


def _require(auth: CurrentAuth, code: str) -> None:
    if code not in auth.claims.permissions:
        raise PermissionDeniedError()


@router.get("/calendar", summary="Get the current provider's calendar")
async def get_calendar(
    auth: CurrentAuth,
    provider_id: CurrentProviderId,
    query_service: Annotated[AppointmentQueryService, Depends(get_appointment_query_service)],
    date_from: datetime.date = Query(alias="dateFrom"),
    date_to: datetime.date = Query(alias="dateTo"),
    status: str | None = None,
    service_id: uuid.UUID | None = Query(default=None, alias="serviceId"),
    location_id: uuid.UUID | None = Query(default=None, alias="locationId"),
):
    _require(auth, PermissionCode.PROVIDER_APPOINTMENT_READ_SELF.value)
    date_from_dt = datetime.datetime.combine(date_from, datetime.time.min, tzinfo=datetime.UTC)
    date_to_dt = datetime.datetime.combine(date_to + datetime.timedelta(days=1), datetime.time.min, tzinfo=datetime.UTC)
    statuses = status.split(",") if status else None

    appointments = await query_service.get_provider_calendar(
        provider_id,
        date_from=date_from_dt,
        date_to=date_to_dt,
        status=statuses,
        service_id=service_id,
        location_id=location_id,
    )
    entries = [
        ProviderCalendarEntryOut(
            id=a.id,
            appointment_number=a.appointment_number,
            status=a.status,
            start_at=a.start_at,
            end_at=a.end_at,
            delivery_mode=a.delivery_mode,
            service_id=a.service_id,
        ).model_dump(by_alias=True, mode="json")
        for a in appointments
    ]
    return success({"providerId": str(provider_id), "appointments": entries})
