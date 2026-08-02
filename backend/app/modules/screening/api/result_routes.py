"""Patient-facing screening result API (spec section 9 — `ScreeningResultController`).

`GET /screenings/results/by-snapshot/{snapshotId}` replaces the spec's
"by-session" alternative — Agent 2 (assignment/session management)
doesn't exist in this codebase (spec section 3.3 excludes it from this
agent), so the closest concept Agent 3 actually has is the response
snapshot ID itself.
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends

from app.core.envelope import ErrorEnvelope, success
from app.core.exceptions import PermissionDeniedError
from app.modules.identity.domain.enums import PermissionCode
from app.modules.screening.api.deps import CurrentAuth, get_query_service
from app.modules.screening.application.query_service import ScreeningQueryService, build_patient_result
from app.modules.screening.application.schemas import PatientScreeningResultOut

router = APIRouter(
    prefix="/screenings/results",
    tags=["Screening — Results"],
    responses={401: {"model": ErrorEnvelope}, 403: {"model": ErrorEnvelope}},
)


def _require(auth: CurrentAuth, code: str) -> None:
    if code not in auth.claims.permissions:
        raise PermissionDeniedError()


@router.get("/by-snapshot/{snapshot_id}", summary="Get the current screening result for a response snapshot")
async def get_result_by_snapshot(
    snapshot_id: uuid.UUID,
    auth: CurrentAuth,
    service: Annotated[ScreeningQueryService, Depends(get_query_service)],
):
    _require(auth, PermissionCode.SCREENING_RESULT_READ_SELF.value)
    evaluation, recommendations = await service.get_patient_facing_result_by_snapshot(snapshot_id, auth.user.id)
    out = PatientScreeningResultOut(**build_patient_result(evaluation, recommendations))
    return success(out.model_dump(by_alias=True, mode="json"))


@router.get("/{evaluation_id}", summary="Get a screening result by evaluation ID")
async def get_result(
    evaluation_id: uuid.UUID,
    auth: CurrentAuth,
    service: Annotated[ScreeningQueryService, Depends(get_query_service)],
):
    _require(auth, PermissionCode.SCREENING_RESULT_READ_SELF.value)
    evaluation, recommendations = await service.get_patient_facing_result(evaluation_id, auth.user.id)
    out = PatientScreeningResultOut(**build_patient_result(evaluation, recommendations))
    return success(out.model_dump(by_alias=True, mode="json"))
