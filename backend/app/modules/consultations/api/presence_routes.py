"""Trusted presence callbacks (spec section 13.2) — gated by
`InternalServiceAuth`, not an ordinary user permission (these are called
by the in-app gateway or a validated real-time-provider webhook, never
directly by a participant's own client).
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends

from app.core.envelope import success
from app.modules.consultations.api.deps import InternalServiceAuth, get_presence_service
from app.modules.consultations.application.presence_service import PresenceService
from app.modules.consultations.application.schemas import PresenceJoinedRequest, PresenceLeftRequest

router = APIRouter(prefix="/consultations", tags=["Consultations"])


@router.post("/{consultation_id}/presence/joined", summary="Record participant join")
async def presence_joined(
    consultation_id: uuid.UUID,
    body: PresenceJoinedRequest,
    _auth: InternalServiceAuth,
    service: PresenceService = Depends(get_presence_service),
):
    await service.record_joined(
        consultation_id,
        participant_id=body.participant_id,
        provider_join_event_id=body.provider_event_id,
        occurred_at=body.occurred_at,
        device_class=body.connection.device_class if body.connection else None,
        connection_quality=(body.connection.quality if body.connection and body.connection.quality else "UNKNOWN"),
    )
    return success({})


@router.post("/{consultation_id}/presence/left", summary="Record participant leave")
async def presence_left(
    consultation_id: uuid.UUID,
    body: PresenceLeftRequest,
    _auth: InternalServiceAuth,
    service: PresenceService = Depends(get_presence_service),
):
    await service.record_left(
        consultation_id,
        participant_id=body.participant_id,
        occurred_at=body.occurred_at,
        termination_reason=body.termination_reason,
    )
    return success({})
