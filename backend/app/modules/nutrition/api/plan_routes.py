"""Plan authoring, validation and publication APIs (Nutrition spec section
14, 16.1) — Iteration 4.

Two prefixes, because plans are engagement-scoped at creation and
plan-scoped thereafter: `/nutrition/engagements/{id}/plans` creates and
lists, `/nutrition/plans/{id}` does everything to an existing plan. Same
split `calculation_routes.py` already makes for the same reason.

Object-level authorisation lives in `application/plan_service.py`, not
here: the permission codes below gate whether a caller's *role* may ever
call the endpoint, and the service decides whether *this* plan belongs to
an engagement they are the primary nutritionist of. Same two-layer split
every other route file in this module documents.

**No new permission codes.** The six spec 6.1 plan codes were declared in
session 1 and unreachable until now — `NUTRITION_PLAN_CREATE_SELF`,
`_UPDATE_DRAFT_SELF`, `_REVIEW_SELF`, `_PUBLISH_SELF`, `_WITHDRAW_SELF`
and the patient-side `_READ_SELF`. Structure edits (days, meals, items,
alternatives, targets) all reuse `NUTRITION_PLAN_UPDATE_DRAFT_SELF`:
they are all "change this draft", and minting a code per child entity
would make the API look more finely authorised than it is while the real
boundary — "is this draft yours" — is the service's object-level check
regardless. `NUTRITION_PLAN_ASSIGN_SELF` stays unreachable until
Iteration 5 builds assignments.

`If-Match` is accepted on the one endpoint that mutates the version row
itself. The structural endpoints do not take it: they insert child rows
rather than updating the version, so there is no version counter for the
client to have a stale view of — and demanding one would be ceremony.
"""

from __future__ import annotations

import datetime
import uuid
from typing import Annotated

from fastapi import APIRouter, Header

from app.core.envelope import ErrorEnvelope, success
from app.modules.identity.api.deps import CurrentAuth
from app.modules.identity.domain.enums import PermissionCode
from app.modules.nutrition.api.deps import DbSession, PlanServiceDep, flush_and_refresh, require_permission
from app.modules.nutrition.api.dto import (
    plan_item_out,
    plan_out,
    plan_target_out,
    plan_validation_run_out,
    plan_version_detail_out,
    plan_version_out,
)
from app.modules.nutrition.application.schemas import (
    AddPlanDayRequest,
    AddPlanItemRequest,
    AddPlanMealRequest,
    CreatePlanRequest,
    PlanDetailOut,
    ReviewPlanRequest,
    SetPlanTargetRequest,
    UpdatePlanDraftRequest,
    WithdrawPlanRequest,
)
from app.modules.nutrition.domain.exceptions import NutritionError

engagement_router = APIRouter(
    prefix="/nutrition/engagements", tags=["Nutrition — Plans"], responses={401: {"model": ErrorEnvelope}}
)
plan_router = APIRouter(
    prefix="/nutrition/plans", tags=["Nutrition — Plans"], responses={401: {"model": ErrorEnvelope}}
)


def _now() -> datetime.datetime:
    return datetime.datetime.now(datetime.UTC)


def _expected_version(if_match: str | None) -> int:
    """Same `If-Match` handling as every other optimistic-locked write in
    this codebase: a missing or unparseable header is a client error, not a
    licence to overwrite whatever is there.
    """
    if if_match is None:
        raise NutritionError.for_code(
            "NUTRITION_PLAN_VERSION_CONFLICT", message="An If-Match header carrying the plan version is required."
        )
    try:
        return int(if_match.strip().strip('"'))
    except ValueError as exc:
        raise NutritionError.for_code(
            "NUTRITION_PLAN_VERSION_CONFLICT", message="The If-Match header is not a valid version."
        ) from exc


# --- engagement-scoped ---------------------------------------------------------


@engagement_router.post("/{engagement_id}/plans", summary="Create a nutrition plan and its first draft version")
async def create_plan(
    engagement_id: uuid.UUID,
    body: CreatePlanRequest,
    auth: CurrentAuth,
    service: PlanServiceDep,
    db: DbSession,
):
    require_permission(auth, PermissionCode.NUTRITION_PLAN_CREATE_SELF.value)
    plan, version = await service.create_plan(
        engagement_id,
        actor_user_id=auth.user.id,
        title=body.title,
        summary=body.summary,
        plan_type=body.plan_type,
        duration_days=body.duration_days,
        now=_now(),
    )
    await flush_and_refresh(db, plan, version)
    out = PlanDetailOut(**plan_out(plan).model_dump(), versions=[plan_version_out(version)])
    return success(out.model_dump(by_alias=True, mode="json"))


@engagement_router.get("/{engagement_id}/plans", summary="List an engagement's nutrition plans")
async def list_plans(engagement_id: uuid.UUID, auth: CurrentAuth, service: PlanServiceDep):
    require_permission(auth, PermissionCode.NUTRITION_PLAN_READ_SELF.value)
    plans = await service.list_plans(engagement_id, actor_user_id=auth.user.id)
    return success({"items": [plan_out(p).model_dump(by_alias=True, mode="json") for p in plans]})


# --- plan-scoped ---------------------------------------------------------------


@plan_router.get("/{plan_id}", summary="Read a plan and its version history")
async def get_plan(plan_id: uuid.UUID, auth: CurrentAuth, service: PlanServiceDep):
    require_permission(auth, PermissionCode.NUTRITION_PLAN_READ_SELF.value)
    plan, versions = await service.get_plan(plan_id, actor_user_id=auth.user.id)
    out = PlanDetailOut(**plan_out(plan).model_dump(), versions=[plan_version_out(v) for v in versions])
    return success(out.model_dump(by_alias=True, mode="json"))


@plan_router.get("/{plan_id}/versions/{version_id}", summary="Read a plan version in full")
async def get_plan_version(plan_id: uuid.UUID, version_id: uuid.UUID, auth: CurrentAuth, service: PlanServiceDep):
    require_permission(auth, PermissionCode.NUTRITION_PLAN_READ_SELF.value)
    version, days, meals, items, alternatives, targets = await service.get_version_detail(
        plan_id, version_id, actor_user_id=auth.user.id
    )
    out = plan_version_detail_out(version, days, meals, items, alternatives, targets)
    return success(out.model_dump(by_alias=True, mode="json"))


@plan_router.post("/{plan_id}/versions", summary="Start a new draft version")
async def start_new_draft(plan_id: uuid.UUID, auth: CurrentAuth, service: PlanServiceDep, db: DbSession):
    require_permission(auth, PermissionCode.NUTRITION_PLAN_UPDATE_DRAFT_SELF.value)
    draft = await service.start_new_draft(plan_id, actor_user_id=auth.user.id)
    await flush_and_refresh(db, draft)
    return success(plan_version_out(draft).model_dump(by_alias=True, mode="json"))


@plan_router.patch("/{plan_id}/versions/{version_id}", summary="Update a draft version's own fields")
async def update_draft(
    plan_id: uuid.UUID,
    version_id: uuid.UUID,
    body: UpdatePlanDraftRequest,
    auth: CurrentAuth,
    service: PlanServiceDep,
    db: DbSession,
    if_match: Annotated[str | None, Header(alias="If-Match")] = None,
):
    require_permission(auth, PermissionCode.NUTRITION_PLAN_UPDATE_DRAFT_SELF.value)
    draft = await service.update_draft(
        plan_id,
        version_id,
        actor_user_id=auth.user.id,
        expected_version=_expected_version(if_match),
        duration_days=body.duration_days,
        notes=body.notes,
    )
    await flush_and_refresh(db, draft)
    return success(plan_version_out(draft).model_dump(by_alias=True, mode="json"))


@plan_router.post("/{plan_id}/versions/{version_id}/days", summary="Add a day to a draft version")
async def add_day(
    plan_id: uuid.UUID,
    version_id: uuid.UUID,
    body: AddPlanDayRequest,
    auth: CurrentAuth,
    service: PlanServiceDep,
    db: DbSession,
):
    require_permission(auth, PermissionCode.NUTRITION_PLAN_UPDATE_DRAFT_SELF.value)
    day = await service.add_day(
        plan_id, version_id, actor_user_id=auth.user.id, day_number=body.day_number, label=body.label
    )
    await flush_and_refresh(db, day)
    return success({"id": str(day.id), "dayNumber": day.day_number, "label": day.label})


@plan_router.post("/{plan_id}/versions/{version_id}/days/{day_id}/meals", summary="Add a meal to a day")
async def add_meal(
    plan_id: uuid.UUID,
    version_id: uuid.UUID,
    day_id: uuid.UUID,
    body: AddPlanMealRequest,
    auth: CurrentAuth,
    service: PlanServiceDep,
    db: DbSession,
):
    require_permission(auth, PermissionCode.NUTRITION_PLAN_UPDATE_DRAFT_SELF.value)
    meal = await service.add_meal(
        plan_id,
        version_id,
        day_id,
        actor_user_id=auth.user.id,
        meal_code=body.meal_code,
        scheduled_time=body.scheduled_time,
        notes=body.notes,
    )
    await flush_and_refresh(db, meal)
    return success(
        {
            "id": str(meal.id),
            "mealCode": meal.meal_code,
            "sequenceNumber": meal.sequence_number,
            "scheduledTime": meal.scheduled_time.isoformat() if meal.scheduled_time else None,
        }
    )


@plan_router.post("/{plan_id}/versions/{version_id}/meals/{meal_id}/items", summary="Add an item to a meal")
async def add_item(
    plan_id: uuid.UUID,
    version_id: uuid.UUID,
    meal_id: uuid.UUID,
    body: AddPlanItemRequest,
    auth: CurrentAuth,
    service: PlanServiceDep,
    db: DbSession,
):
    require_permission(auth, PermissionCode.NUTRITION_PLAN_UPDATE_DRAFT_SELF.value)
    item = await service.add_item(
        plan_id,
        version_id,
        meal_id,
        actor_user_id=auth.user.id,
        item_type=body.item_type,
        recipe_version_id=body.recipe_version_id,
        food_catalogue_item_id=body.food_catalogue_item_id,
        description=body.description,
        servings=body.servings,
        quantity=body.quantity,
        quantity_unit_code=body.quantity_unit_code,
    )
    await flush_and_refresh(db, item)
    return success(plan_item_out(item).model_dump(by_alias=True, mode="json"))


@plan_router.post(
    "/{plan_id}/versions/{version_id}/items/{item_id}/alternatives", summary="Add an alternative to an item"
)
async def add_alternative(
    plan_id: uuid.UUID,
    version_id: uuid.UUID,
    item_id: uuid.UUID,
    body: AddPlanItemRequest,
    auth: CurrentAuth,
    service: PlanServiceDep,
    db: DbSession,
):
    require_permission(auth, PermissionCode.NUTRITION_PLAN_UPDATE_DRAFT_SELF.value)
    alternative = await service.add_alternative(
        plan_id,
        version_id,
        item_id,
        actor_user_id=auth.user.id,
        item_type=body.item_type,
        recipe_version_id=body.recipe_version_id,
        food_catalogue_item_id=body.food_catalogue_item_id,
        description=body.description,
        servings=body.servings,
        quantity=body.quantity,
        quantity_unit_code=body.quantity_unit_code,
    )
    await flush_and_refresh(db, alternative)
    return success(plan_item_out(alternative).model_dump(by_alias=True, mode="json"))


@plan_router.delete("/{plan_id}/versions/{version_id}/items/{item_id}", summary="Remove an item from a draft")
async def remove_item(
    plan_id: uuid.UUID, version_id: uuid.UUID, item_id: uuid.UUID, auth: CurrentAuth, service: PlanServiceDep
):
    require_permission(auth, PermissionCode.NUTRITION_PLAN_UPDATE_DRAFT_SELF.value)
    await service.remove_item(plan_id, version_id, item_id, actor_user_id=auth.user.id)
    return success({"removed": True})


@plan_router.put("/{plan_id}/versions/{version_id}/targets", summary="Set a nutrient target on a draft version")
async def set_target(
    plan_id: uuid.UUID,
    version_id: uuid.UUID,
    body: SetPlanTargetRequest,
    auth: CurrentAuth,
    service: PlanServiceDep,
    db: DbSession,
):
    require_permission(auth, PermissionCode.NUTRITION_PLAN_UPDATE_DRAFT_SELF.value)
    target = await service.set_target(
        plan_id,
        version_id,
        actor_user_id=auth.user.id,
        target_code=body.target_code,
        unit_code=body.unit_code,
        source_type=body.source_type,
        calculation_record_id=body.calculation_record_id,
        minimum_value=body.minimum_value,
        preferred_value=body.preferred_value,
        maximum_value=body.maximum_value,
    )
    await flush_and_refresh(db, target)
    return success(plan_target_out(target).model_dump(by_alias=True, mode="json"))


@plan_router.post("/{plan_id}/versions/{version_id}/validate", summary="Run validation against a draft version")
async def run_validation(
    plan_id: uuid.UUID, version_id: uuid.UUID, auth: CurrentAuth, service: PlanServiceDep, db: DbSession
):
    require_permission(auth, PermissionCode.NUTRITION_PLAN_UPDATE_DRAFT_SELF.value)
    run, findings = await service.run_validation(plan_id, version_id, actor_user_id=auth.user.id)
    await flush_and_refresh(db, run)
    return success(plan_validation_run_out(run, findings).model_dump(by_alias=True, mode="json"))


@plan_router.get("/{plan_id}/validation-runs/{run_id}", summary="Read a validation run and its findings")
async def get_validation_run(plan_id: uuid.UUID, run_id: uuid.UUID, auth: CurrentAuth, service: PlanServiceDep):
    require_permission(auth, PermissionCode.NUTRITION_PLAN_READ_SELF.value)
    run, findings = await service.get_validation_run(plan_id, run_id, actor_user_id=auth.user.id)
    return success(plan_validation_run_out(run, findings).model_dump(by_alias=True, mode="json"))


@plan_router.post("/{plan_id}/versions/{version_id}/submit", summary="Submit a draft version for review")
async def submit_for_review(
    plan_id: uuid.UUID, version_id: uuid.UUID, auth: CurrentAuth, service: PlanServiceDep, db: DbSession
):
    require_permission(auth, PermissionCode.NUTRITION_PLAN_REVIEW_SELF.value)
    version = await service.submit_for_review(plan_id, version_id, actor_user_id=auth.user.id, now=_now())
    await flush_and_refresh(db, version)
    return success(plan_version_out(version).model_dump(by_alias=True, mode="json"))


@plan_router.post("/{plan_id}/versions/{version_id}/review", summary="Approve or reject a submitted version")
async def review(
    plan_id: uuid.UUID,
    version_id: uuid.UUID,
    body: ReviewPlanRequest,
    auth: CurrentAuth,
    service: PlanServiceDep,
    db: DbSession,
):
    require_permission(auth, PermissionCode.NUTRITION_PLAN_REVIEW_SELF.value)
    version = await service.review(
        plan_id,
        version_id,
        actor_user_id=auth.user.id,
        decision=body.decision,
        reason_code=body.reason_code,
        comments=body.comments,
        now=_now(),
    )
    await flush_and_refresh(db, version)
    return success(plan_version_out(version).model_dump(by_alias=True, mode="json"))


@plan_router.post("/{plan_id}/versions/{version_id}/publish", summary="Publish a validated draft version")
async def publish(plan_id: uuid.UUID, version_id: uuid.UUID, auth: CurrentAuth, service: PlanServiceDep, db: DbSession):
    require_permission(auth, PermissionCode.NUTRITION_PLAN_PUBLISH_SELF.value)
    version = await service.publish(plan_id, version_id, actor_user_id=auth.user.id, now=_now())
    await flush_and_refresh(db, version)
    return success(plan_version_out(version).model_dump(by_alias=True, mode="json"))


@plan_router.post("/{plan_id}/versions/{version_id}/withdraw", summary="Withdraw a published version")
async def withdraw(
    plan_id: uuid.UUID,
    version_id: uuid.UUID,
    body: WithdrawPlanRequest,
    auth: CurrentAuth,
    service: PlanServiceDep,
    db: DbSession,
):
    require_permission(auth, PermissionCode.NUTRITION_PLAN_WITHDRAW_SELF.value)
    version = await service.withdraw(
        plan_id, version_id, actor_user_id=auth.user.id, reason_code=body.reason_code, now=_now()
    )
    await flush_and_refresh(db, version)
    return success(plan_version_out(version).model_dump(by_alias=True, mode="json"))
