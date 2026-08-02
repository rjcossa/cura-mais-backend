"""Back-office APIs (Nutrition spec 18.1-18.2). Scoped to search/detail
only this session — safety-case search/assign (18.3-18.4), administrative
correction (18.5), and export (18.6) all need infrastructure
(safety flags, a correction/projection framework, async export pipeline)
that Iterations 4/7/8 build — see NUTRITION_MODULE_HANDOFF.md. No
ownership check is needed here (unlike `engagement_routes.py`/
`patient_routes.py`) — that is exactly what distinguishes back-office
access from self-service access.
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.core.envelope import ErrorEnvelope, success
from app.modules.identity.api.deps import CurrentAuth
from app.modules.identity.domain.enums import PermissionCode
from app.modules.nutrition.api.deps import PlanServiceDep, get_engagement_service, require_permission
from app.modules.nutrition.api.dto import engagement_out, member_out
from app.modules.nutrition.application.engagement_service import NutritionEngagementService
from app.modules.nutrition.application.schemas import EngagementDetailOut, PageMetaOut, PlanReviewQueueRowOut

router = APIRouter(
    prefix="/back-office/nutrition", tags=["Nutrition — Back Office"], responses={401: {"model": ErrorEnvelope}}
)

ServiceDep = Annotated[NutritionEngagementService, Depends(get_engagement_service)]


@router.get("/engagements", summary="Search engagements")
async def search_engagements(
    auth: CurrentAuth,
    service: ServiceDep,
    # Explicit camelCase aliases: query parameters are *not* covered by
    # `CamelModel`'s automatic aliasing (that only applies to request
    # bodies), so a plain `engagement_type: str | None = None` would be
    # snake_case on the wire — inconsistent with the conceptually identical
    # `engagementType` filter on `engagement_routes.list_engagements`.
    patient_id: Annotated[uuid.UUID | None, Query(alias="patientId")] = None,
    status: Annotated[str | None, Query()] = None,
    engagement_type: Annotated[str | None, Query(alias="engagementType")] = None,
    page: Annotated[int, Query(ge=0)] = 0,
    size: Annotated[int, Query(ge=1, le=100)] = 20,
):
    require_permission(auth, PermissionCode.NUTRITION_ENGAGEMENT_SEARCH.value)
    rows, total = await service.search_back_office(
        patient_id=patient_id, status=status, engagement_type=engagement_type, page=page, size=size
    )
    return success(
        {
            "items": [engagement_out(e).model_dump(by_alias=True, mode="json") for e in rows],
            "meta": PageMetaOut(page=page, size=size, total=total).model_dump(by_alias=True, mode="json"),
        }
    )


@router.get("/engagements/{engagement_id}", summary="Get engagement (back office)")
async def get_engagement(engagement_id: uuid.UUID, auth: CurrentAuth, service: ServiceDep):
    require_permission(auth, PermissionCode.NUTRITION_ENGAGEMENT_READ.value)
    engagement = await service.get_unrestricted(engagement_id)
    members = await service.list_members(engagement.id)
    out = EngagementDetailOut(**engagement_out(engagement).model_dump(), members=[member_out(m) for m in members])
    return success(out.model_dump(by_alias=True, mode="json"))


@router.get("/plan-versions/pending-review", summary="List plan versions awaiting review")
async def list_plan_versions_pending_review(
    auth: CurrentAuth,
    service: PlanServiceDep,
    page: Annotated[int, Query(ge=0)] = 0,
    size: Annotated[int, Query(ge=1, le=100)] = 20,
):
    """The consumer `submit_for_review` never had.

    Gated on `NUTRITION_ENGAGEMENT_SEARCH` — the existing back-office
    "look across engagements" permission — rather than a new code: this is
    the same act of reading beyond one's own engagements, and the module's
    six plan permission codes are all `_SELF`-scoped professional ones that
    would be wrong here. A dedicated `NUTRITION_PLAN_REVIEW_QUEUE_READ`
    belongs with Iteration 5's reviewer *assignment*, when there is
    something to assign; adding one now would seed a permission nothing
    distinguishes.
    """
    require_permission(auth, PermissionCode.NUTRITION_ENGAGEMENT_SEARCH.value)
    rows, total = await service.list_pending_review(page=page, size=size)
    return success(
        {
            "items": [
                PlanReviewQueueRowOut(
                    plan_version_id=version.id,
                    plan_id=plan.id,
                    plan_number=plan.plan_number,
                    plan_title=plan.title,
                    engagement_id=plan.engagement_id,
                    version_number=version.version_number,
                    validation_status=version.validation_status,
                    duration_days=version.duration_days,
                    submitted_at=version.submitted_at,
                    submitted_by=version.submitted_by,
                ).model_dump(by_alias=True, mode="json")
                for version, plan in rows
            ],
            "meta": PageMetaOut(page=page, size=size, total=total).model_dump(by_alias=True, mode="json"),
        }
    )
