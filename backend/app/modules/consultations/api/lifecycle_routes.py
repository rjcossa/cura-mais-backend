"""Encounter lifecycle endpoints (spec section 14). Start/pause/resume/
complete are all in spec 7.6's Idempotency-Key list, using the same shared
helper (`app.core.idempotency`) Identity/Appointments already use — safe
here (unlike join-access) since the cached response is just the ordinary
lifecycle projection, not a raw credential.
"""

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
    get_lifecycle_service,
)
from app.modules.consultations.application.lifecycle_service import LifecycleService
from app.modules.consultations.application.schemas import (
    CompleteConsultationRequest,
    ConsultationLifecycleOut,
    PauseConsultationRequest,
    ResumeConsultationRequest,
    StartConsultationRequest,
)

router = APIRouter(prefix="/provider/consultations", tags=["Consultations"])

IdempotencyKeyHeader = Annotated[str | None, Header(alias="Idempotency-Key")]


def _to_out(consultation) -> dict:
    return ConsultationLifecycleOut(
        id=consultation.id,
        status=consultation.status,
        documentation_status=consultation.documentation_status,
        actual_start_at=consultation.actual_start_at,
        actual_end_at=consultation.actual_end_at,
        version=consultation.version,
    ).model_dump(by_alias=True, mode="json")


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


@router.post("/{consultation_id}/start", summary="Start encounter")
async def start_consultation(
    consultation_id: uuid.UUID,
    body: StartConsultationRequest,
    provider_id: CurrentProviderId,
    auth: CurrentAuth,
    db: DbSession,
    request: Request,
    service: LifecycleService = Depends(get_lifecycle_service),
    idempotency_key: IdempotencyKeyHeader = None,
):
    if "CONSULTATION_START_ASSIGNED" not in auth.claims.permissions:
        raise PermissionDeniedError()
    raw_body = await request.body()
    if (cached := await _cached(db, "consultations.start", idempotency_key, raw_body)) is not None:
        return cached

    consultation = await service.start(
        consultation_id,
        provider_id=provider_id,
        expected_version=body.expected_version,
        now=datetime.datetime.now(datetime.UTC),
    )
    body_out = success(_to_out(consultation))
    await _remember(db, "consultations.start", idempotency_key, raw_body, body_out)
    return body_out


@router.post("/{consultation_id}/pause", summary="Pause encounter")
async def pause_consultation(
    consultation_id: uuid.UUID,
    body: PauseConsultationRequest,
    provider_id: CurrentProviderId,
    auth: CurrentAuth,
    db: DbSession,
    request: Request,
    service: LifecycleService = Depends(get_lifecycle_service),
    idempotency_key: IdempotencyKeyHeader = None,
):
    if "CONSULTATION_COMPLETE_ASSIGNED" not in auth.claims.permissions:
        raise PermissionDeniedError()
    raw_body = await request.body()
    if (cached := await _cached(db, "consultations.pause", idempotency_key, raw_body)) is not None:
        return cached

    consultation = await service.pause(
        consultation_id,
        provider_id=provider_id,
        reason_code=body.reason_code,
        comments=body.comments,
        expected_version=body.expected_version,
        now=datetime.datetime.now(datetime.UTC),
    )
    body_out = success(_to_out(consultation))
    await _remember(db, "consultations.pause", idempotency_key, raw_body, body_out)
    return body_out


@router.post("/{consultation_id}/resume", summary="Resume encounter")
async def resume_consultation(
    consultation_id: uuid.UUID,
    body: ResumeConsultationRequest,
    provider_id: CurrentProviderId,
    auth: CurrentAuth,
    db: DbSession,
    request: Request,
    service: LifecycleService = Depends(get_lifecycle_service),
    idempotency_key: IdempotencyKeyHeader = None,
):
    if "CONSULTATION_COMPLETE_ASSIGNED" not in auth.claims.permissions:
        raise PermissionDeniedError()
    raw_body = await request.body()
    if (cached := await _cached(db, "consultations.resume", idempotency_key, raw_body)) is not None:
        return cached

    consultation = await service.resume(
        consultation_id,
        provider_id=provider_id,
        expected_version=body.expected_version,
        now=datetime.datetime.now(datetime.UTC),
    )
    body_out = success(_to_out(consultation))
    await _remember(db, "consultations.resume", idempotency_key, raw_body, body_out)
    return body_out


@router.post("/{consultation_id}/complete", summary="End operational encounter and capture outcome")
async def complete_consultation(
    consultation_id: uuid.UUID,
    body: CompleteConsultationRequest,
    provider_id: CurrentProviderId,
    auth: CurrentAuth,
    db: DbSession,
    request: Request,
    service: LifecycleService = Depends(get_lifecycle_service),
    idempotency_key: IdempotencyKeyHeader = None,
):
    if "CONSULTATION_COMPLETE_ASSIGNED" not in auth.claims.permissions:
        raise PermissionDeniedError()
    raw_body = await request.body()
    if (cached := await _cached(db, "consultations.complete", idempotency_key, raw_body)) is not None:
        return cached

    follow_up = body.follow_up
    consultation = await service.complete(
        consultation_id,
        provider_id=provider_id,
        expected_version=body.expected_version,
        disposition=body.disposition,
        follow_up_recommended=follow_up.recommended if follow_up else False,
        follow_up_target_date=follow_up.target_date if follow_up else None,
        recommended_service_id=follow_up.recommended_service_id if follow_up else None,
        patient_instructions=body.patient_instructions,
        prescription_requested=body.prescription_requested,
        referral_requested=body.referral_requested,
        tests_requested=body.tests_requested,
        emergency_escalation=body.emergency_escalation,
        now=datetime.datetime.now(datetime.UTC),
    )
    body_out = success(_to_out(consultation))
    await _remember(db, "consultations.complete", idempotency_key, raw_body, body_out)
    return body_out
