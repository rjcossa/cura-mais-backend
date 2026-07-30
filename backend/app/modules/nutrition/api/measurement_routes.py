"""Professional-facing measurement APIs (Nutrition spec 13.4, 13.6).
Patient self-submission (spec 13.5) is exposed separately at
`/nutrition/me/engagements/{id}/measurements` in `patient_routes.py`.
"""

from __future__ import annotations

import datetime
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.core.envelope import ErrorEnvelope, success
from app.modules.identity.api.deps import CurrentAuth
from app.modules.identity.domain.enums import PermissionCode
from app.modules.nutrition.api.deps import DbSession, get_measurement_service, require_permission
from app.modules.nutrition.api.dto import measurement_out
from app.modules.nutrition.application.measurement_service import NutritionMeasurementService
from app.modules.nutrition.application.schemas import RecordMeasurementRequest

router = APIRouter(tags=["Nutrition — Measurements"], responses={401: {"model": ErrorEnvelope}})

ServiceDep = Annotated[NutritionMeasurementService, Depends(get_measurement_service)]


@router.post("/nutrition/engagements/{engagement_id}/measurements", summary="Record professional measurement")
async def record_measurement(
    engagement_id: uuid.UUID, auth: CurrentAuth, body: RecordMeasurementRequest, db: DbSession, service: ServiceDep
):
    require_permission(auth, PermissionCode.NUTRITION_MEASUREMENT_RECORD_SELF.value)
    measurement = await service.record_professional(
        engagement_id,
        actor_user_id=auth.user.id,
        measurement_type=body.measurement_type,
        value=body.value,
        unit_code=body.unit,
        measured_at=body.measured_at,
        method_code=body.method_code,
        verification_status=body.verification_status,
        goal_id=body.goal_id,
    )
    await db.flush()
    return success(measurement_out(measurement).model_dump(by_alias=True, mode="json"))


@router.get("/nutrition/engagements/{engagement_id}/measurements", summary="List measurements")
async def list_measurements(
    engagement_id: uuid.UUID,
    auth: CurrentAuth,
    service: ServiceDep,
    type: Annotated[str | None, Query(alias="type")] = None,
    date_from: Annotated[datetime.date | None, Query(alias="dateFrom")] = None,
    date_to: Annotated[datetime.date | None, Query(alias="dateTo")] = None,
    source_type: Annotated[str | None, Query(alias="sourceType")] = None,
):
    require_permission(auth, PermissionCode.NUTRITION_MEASUREMENT_RECORD_SELF.value)
    measured_from = datetime.datetime.combine(date_from, datetime.time.min, tzinfo=datetime.UTC) if date_from else None
    measured_to = datetime.datetime.combine(date_to, datetime.time.max, tzinfo=datetime.UTC) if date_to else None
    measurements = await service.list_for_engagement(
        engagement_id,
        actor_user_id=auth.user.id,
        measurement_type=type,
        date_from=measured_from,
        date_to=measured_to,
        source_type=source_type,
    )
    return success({"items": [measurement_out(m).model_dump(by_alias=True, mode="json") for m in measurements]})
