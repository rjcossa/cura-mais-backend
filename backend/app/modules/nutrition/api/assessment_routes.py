"""Assessment and fact APIs (Nutrition spec 12.1-12.5)."""

from __future__ import annotations

import datetime
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Header

from app.core.envelope import ErrorEnvelope, success
from app.modules.identity.api.deps import CurrentAuth
from app.modules.identity.domain.enums import PermissionCode
from app.modules.nutrition.api.deps import DbSession, flush_and_refresh, get_assessment_service, require_permission
from app.modules.nutrition.api.dto import assessment_out, fact_out
from app.modules.nutrition.application.assessment_service import NutritionAssessmentService
from app.modules.nutrition.application.schemas import (
    AssessmentDetailOut,
    CompleteAssessmentRequest,
    CreateAssessmentRequest,
    UpsertFactRequest,
)

router = APIRouter(tags=["Nutrition — Assessments"], responses={401: {"model": ErrorEnvelope}})

ServiceDep = Annotated[NutritionAssessmentService, Depends(get_assessment_service)]


@router.post("/nutrition/engagements/{engagement_id}/assessments", summary="Create assessment")
async def create_assessment(
    engagement_id: uuid.UUID, auth: CurrentAuth, body: CreateAssessmentRequest, db: DbSession, service: ServiceDep
):
    require_permission(auth, PermissionCode.NUTRITION_ASSESSMENT_MANAGE_SELF.value)
    assessment = await service.create_assessment(
        engagement_id,
        actor_user_id=auth.user.id,
        assessment_type=body.assessment_type,
        screening_response_id=body.screening_response_id,
        consultation_id=body.consultation_id,
        now=datetime.datetime.now(datetime.UTC),
    )
    await db.flush()
    return success(assessment_out(assessment).model_dump(by_alias=True, mode="json"))


@router.get("/nutrition/assessments/{assessment_id}", summary="Get assessment")
async def get_assessment(assessment_id: uuid.UUID, auth: CurrentAuth, service: ServiceDep):
    require_permission(auth, PermissionCode.NUTRITION_ASSESSMENT_MANAGE_SELF.value)
    assessment, facts = await service.get_for_actor(assessment_id, actor_user_id=auth.user.id)
    out = AssessmentDetailOut(**assessment_out(assessment).model_dump(), facts=[fact_out(f) for f in facts])
    return success(out.model_dump(by_alias=True, mode="json"))


@router.put("/nutrition/assessments/{assessment_id}/facts/{fact_code}", summary="Add or update draft fact")
async def upsert_fact(
    assessment_id: uuid.UUID,
    fact_code: str,
    auth: CurrentAuth,
    body: UpsertFactRequest,
    db: DbSession,
    service: ServiceDep,
):
    require_permission(auth, PermissionCode.NUTRITION_ASSESSMENT_MANAGE_SELF.value)
    fact = await service.upsert_fact(
        assessment_id,
        actor_user_id=auth.user.id,
        category=body.category,
        code=fact_code,
        value=body.value,
        value_type=body.value_type,
        unit_code=body.unit_code,
        source_type=body.source_type,
        source_reference=body.source_reference,
        verification_status=body.verification_status,
        safety_critical=body.safety_critical,
    )
    await db.flush()
    return success(fact_out(fact).model_dump(by_alias=True, mode="json"))


@router.get("/nutrition/assessments/{assessment_id}/facts", summary="List assessment facts")
async def list_facts(assessment_id: uuid.UUID, auth: CurrentAuth, service: ServiceDep):
    require_permission(auth, PermissionCode.NUTRITION_ASSESSMENT_MANAGE_SELF.value)
    _, facts = await service.get_for_actor(assessment_id, actor_user_id=auth.user.id)
    return success({"items": [fact_out(f).model_dump(by_alias=True, mode="json") for f in facts]})


@router.post("/nutrition/assessments/{assessment_id}/complete", summary="Complete assessment")
async def complete_assessment(
    assessment_id: uuid.UUID,
    auth: CurrentAuth,
    body: CompleteAssessmentRequest,
    db: DbSession,
    service: ServiceDep,
    if_match: Annotated[str | None, Header(alias="If-Match")] = None,
):
    require_permission(auth, PermissionCode.NUTRITION_ASSESSMENT_MANAGE_SELF.value)
    current, _ = await service.get_for_actor(assessment_id, actor_user_id=auth.user.id)
    expected_version = int(if_match.strip('"')) if if_match else current.version

    assessment = await service.complete_assessment(
        assessment_id,
        actor_user_id=auth.user.id,
        professional_summary=body.professional_summary,
        attestation_accepted=body.attestation_accepted,
        expected_version=expected_version,
        now=datetime.datetime.now(datetime.UTC),
    )
    await flush_and_refresh(db, assessment)
    return success(assessment_out(assessment).model_dump(by_alias=True, mode="json"))
