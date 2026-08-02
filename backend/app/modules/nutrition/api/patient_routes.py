"""Patient-facing "me" APIs (Nutrition spec's `PatientNutritionController`,
package structure section 5; read-only engagement/goal access plus
measurement self-submission, spec 13.5, 16.2-ish read shapes scoped down
to what Iterations 1-2 actually have — no plan exists yet to serve
`getCurrentPlan`/`getPlanDay`, spec 16.2/16.3).
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.core.envelope import ErrorEnvelope, success
from app.modules.identity.api.deps import CurrentAuth
from app.modules.identity.domain.enums import PermissionCode
from app.modules.nutrition.api.deps import (
    DbSession,
    get_engagement_service,
    get_goal_service,
    get_measurement_service,
    require_permission,
)
from app.modules.nutrition.api.dto import engagement_out, goal_out, measurement_out
from app.modules.nutrition.application.engagement_service import NutritionEngagementService
from app.modules.nutrition.application.goal_service import NutritionGoalService
from app.modules.nutrition.application.measurement_service import NutritionMeasurementService
from app.modules.nutrition.application.schemas import PageMetaOut, SubmitMeasurementRequest

router = APIRouter(prefix="/nutrition/me", tags=["Nutrition — Patient"], responses={401: {"model": ErrorEnvelope}})

EngagementServiceDep = Annotated[NutritionEngagementService, Depends(get_engagement_service)]
GoalServiceDep = Annotated[NutritionGoalService, Depends(get_goal_service)]
MeasurementServiceDep = Annotated[NutritionMeasurementService, Depends(get_measurement_service)]


@router.get("/engagements", summary="List own nutrition engagements (patient)")
async def list_my_engagements(
    auth: CurrentAuth,
    service: EngagementServiceDep,
    status: str | None = None,
    page: Annotated[int, Query(ge=0)] = 0,
    size: Annotated[int, Query(ge=1, le=100)] = 20,
):
    require_permission(auth, PermissionCode.NUTRITION_ENGAGEMENT_READ_SELF.value)
    rows, total = await service.list_for_patient(patient_id=auth.user.id, status=status, page=page, size=size)
    return success(
        {
            "items": [engagement_out(e).model_dump(by_alias=True, mode="json") for e in rows],
            "meta": PageMetaOut(page=page, size=size, total=total).model_dump(by_alias=True, mode="json"),
        }
    )


@router.get("/engagements/{engagement_id}", summary="Get own nutrition engagement")
async def get_my_engagement(engagement_id: uuid.UUID, auth: CurrentAuth, service: EngagementServiceDep):
    require_permission(auth, PermissionCode.NUTRITION_ENGAGEMENT_READ_SELF.value)
    engagement = await service.get_for_actor(engagement_id, actor_user_id=auth.user.id)
    return success(engagement_out(engagement).model_dump(by_alias=True, mode="json"))


@router.get("/engagements/{engagement_id}/goals", summary="Read own nutrition goals")
async def list_my_goals(engagement_id: uuid.UUID, auth: CurrentAuth, service: GoalServiceDep):
    require_permission(auth, PermissionCode.NUTRITION_GOAL_READ_SELF.value)
    goals = await service.list_for_engagement(engagement_id, actor_user_id=auth.user.id)
    return success({"items": [goal_out(g).model_dump(by_alias=True, mode="json") for g in goals]})


@router.post("/engagements/{engagement_id}/measurements", summary="Submit self-reported measurement")
async def submit_measurement(
    engagement_id: uuid.UUID,
    auth: CurrentAuth,
    body: SubmitMeasurementRequest,
    db: DbSession,
    service: MeasurementServiceDep,
):
    require_permission(auth, PermissionCode.NUTRITION_MEASUREMENT_SUBMIT_SELF.value)
    measurement = await service.submit_patient(
        engagement_id,
        actor_user_id=auth.user.id,
        measurement_type=body.measurement_type,
        value=body.value,
        unit_code=body.unit,
        measured_at=body.measured_at,
        goal_id=body.goal_id,
    )
    await db.flush()
    return success(measurement_out(measurement).model_dump(by_alias=True, mode="json"))


@router.get("/engagements/{engagement_id}/measurements", summary="List own measurements")
async def list_my_measurements(
    engagement_id: uuid.UUID,
    auth: CurrentAuth,
    service: MeasurementServiceDep,
    type: Annotated[str | None, Query(alias="type")] = None,
):
    require_permission(auth, PermissionCode.NUTRITION_MEASUREMENT_SUBMIT_SELF.value)
    measurements = await service.list_for_engagement(engagement_id, actor_user_id=auth.user.id, measurement_type=type)
    return success({"items": [measurement_out(m).model_dump(by_alias=True, mode="json") for m in measurements]})
