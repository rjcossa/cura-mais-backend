"""Scoring dimension and scoring rule authoring (spec section 12)."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends

from app.core.envelope import ErrorEnvelope, success
from app.modules.screening_definitions.api.access import require_template_write_access
from app.modules.screening_definitions.api.deps import (
    CurrentAuth,
    DbSession,
    flush_and_refresh,
    get_scoring_service,
    get_template_service,
    get_version_service,
)
from app.modules.screening_definitions.application.schemas import (
    AddScoringRuleRequest,
    CreateScoringDimensionRequest,
    ScoringDimensionOut,
    ScoringRuleOut,
)
from app.modules.screening_definitions.application.scoring_service import ScoringService
from app.modules.screening_definitions.application.template_service import TemplateService
from app.modules.screening_definitions.application.version_service import VersionService

router = APIRouter(
    prefix="/screening-definitions",
    tags=["Screening Definitions — Scoring"],
    responses={401: {"model": ErrorEnvelope}, 403: {"model": ErrorEnvelope}},
)


@router.post("/versions/{version_id}/scoring-dimensions", summary="Create a scoring dimension")
async def create_scoring_dimension(
    version_id: uuid.UUID,
    body: CreateScoringDimensionRequest,
    auth: CurrentAuth,
    db: DbSession,
    template_service: Annotated[TemplateService, Depends(get_template_service)],
    version_service: Annotated[VersionService, Depends(get_version_service)],
    service: Annotated[ScoringService, Depends(get_scoring_service)],
):
    version = await version_service.get_version(version_id)
    template = await template_service.get_template(version.template_id)
    await require_template_write_access(auth, db, template)

    dimension = await service.create_dimension(
        version_id,
        code=body.code,
        name=body.name,
        description=body.description,
        minimum_score=body.minimum_score,
        maximum_score=body.maximum_score,
        aggregation_method=body.aggregation_method,
    )
    await flush_and_refresh(db, dimension)
    return success(
        ScoringDimensionOut.model_validate(dimension, from_attributes=True).model_dump(by_alias=True, mode="json")
    )


@router.post("/scoring-dimensions/{dimension_id}/rules", summary="Add a scoring rule to a dimension")
async def add_scoring_rule(
    dimension_id: uuid.UUID,
    body: AddScoringRuleRequest,
    auth: CurrentAuth,
    db: DbSession,
    template_service: Annotated[TemplateService, Depends(get_template_service)],
    version_service: Annotated[VersionService, Depends(get_version_service)],
    service: Annotated[ScoringService, Depends(get_scoring_service)],
):
    dimension = await service.get_dimension(dimension_id)
    version = await version_service.get_version(dimension.version_id)
    template = await template_service.get_template(version.template_id)
    await require_template_write_access(auth, db, template)

    rule = await service.add_scoring_rule(
        dimension_id,
        question_code=body.question_code,
        answer_matcher=body.answer_matcher.model_dump(),
        score=body.score,
    )
    await flush_and_refresh(db, rule)
    return success(ScoringRuleOut.model_validate(rule, from_attributes=True).model_dump(by_alias=True, mode="json"))
