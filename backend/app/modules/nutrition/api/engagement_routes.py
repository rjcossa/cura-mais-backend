"""Professional-facing engagement APIs (Nutrition spec 11.1-11.8).

Reads on `/nutrition/engagements/{id}` also succeed for the engagement's
own patient (not just its primary nutritionist) — the real access check
lives in `NutritionEngagementService.get_for_actor`
(`app.modules.nutrition.application.access.can_read_engagement`), which
already has to handle "patient, primary nutritionist, or active care-team
member" for the patient-facing `/nutrition/me/...` routes
(`patient_routes.py`) to work; duplicating a narrower, path-based
restriction here would just be a second, redundant, and *weaker* gate
(permission-code-based, not object-based) since both `NUTRITIONIST` and
`PATIENT` roles hold the identical `NUTRITION_ENGAGEMENT_READ_SELF`
permission string per spec sections 6.1/6.2.
"""

from __future__ import annotations

import datetime
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Query, Request
from fastapi.responses import JSONResponse

from app.core.envelope import ErrorEnvelope, success
from app.core.idempotency import get_idempotent_response, save_idempotent_response
from app.modules.identity.api.deps import CurrentAuth
from app.modules.identity.domain.enums import PermissionCode
from app.modules.nutrition.api.deps import (
    CurrentProviderId,
    DbSession,
    flush_and_refresh,
    get_engagement_service,
    require_permission,
)
from app.modules.nutrition.api.dto import engagement_out, member_out
from app.modules.nutrition.application.engagement_service import NutritionEngagementService
from app.modules.nutrition.application.schemas import (
    AddCareTeamMemberRequest,
    CompleteEngagementRequest,
    CreateEngagementRequest,
    EngagementDetailOut,
    PageMetaOut,
    PauseEngagementRequest,
    TerminateEngagementRequest,
    UpdateEngagementRequest,
)

router = APIRouter(
    prefix="/nutrition/engagements", tags=["Nutrition — Engagements"], responses={401: {"model": ErrorEnvelope}}
)

ServiceDep = Annotated[NutritionEngagementService, Depends(get_engagement_service)]


async def _detail(service: NutritionEngagementService, engagement) -> dict:
    members = await service.list_members(engagement.id)
    out = EngagementDetailOut(**engagement_out(engagement).model_dump(), members=[member_out(m) for m in members])
    return out.model_dump(by_alias=True, mode="json")


@router.post("", summary="Create nutrition engagement")
async def create_engagement(
    request: Request,
    auth: CurrentAuth,
    body: CreateEngagementRequest,
    db: DbSession,
    service: ServiceDep,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
):
    require_permission(auth, PermissionCode.NUTRITION_ENGAGEMENT_CREATE.value)

    raw_body = await request.body()
    if idempotency_key:
        cached = await get_idempotent_response(db, "nutrition.engagement.create", idempotency_key, raw_body)
        if cached is not None:
            return JSONResponse(status_code=cached.status, content=cached.body)

    engagement = await service.create_engagement(
        actor_user_id=auth.user.id,
        patient_id=body.patient_id,
        dependant_id=body.dependant_id,
        primary_nutritionist_provider_id=body.primary_nutritionist_id,
        institution_id=body.institution_id,
        engagement_type=body.engagement_type,
        programme_code=body.programme_code,
        purpose_code=body.purpose,
        consent_reference_id=body.consent_reference,
        source_appointment_id=body.source_appointment_id,
        patient_timezone=body.patient_timezone,
        now=datetime.datetime.now(datetime.UTC),
    )
    await db.flush()
    body_out = success(engagement_out(engagement).model_dump(by_alias=True, mode="json"))

    if idempotency_key:
        await save_idempotent_response(db, "nutrition.engagement.create", idempotency_key, raw_body, 200, body_out)
    return body_out


@router.get("", summary="List own nutrition engagements (nutritionist)")
async def list_engagements(
    auth: CurrentAuth,
    service: ServiceDep,
    provider_id: CurrentProviderId,
    status: str | None = None,
    engagement_type: Annotated[str | None, Query(alias="engagementType")] = None,
    page: Annotated[int, Query(ge=0)] = 0,
    size: Annotated[int, Query(ge=1, le=100)] = 20,
):
    require_permission(auth, PermissionCode.NUTRITION_ENGAGEMENT_READ_SELF.value)
    rows, total = await service.list_for_provider(
        primary_nutritionist_provider_id=provider_id,
        status=status,
        engagement_type=engagement_type,
        page=page,
        size=size,
    )
    return success(
        {
            "items": [engagement_out(e).model_dump(by_alias=True, mode="json") for e in rows],
            "meta": PageMetaOut(page=page, size=size, total=total).model_dump(by_alias=True, mode="json"),
        }
    )


@router.get("/{engagement_id}", summary="Get engagement")
async def get_engagement(engagement_id: uuid.UUID, auth: CurrentAuth, service: ServiceDep):
    require_permission(auth, PermissionCode.NUTRITION_ENGAGEMENT_READ_SELF.value)
    engagement = await service.get_for_actor(engagement_id, actor_user_id=auth.user.id)
    return success(await _detail(service, engagement))


@router.patch("/{engagement_id}", summary="Update engagement metadata")
async def update_engagement(
    engagement_id: uuid.UUID,
    auth: CurrentAuth,
    body: UpdateEngagementRequest,
    db: DbSession,
    service: ServiceDep,
    if_match: Annotated[str | None, Header(alias="If-Match")] = None,
):
    require_permission(auth, PermissionCode.NUTRITION_ENGAGEMENT_UPDATE_SELF.value)
    current = await service.get_for_actor(engagement_id, actor_user_id=auth.user.id)
    expected_version = int(if_match.strip('"')) if if_match else current.version

    engagement = await service.update_engagement(
        engagement_id,
        actor_user_id=auth.user.id,
        expected_version=expected_version,
        purpose_code=body.purpose,
        programme_code=body.programme_code,
        institution_id=body.institution_id,
        expected_end_date=body.expected_end_date,
    )
    await flush_and_refresh(db, engagement)
    return success(engagement_out(engagement).model_dump(by_alias=True, mode="json"))


@router.post("/{engagement_id}/members", summary="Add care-team member")
async def add_care_team_member(
    engagement_id: uuid.UUID, auth: CurrentAuth, body: AddCareTeamMemberRequest, db: DbSession, service: ServiceDep
):
    require_permission(auth, PermissionCode.NUTRITION_ENGAGEMENT_UPDATE_SELF.value)
    member = await service.add_care_team_member(
        engagement_id,
        actor_user_id=auth.user.id,
        provider_id=body.provider_id,
        role=body.role,
        access_scope=body.access_scope,
        valid_until=body.valid_until,
        now=datetime.datetime.now(datetime.UTC),
    )
    await db.flush()
    return success(member_out(member).model_dump(by_alias=True, mode="json"))


@router.post("/{engagement_id}/pause", summary="Pause engagement")
async def pause_engagement(
    engagement_id: uuid.UUID,
    auth: CurrentAuth,
    body: PauseEngagementRequest,
    db: DbSession,
    service: ServiceDep,
    if_match: Annotated[str | None, Header(alias="If-Match")] = None,
):
    require_permission(auth, PermissionCode.NUTRITION_ENGAGEMENT_UPDATE_SELF.value)
    current = await service.get_for_actor(engagement_id, actor_user_id=auth.user.id)
    expected_version = int(if_match.strip('"')) if if_match else current.version

    engagement = await service.pause_engagement(
        engagement_id, actor_user_id=auth.user.id, reason=body.reason, expected_version=expected_version
    )
    await flush_and_refresh(db, engagement)
    return success(engagement_out(engagement).model_dump(by_alias=True, mode="json"))


@router.post("/{engagement_id}/resume", summary="Resume a paused engagement")
async def resume_engagement(
    engagement_id: uuid.UUID,
    auth: CurrentAuth,
    body: PauseEngagementRequest,
    db: DbSession,
    service: ServiceDep,
    if_match: Annotated[str | None, Header(alias="If-Match")] = None,
):
    """`PAUSED -> ACTIVE`. Not in the spec's own 11.1-11.8 API list, but
    without it a paused engagement can only be closed, never restarted —
    see `NutritionEngagementService.resume_engagement`'s docstring.

    Reuses `PauseEngagementRequest`: both bodies are a single optional
    `reason`, and inventing a `ResumeEngagementRequest` with the identical
    shape would only add a name.
    """
    require_permission(auth, PermissionCode.NUTRITION_ENGAGEMENT_UPDATE_SELF.value)
    current = await service.get_for_actor(engagement_id, actor_user_id=auth.user.id)
    expected_version = int(if_match.strip('"')) if if_match else current.version

    engagement = await service.resume_engagement(
        engagement_id, actor_user_id=auth.user.id, reason=body.reason, expected_version=expected_version
    )
    await flush_and_refresh(db, engagement)
    return success(engagement_out(engagement).model_dump(by_alias=True, mode="json"))


@router.post("/{engagement_id}/complete", summary="Complete engagement")
async def complete_engagement(
    engagement_id: uuid.UUID,
    auth: CurrentAuth,
    body: CompleteEngagementRequest,
    db: DbSession,
    service: ServiceDep,
    if_match: Annotated[str | None, Header(alias="If-Match")] = None,
):
    require_permission(auth, PermissionCode.NUTRITION_ENGAGEMENT_UPDATE_SELF.value)
    current = await service.get_for_actor(engagement_id, actor_user_id=auth.user.id)
    expected_version = int(if_match.strip('"')) if if_match else current.version

    engagement = await service.complete_engagement(
        engagement_id,
        actor_user_id=auth.user.id,
        summary=body.summary,
        expected_version=expected_version,
        now=datetime.datetime.now(datetime.UTC),
    )
    await flush_and_refresh(db, engagement)
    return success(engagement_out(engagement).model_dump(by_alias=True, mode="json"))


@router.post("/{engagement_id}/terminate", summary="Terminate engagement")
async def terminate_engagement(
    engagement_id: uuid.UUID,
    auth: CurrentAuth,
    body: TerminateEngagementRequest,
    db: DbSession,
    service: ServiceDep,
    if_match: Annotated[str | None, Header(alias="If-Match")] = None,
):
    require_permission(auth, PermissionCode.NUTRITION_ENGAGEMENT_UPDATE_SELF.value)
    current = await service.get_for_actor(engagement_id, actor_user_id=auth.user.id)
    expected_version = int(if_match.strip('"')) if if_match else current.version

    engagement = await service.terminate_engagement(
        engagement_id,
        actor_user_id=auth.user.id,
        reason=body.reason,
        expected_version=expected_version,
        now=datetime.datetime.now(datetime.UTC),
    )
    await flush_and_refresh(db, engagement)
    return success(engagement_out(engagement).model_dump(by_alias=True, mode="json"))
