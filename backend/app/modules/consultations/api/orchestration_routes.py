"""Prescription/referral/emergency-escalation endpoints (spec section 19)."""

from __future__ import annotations

import datetime
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Request
from fastapi.responses import JSONResponse

from app.core.envelope import success
from app.core.exceptions import PermissionDeniedError
from app.core.idempotency import get_idempotent_response, save_idempotent_response
from app.modules.consultations.api.deps import (
    CurrentAuth,
    CurrentProviderId,
    DbSession,
    get_outcome_orchestration_service,
)
from app.modules.consultations.application.outcome_orchestration_service import OutcomeOrchestrationService
from app.modules.consultations.application.schemas import (
    EmergencyEscalationOut,
    EmergencyEscalationRequest,
    PrescriptionRequestIn,
    PrescriptionRequestOut,
    ReferralRequestIn,
    ReferralRequestOut,
)

router = APIRouter(prefix="/provider/consultations", tags=["Consultations"])

IdempotencyKeyHeader = Annotated[str | None, Header(alias="Idempotency-Key")]


async def _cached(db: DbSession, scope: str, idempotency_key: str | None, raw_body: bytes):
    if not idempotency_key:
        return None
    stored = await get_idempotent_response(db, scope, idempotency_key, raw_body)
    if stored is None:
        return None
    return JSONResponse(status_code=stored.status, content=stored.body)


async def _remember(db: DbSession, scope: str, idempotency_key: str | None, raw_body: bytes, body_out: dict) -> None:
    if idempotency_key:
        await save_idempotent_response(db, scope, idempotency_key, raw_body, 200, body_out)


@router.post("/{consultation_id}/prescription-requests", summary="Request prescription creation")
async def request_prescription(
    consultation_id: uuid.UUID,
    body: PrescriptionRequestIn,
    provider_id: CurrentProviderId,
    auth: CurrentAuth,
    db: DbSession,
    request: Request,
    service: OutcomeOrchestrationService = Depends(get_outcome_orchestration_service),
    idempotency_key: IdempotencyKeyHeader = None,
):
    if "CONSULTATION_PRESCRIPTION_REQUEST" not in auth.claims.permissions:
        raise PermissionDeniedError()
    raw_body = await request.body()
    if (cached := await _cached(db, "consultations.prescription-requests", idempotency_key, raw_body)) is not None:
        return cached

    result = await service.request_prescription(
        consultation_id,
        provider_id=provider_id,
        medication_lines=[line.model_dump(mode="json") for line in body.medication_lines],
        clinical_justification=body.clinical_justification,
        idempotency_reference=idempotency_key or str(uuid.uuid4()),
    )
    body_out = success(
        PrescriptionRequestOut(prescription_id=result.prescription_id, status=result.status).model_dump(
            by_alias=True, mode="json"
        )
    )
    await _remember(db, "consultations.prescription-requests", idempotency_key, raw_body, body_out)
    return body_out


@router.post("/{consultation_id}/referral-requests", summary="Request referral creation")
async def request_referral(
    consultation_id: uuid.UUID,
    body: ReferralRequestIn,
    provider_id: CurrentProviderId,
    auth: CurrentAuth,
    db: DbSession,
    request: Request,
    service: OutcomeOrchestrationService = Depends(get_outcome_orchestration_service),
    idempotency_key: IdempotencyKeyHeader = None,
):
    if "CONSULTATION_REFERRAL_REQUEST" not in auth.claims.permissions:
        raise PermissionDeniedError()
    raw_body = await request.body()
    if (cached := await _cached(db, "consultations.referral-requests", idempotency_key, raw_body)) is not None:
        return cached

    result = await service.request_referral(
        consultation_id,
        provider_id=provider_id,
        target_speciality=body.target_speciality,
        urgency=body.urgency,
        reason=body.reason,
        idempotency_reference=idempotency_key or str(uuid.uuid4()),
    )
    body_out = success(
        ReferralRequestOut(referral_id=result.referral_id, status=result.status).model_dump(by_alias=True, mode="json")
    )
    await _remember(db, "consultations.referral-requests", idempotency_key, raw_body, body_out)
    return body_out


@router.post("/{consultation_id}/emergency-escalations", summary="Record emergency escalation")
async def escalate_emergency(
    consultation_id: uuid.UUID,
    body: EmergencyEscalationRequest,
    provider_id: CurrentProviderId,
    auth: CurrentAuth,
    db: DbSession,
    request: Request,
    service: OutcomeOrchestrationService = Depends(get_outcome_orchestration_service),
    idempotency_key: IdempotencyKeyHeader = None,
):
    if "CONSULTATION_EMERGENCY_ESCALATE" not in auth.claims.permissions:
        raise PermissionDeniedError()
    raw_body = await request.body()
    if (cached := await _cached(db, "consultations.emergency-escalations", idempotency_key, raw_body)) is not None:
        return cached

    incident = await service.escalate_emergency(
        consultation_id,
        provider_id=provider_id,
        actor_user_id=auth.user.id,
        reason_code=body.reason_code,
        severity=body.severity,
        comments=body.comments,
        now=datetime.datetime.now(datetime.UTC),
    )
    body_out = success(
        EmergencyEscalationOut(
            incident_id=incident.id,
            consultation_id=incident.consultation_id,
            category=incident.category,
            severity=incident.severity,
            raised_at=incident.raised_at,
        ).model_dump(by_alias=True, mode="json")
    )
    await _remember(db, "consultations.emergency-escalations", idempotency_key, raw_body, body_out)
    return body_out
