"""Consent capture, listing, and withdrawal (spec section 10.1-10.2)."""

from __future__ import annotations

import datetime
import uuid

from fastapi import APIRouter, Depends, Request

from app.core.envelope import success
from app.core.exceptions import PermissionDeniedError
from app.modules.consultations.api.deps import CurrentAuth, get_consent_service
from app.modules.consultations.application.consent_service import ConsentService
from app.modules.consultations.application.schemas import (
    CaptureConsentRequest,
    ConsentOut,
    WithdrawConsentRequest,
)

router = APIRouter(prefix="/consultations", tags=["Consultations"])


def _to_out(consent) -> dict:
    return ConsentOut(
        id=consent.id,
        consent_type=consent.consent_type,
        policy_code=consent.policy_code,
        policy_version=consent.policy_version,
        decision=consent.decision,
        capture_method=consent.capture_method,
        decided_at=consent.decided_at,
        withdrawn_at=consent.withdrawn_at,
    ).model_dump(by_alias=True, mode="json")


@router.post("/{consultation_id}/consents", summary="Grant or decline required consent")
async def capture_consent(
    consultation_id: uuid.UUID,
    body: CaptureConsentRequest,
    auth: CurrentAuth,
    request: Request,
    service: ConsentService = Depends(get_consent_service),
):
    if "CONSULTATION_CONSENT_MANAGE_SELF" not in auth.claims.permissions:
        raise PermissionDeniedError()

    consent = await service.capture(
        consultation_id,
        actor_user_id=auth.user.id,
        consent_type=body.consent_type,
        policy_code=body.policy_code,
        policy_version=body.policy_version,
        decision=body.decision,
        capture_method=body.capture_method,
        subject_patient_id=body.subject_patient_id,
        ip_address=request.client.host if request.client else None,
        user_agent=request.headers.get("user-agent"),
        now=datetime.datetime.now(datetime.UTC),
    )
    return success(_to_out(consent))


@router.get("/{consultation_id}/consents", summary="Get relevant consent state")
async def list_consents(
    consultation_id: uuid.UUID,
    auth: CurrentAuth,
    service: ConsentService = Depends(get_consent_service),
):
    if not {"CONSULTATION_CONSENT_MANAGE_SELF", "CONSULTATION_READ_SELF", "CONSULTATION_READ_ASSIGNED"} & set(
        auth.claims.permissions
    ):
        raise PermissionDeniedError()
    consents = await service.list_for_consultation(consultation_id)
    return success([_to_out(c) for c in consents])


@router.post("/{consultation_id}/consents/{consent_id}/withdraw", summary="Withdraw a previously granted consent")
async def withdraw_consent(
    consultation_id: uuid.UUID,
    consent_id: uuid.UUID,
    body: WithdrawConsentRequest,
    auth: CurrentAuth,
    service: ConsentService = Depends(get_consent_service),
):
    if "CONSULTATION_CONSENT_MANAGE_SELF" not in auth.claims.permissions:
        raise PermissionDeniedError()

    consent = await service.withdraw(
        consultation_id,
        consent_id,
        actor_user_id=auth.user.id,
        reason=body.reason,
        now=datetime.datetime.now(datetime.UTC),
    )
    return success(_to_out(consent))
