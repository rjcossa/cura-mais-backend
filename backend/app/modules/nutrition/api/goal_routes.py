"""Professional-facing goal APIs (Nutrition spec 13.1-13.3). Patient
read-only access to the same goals is exposed separately at
`/nutrition/me/engagements/{id}/goals` in `patient_routes.py`, gated by
`NUTRITION_GOAL_READ_SELF` rather than this file's `NUTRITION_GOAL_MANAGE_SELF`.
"""

from __future__ import annotations

import datetime
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Header

from app.core.envelope import ErrorEnvelope, success
from app.modules.identity.api.deps import CurrentAuth
from app.modules.identity.domain.enums import PermissionCode
from app.modules.nutrition.api.deps import DbSession, flush_and_refresh, get_goal_service, require_permission
from app.modules.nutrition.api.dto import goal_out
from app.modules.nutrition.application.goal_service import NutritionGoalService
from app.modules.nutrition.application.schemas import ChangeGoalStatusRequest, CreateGoalRequest, UpdateGoalRequest

router = APIRouter(tags=["Nutrition — Goals"], responses={401: {"model": ErrorEnvelope}})

ServiceDep = Annotated[NutritionGoalService, Depends(get_goal_service)]


@router.post("/nutrition/engagements/{engagement_id}/goals", summary="Create goal")
async def create_goal(
    engagement_id: uuid.UUID, auth: CurrentAuth, body: CreateGoalRequest, db: DbSession, service: ServiceDep
):
    require_permission(auth, PermissionCode.NUTRITION_GOAL_MANAGE_SELF.value)
    goal = await service.create_goal(
        engagement_id,
        actor_user_id=auth.user.id,
        goal_type=body.goal_type,
        title=body.title,
        description=body.description,
        baseline_value=body.baseline.value if body.baseline else None,
        baseline_unit_code=body.baseline.unit if body.baseline else None,
        baseline_measurement_id=body.baseline_measurement_id,
        target_min_value=body.target.minimum if body.target else None,
        target_preferred_value=body.target.preferred if body.target else None,
        target_max_value=body.target.maximum if body.target else None,
        target_unit_code=body.target.unit if body.target else None,
        target_direction=body.target.direction if body.target else None,
        target_date=body.target_date,
        priority=body.priority,
        patient_agreed=body.patient_agreed,
        now=datetime.datetime.now(datetime.UTC),
    )
    await db.flush()
    return success(goal_out(goal).model_dump(by_alias=True, mode="json"))


@router.get("/nutrition/engagements/{engagement_id}/goals", summary="List goals for engagement")
async def list_goals(engagement_id: uuid.UUID, auth: CurrentAuth, service: ServiceDep, status: str | None = None):
    require_permission(auth, PermissionCode.NUTRITION_GOAL_MANAGE_SELF.value)
    goals = await service.list_for_engagement(engagement_id, actor_user_id=auth.user.id, status=status)
    return success({"items": [goal_out(g).model_dump(by_alias=True, mode="json") for g in goals]})


@router.patch("/nutrition/goals/{goal_id}", summary="Update goal")
async def update_goal(
    goal_id: uuid.UUID,
    auth: CurrentAuth,
    body: UpdateGoalRequest,
    db: DbSession,
    service: ServiceDep,
    if_match: Annotated[str | None, Header(alias="If-Match")] = None,
):
    require_permission(auth, PermissionCode.NUTRITION_GOAL_MANAGE_SELF.value)
    current = await service.get_for_actor(goal_id, actor_user_id=auth.user.id)
    expected_version = int(if_match.strip('"')) if if_match else current.version

    goal = await service.update_goal(
        goal_id,
        actor_user_id=auth.user.id,
        expected_version=expected_version,
        title=body.title,
        description=body.description,
        target_min_value=body.target.minimum if body.target else None,
        target_preferred_value=body.target.preferred if body.target else None,
        target_max_value=body.target.maximum if body.target else None,
        target_unit_code=body.target.unit if body.target else None,
        target_date=body.target_date,
        priority=body.priority,
    )
    await flush_and_refresh(db, goal)
    return success(goal_out(goal).model_dump(by_alias=True, mode="json"))


@router.post("/nutrition/goals/{goal_id}/status", summary="Change goal status")
async def change_goal_status(
    goal_id: uuid.UUID,
    auth: CurrentAuth,
    body: ChangeGoalStatusRequest,
    db: DbSession,
    service: ServiceDep,
    if_match: Annotated[str | None, Header(alias="If-Match")] = None,
):
    require_permission(auth, PermissionCode.NUTRITION_GOAL_MANAGE_SELF.value)
    current = await service.get_for_actor(goal_id, actor_user_id=auth.user.id)
    expected_version = int(if_match.strip('"')) if if_match else current.version

    goal = await service.change_status(
        goal_id,
        actor_user_id=auth.user.id,
        target_status=body.target_status,
        reason=body.reason,
        expected_version=expected_version,
    )
    await flush_and_refresh(db, goal)
    return success(goal_out(goal).model_dump(by_alias=True, mode="json"))
