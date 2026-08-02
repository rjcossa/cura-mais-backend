"""Recording endpoints (spec section 20)."""

from __future__ import annotations

import datetime
import uuid

from fastapi import APIRouter, Depends

from app.core.envelope import success
from app.core.exceptions import PermissionDeniedError
from app.modules.consultations.api.deps import (
    CurrentAuth,
    CurrentProviderId,
    MfaVerifiedAuth,
    get_recording_service,
)
from app.modules.consultations.application.recording_service import RecordingService
from app.modules.consultations.application.schemas import RecordingOut

router = APIRouter(prefix="/consultations", tags=["Consultations"])

_RECORDING_PERMISSION = "CONSULTATION_RECORDING_MANAGE_ASSIGNED"


def _to_out(recording) -> dict:
    return RecordingOut(
        id=recording.id,
        consultation_id=recording.consultation_id,
        status=recording.status,
        started_at=recording.started_at,
        stopped_at=recording.stopped_at,
    ).model_dump(by_alias=True, mode="json")


@router.post("/{consultation_id}/recording/start", summary="Start consented recording")
async def start_recording(
    consultation_id: uuid.UUID,
    provider_id: CurrentProviderId,
    auth: MfaVerifiedAuth,
    service: RecordingService = Depends(get_recording_service),
):
    if _RECORDING_PERMISSION not in auth.claims.permissions:
        raise PermissionDeniedError()

    recording = await service.start(
        consultation_id,
        provider_id=provider_id,
        requested_by_user_id=auth.user.id,
        now=datetime.datetime.now(datetime.UTC),
    )
    return success(_to_out(recording))


@router.post("/{consultation_id}/recording/stop", summary="Stop recording")
async def stop_recording(
    consultation_id: uuid.UUID,
    provider_id: CurrentProviderId,
    auth: CurrentAuth,
    service: RecordingService = Depends(get_recording_service),
):
    if _RECORDING_PERMISSION not in auth.claims.permissions:
        raise PermissionDeniedError()

    recording = await service.stop(consultation_id, provider_id=provider_id, now=datetime.datetime.now(datetime.UTC))
    return success(_to_out(recording))
