"""Visibility (conditional branching) rule authoring (spec section 11)."""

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
    get_template_service,
    get_version_service,
    get_visibility_rule_service,
)
from app.modules.screening_definitions.application.schemas import AddVisibilityRuleRequest, VisibilityRuleOut
from app.modules.screening_definitions.application.template_service import TemplateService
from app.modules.screening_definitions.application.version_service import VersionService
from app.modules.screening_definitions.application.visibility_rule_service import VisibilityRuleService

router = APIRouter(
    prefix="/screening-definitions",
    tags=["Screening Definitions — Visibility Rules"],
    responses={401: {"model": ErrorEnvelope}, 403: {"model": ErrorEnvelope}},
)


@router.post("/versions/{version_id}/visibility-rules", summary="Add a visibility rule to a version")
async def add_visibility_rule(
    version_id: uuid.UUID,
    body: AddVisibilityRuleRequest,
    auth: CurrentAuth,
    db: DbSession,
    template_service: Annotated[TemplateService, Depends(get_template_service)],
    version_service: Annotated[VersionService, Depends(get_version_service)],
    service: Annotated[VisibilityRuleService, Depends(get_visibility_rule_service)],
):
    version = await version_service.get_version(version_id)
    template = await template_service.get_template(version.template_id)
    await require_template_write_access(auth, db, template)

    rule = await service.add_visibility_rule(
        version_id, target_type=body.target_type, target_id=body.target_id, expression=body.expression.model_dump()
    )
    await flush_and_refresh(db, rule)
    return success(VisibilityRuleOut.model_validate(rule, from_attributes=True).model_dump(by_alias=True, mode="json"))
