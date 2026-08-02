"""Medication-recall back-office endpoints (handoff §7.8/§11.4).

No real Medication Catalogue module exists to publish a `MedicationRecalled`
event, so a back-office operator triggers recall handling directly here —
see `application.recall_service` for the full rationale and the automatic
dispensing-block/unblock behaviour this drives.
"""

from __future__ import annotations

import datetime
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends

from app.core.envelope import success
from app.core.exceptions import PermissionDeniedError
from app.modules.identity.api.deps import CurrentAuth
from app.modules.prescriptions.api.deps import get_recall_service
from app.modules.prescriptions.application.recall_service import RecallService
from app.modules.prescriptions.application.schemas import (
    ApplyRecallRequest,
    LiftRecallRequest,
    RecallResultOut,
)

router = APIRouter(prefix="/back-office/prescriptions/medication-recalls", tags=["Prescriptions — Back Office"])


def _require(auth: CurrentAuth) -> None:
    if "PRESCRIPTION_MEDICATION_RECALL_MANAGE" not in auth.claims.permissions:
        raise PermissionDeniedError()


@router.post("/{catalogue_item_id}/apply", summary="Apply a medication recall")
async def apply_recall(
    catalogue_item_id: uuid.UUID,
    body: ApplyRecallRequest,
    auth: CurrentAuth,
    service: Annotated[RecallService, Depends(get_recall_service)],
):
    _require(auth)
    result = await service.apply_recall(
        catalogue_item_id,
        reason_code=body.reason_code,
        comments=body.comments,
        actor_user_id=auth.user.id,
        now=datetime.datetime.now(datetime.UTC),
    )
    out = RecallResultOut(
        catalogue_item_id=result.catalogue_item_id,
        affected_prescription_ids=result.affected_prescription_ids,
        skipped_prescription_ids=result.skipped_prescription_ids,
    )
    return success(out.model_dump(by_alias=True, mode="json"))


@router.post("/{catalogue_item_id}/lift", summary="Lift a medication recall")
async def lift_recall(
    catalogue_item_id: uuid.UUID,
    body: LiftRecallRequest,
    auth: CurrentAuth,
    service: Annotated[RecallService, Depends(get_recall_service)],
):
    _require(auth)
    result = await service.lift_recall(
        catalogue_item_id, comments=body.comments, actor_user_id=auth.user.id, now=datetime.datetime.now(datetime.UTC)
    )
    out = RecallResultOut(
        catalogue_item_id=result.catalogue_item_id,
        affected_prescription_ids=result.affected_prescription_ids,
        skipped_prescription_ids=result.skipped_prescription_ids,
    )
    return success(out.model_dump(by_alias=True, mode="json"))
