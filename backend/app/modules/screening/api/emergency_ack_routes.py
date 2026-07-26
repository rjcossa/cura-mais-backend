"""Emergency acknowledgement API (spec section 10 —
`EmergencyAcknowledgementController`).
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Request

from app.core.envelope import ErrorEnvelope, success
from app.core.exceptions import PermissionDeniedError
from app.modules.identity.domain.enums import PermissionCode
from app.modules.screening.api.deps import (
    CurrentAuth,
    DbSession,
    flush_and_refresh,
    get_emergency_acknowledgement_service,
)
from app.modules.screening.application.emergency_acknowledgement_service import (
    EmergencyAcknowledgementService,
)
from app.modules.screening.application.schemas import (
    EmergencyAcknowledgementOut,
    EmergencyAcknowledgementRequest,
)

router = APIRouter(
    prefix="/screenings/results",
    tags=["Screening — Emergency Acknowledgement"],
    responses={401: {"model": ErrorEnvelope}, 403: {"model": ErrorEnvelope}},
)


def _require(auth: CurrentAuth, code: str) -> None:
    if code not in auth.claims.permissions:
        raise PermissionDeniedError()


@router.post("/{evaluation_id}/emergency-acknowledgements", summary="Acknowledge an emergency screening result")
async def acknowledge_emergency(
    evaluation_id: uuid.UUID,
    body: EmergencyAcknowledgementRequest,
    request: Request,
    auth: CurrentAuth,
    db: DbSession,
    service: Annotated[EmergencyAcknowledgementService, Depends(get_emergency_acknowledgement_service)],
):
    _require(auth, PermissionCode.SCREENING_EMERGENCY_ACKNOWLEDGE_SELF.value)
    ack, evaluation = await service.acknowledge(
        evaluation_id,
        auth.user.id,
        acknowledged=body.acknowledged,
        selected_action=body.selected_action,
        displayed_emergency_contact_code=body.displayed_emergency_contact_code,
        ip_address=request.client.host if request.client else None,
        user_agent=request.headers.get("user-agent"),
    )
    await flush_and_refresh(db, ack)
    out = EmergencyAcknowledgementOut(
        id=ack.id,
        evaluation_id=ack.evaluation_id,
        guidance_code=ack.guidance_code,
        guidance_version=ack.guidance_version,
        acknowledged_at=ack.acknowledged_at,
        booking_eligibility=evaluation.booking_eligibility if evaluation else "UNDETERMINED",
    )
    return success(out.model_dump(by_alias=True, mode="json"))
