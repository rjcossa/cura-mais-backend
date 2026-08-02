"""Participant invitation, acceptance, and revocation (spec section 10.3-
10.5)."""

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
    get_participant_service,
)
from app.modules.consultations.application.participant_service import ParticipantService
from app.modules.consultations.application.schemas import (
    InviteParticipantRequest,
    ParticipantOut,
    RevokeParticipantRequest,
)

router = APIRouter(prefix="/consultations", tags=["Consultations"])
provider_router = APIRouter(prefix="/provider/consultations", tags=["Consultations"])


def _to_out(participant) -> dict:
    return ParticipantOut(
        id=participant.id,
        participant_type=participant.participant_type,
        display_name_snapshot=participant.display_name_snapshot,
        invitation_status=participant.invitation_status,
        attendance_status=participant.attendance_status,
        allowed_capabilities=participant.allowed_capabilities or [],
    ).model_dump(by_alias=True)


@provider_router.post(
    "/{consultation_id}/participants/invitations", summary="Invite an interpreter or additional provider"
)
async def invite_participant(
    consultation_id: uuid.UUID,
    body: InviteParticipantRequest,
    provider_id: CurrentProviderId,
    auth: MfaVerifiedAuth,
    service: ParticipantService = Depends(get_participant_service),
):
    if "CONSULTATION_PARTICIPANT_INVITE_ASSIGNED" not in auth.claims.permissions:
        raise PermissionDeniedError()

    participant = await service.invite(
        consultation_id,
        inviter_provider_id=provider_id,
        participant_type=body.participant_type,
        identity_user_id=body.identity_user_id,
        subject_reference_id=body.subject_reference_id,
        allowed_capabilities=body.allowed_capabilities,
        now=datetime.datetime.now(datetime.UTC),
    )
    return success(_to_out(participant))


@router.post(
    "/{consultation_id}/participants/{participant_id}/accept", summary="Accept invitation and applicable policies"
)
async def accept_participant_invitation(
    consultation_id: uuid.UUID,
    participant_id: uuid.UUID,
    auth: CurrentAuth,
    service: ParticipantService = Depends(get_participant_service),
):
    if "CONSULTATION_PARTICIPANT_ACCEPT_SELF" not in auth.claims.permissions:
        raise PermissionDeniedError()

    participant = await service.accept(
        consultation_id, participant_id, actor_user_id=auth.user.id, now=datetime.datetime.now(datetime.UTC)
    )
    return success(_to_out(participant))


@provider_router.post("/{consultation_id}/participants/{participant_id}/revoke", summary="Revoke participant access")
async def revoke_participant(
    consultation_id: uuid.UUID,
    participant_id: uuid.UUID,
    body: RevokeParticipantRequest,
    provider_id: CurrentProviderId,
    auth: CurrentAuth,
    service: ParticipantService = Depends(get_participant_service),
):
    if "CONSULTATION_PARTICIPANT_INVITE_ASSIGNED" not in auth.claims.permissions:
        raise PermissionDeniedError()

    participant = await service.revoke(
        consultation_id,
        participant_id,
        revoker_provider_id=provider_id,
        reason=body.reason,
        now=datetime.datetime.now(datetime.UTC),
    )
    return success(_to_out(participant))
