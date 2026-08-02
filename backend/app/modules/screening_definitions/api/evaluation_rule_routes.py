"""Evaluation (including emergency) rule authoring (spec section 13)."""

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
    get_evaluation_rule_service,
    get_template_service,
    get_version_service,
)
from app.modules.screening_definitions.application.evaluation_rule_service import EvaluationRuleService
from app.modules.screening_definitions.application.schemas import (
    CreateEvaluationRuleRequest,
    EvaluationRuleOut,
    RuleActionOut,
)
from app.modules.screening_definitions.application.template_service import TemplateService
from app.modules.screening_definitions.application.version_service import VersionService

router = APIRouter(
    prefix="/screening-definitions",
    tags=["Screening Definitions — Evaluation Rules"],
    responses={401: {"model": ErrorEnvelope}, 403: {"model": ErrorEnvelope}},
)


@router.post("/versions/{version_id}/evaluation-rules", summary="Create an evaluation rule")
async def create_evaluation_rule(
    version_id: uuid.UUID,
    body: CreateEvaluationRuleRequest,
    auth: CurrentAuth,
    db: DbSession,
    template_service: Annotated[TemplateService, Depends(get_template_service)],
    version_service: Annotated[VersionService, Depends(get_version_service)],
    service: Annotated[EvaluationRuleService, Depends(get_evaluation_rule_service)],
):
    version = await version_service.get_version(version_id)
    template = await template_service.get_template(version.template_id)
    await require_template_write_access(auth, db, template)

    rule = await service.create_evaluation_rule(
        version_id,
        code=body.code,
        name=body.name,
        priority=body.priority,
        rule_category=body.rule_category,
        stop_processing_on_match=body.stop_processing_on_match,
        conditions=body.conditions.model_dump(),
        actions=[a.model_dump() for a in body.actions],
    )
    await flush_and_refresh(db, rule)
    condition, actions = await service.get_condition_and_actions(rule.id)

    out = EvaluationRuleOut(
        id=rule.id,
        code=rule.code,
        name=rule.name,
        priority=rule.priority,
        rule_category=rule.rule_category,
        stop_processing_on_match=rule.stop_processing_on_match,
        enabled=rule.enabled,
        conditions=condition.condition_expression if condition else {},
        actions=[RuleActionOut.model_validate(a, from_attributes=True) for a in actions],
    )
    return success(out.model_dump(by_alias=True, mode="json"))
