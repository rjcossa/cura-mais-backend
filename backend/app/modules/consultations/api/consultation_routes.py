"""Consultation retrieval endpoints (spec section 9)."""

from __future__ import annotations

import datetime
import math
import uuid

from fastapi import APIRouter, Depends, Query

from app.core.envelope import success
from app.core.exceptions import PermissionDeniedError
from app.modules.consultations.api.deps import (
    CurrentAuth,
    DbSession,
    _providers_adapter,
    get_consultation_query_service,
)
from app.modules.consultations.application.query_service import ConsultationQueryService
from app.modules.consultations.application.schemas import (
    ConsultationOut,
    ConsultationPatientRefOut,
    ConsultationProviderRefOut,
    ConsultationSummaryOut,
    PagedConsultationsOut,
)
from app.modules.consultations.domain.exceptions import ConsultationError
from app.modules.consultations.domain.models import Consultation

router = APIRouter(prefix="/consultations", tags=["Consultations"])


async def _resolve_relationship(consultation: Consultation, auth: CurrentAuth, db: DbSession) -> str:
    """Returns "PATIENT" or "PROVIDER" for the caller's relationship to this
    consultation, or raises `CONSULTATION_NOT_FOUND` to conceal existence
    (spec 29.4) if neither applies.
    """
    if consultation.patient_id == auth.user.id and "CONSULTATION_READ_SELF" in auth.claims.permissions:
        return "PATIENT"
    provider_summary = await _providers_adapter(db).get_provider_by_user_id(auth.user.id)
    if (
        provider_summary is not None
        and provider_summary.id == consultation.provider_id
        and "CONSULTATION_READ_ASSIGNED" in auth.claims.permissions
    ):
        return "PROVIDER"
    raise ConsultationError.for_code("CONSULTATION_NOT_FOUND")


async def _to_out(
    consultation: Consultation, query: ConsultationQueryService, *, now: datetime.datetime
) -> ConsultationOut:
    return ConsultationOut(
        id=consultation.id,
        consultation_number=consultation.consultation_number,
        appointment_id=consultation.appointment_id,
        status=consultation.status,
        documentation_status=consultation.documentation_status,
        provisioning_status=consultation.provisioning_status,
        delivery_mode=consultation.delivery_mode,
        scheduled_start_at=consultation.scheduled_start_at,
        scheduled_end_at=consultation.scheduled_end_at,
        join_window_opens_at=consultation.join_window_opens_at,
        join_window_closes_at=consultation.join_window_closes_at,
        provider=ConsultationProviderRefOut(
            id=consultation.provider_id, display_name=(consultation.provider_snapshot or {}).get("displayName")
        ),
        patient=ConsultationPatientRefOut(
            id=consultation.patient_id, display_name=(consultation.patient_snapshot or {}).get("displayName")
        ),
        consent_state=consultation.consent_state,
        join_eligible=query.compute_join_eligible(consultation, now=now),
        required_actions=await query.compute_required_actions(consultation),
        recording_status="DISABLED",
        emergency_escalation=consultation.emergency_escalation,
        version=consultation.version,
    )


def _to_summary(consultation: Consultation) -> ConsultationSummaryOut:
    return ConsultationSummaryOut(
        id=consultation.id,
        consultation_number=consultation.consultation_number,
        status=consultation.status,
        provider_id=consultation.provider_id,
        patient_id=consultation.patient_id,
        scheduled_start_at=consultation.scheduled_start_at,
        scheduled_end_at=consultation.scheduled_end_at,
        delivery_mode=consultation.delivery_mode,
    )


@router.get("/me", summary="List current user's consultations")
async def list_my_consultations(
    auth: CurrentAuth,
    db: DbSession,
    query: ConsultationQueryService = Depends(get_consultation_query_service),
    role: str = Query("PATIENT"),
    status: str | None = Query(None),
    date_from: datetime.date | None = Query(None, alias="dateFrom"),
    date_to: datetime.date | None = Query(None, alias="dateTo"),
    provider_id: uuid.UUID | None = Query(None, alias="providerId"),
    page: int = Query(0, ge=0),
    size: int = Query(20, ge=1, le=100),
):
    status_list = [s.strip() for s in status.split(",")] if status else None
    date_from_dt = datetime.datetime.combine(date_from, datetime.time.min, tzinfo=datetime.UTC) if date_from else None
    date_to_dt = datetime.datetime.combine(date_to, datetime.time.max, tzinfo=datetime.UTC) if date_to else None

    if role.upper() == "PROVIDER":
        if "CONSULTATION_READ_ASSIGNED" not in auth.claims.permissions:
            raise PermissionDeniedError()
        provider_summary = await _providers_adapter(db).get_provider_by_user_id(auth.user.id)
        if provider_summary is None:
            rows, total = [], 0
        else:
            rows, total = await query.list_for_provider(
                provider_summary.id,
                status=status_list,
                date_from=date_from_dt,
                date_to=date_to_dt,
                page=page,
                size=size,
            )
    else:
        if "CONSULTATION_READ_SELF" not in auth.claims.permissions:
            raise PermissionDeniedError()
        rows, total = await query.list_for_patient(
            auth.user.id,
            status=status_list,
            date_from=date_from_dt,
            date_to=date_to_dt,
            provider_id=provider_id,
            page=page,
            size=size,
        )

    return success(
        PagedConsultationsOut(
            content=[_to_summary(c) for c in rows],
            page=page,
            size=size,
            total_elements=total,
            total_pages=math.ceil(total / size) if size else 0,
        ).model_dump(by_alias=True, mode="json")
    )


@router.get("/{consultation_id}", summary="Get authorised consultation view")
async def get_consultation(
    consultation_id: uuid.UUID,
    auth: CurrentAuth,
    db: DbSession,
    query: ConsultationQueryService = Depends(get_consultation_query_service),
):
    consultation = await query.require(consultation_id)
    await _resolve_relationship(consultation, auth, db)
    out = await _to_out(consultation, query, now=datetime.datetime.now(datetime.UTC))
    return success(out.model_dump(by_alias=True, mode="json"))


appointment_router = APIRouter(prefix="/appointments", tags=["Consultations"])


@appointment_router.get("/{appointment_id}/consultation", summary="Resolve consultation by appointment")
async def get_consultation_by_appointment(
    appointment_id: uuid.UUID,
    auth: CurrentAuth,
    db: DbSession,
    query: ConsultationQueryService = Depends(get_consultation_query_service),
):
    consultation = await query.require_by_appointment(appointment_id)
    await _resolve_relationship(consultation, auth, db)
    out = await _to_out(consultation, query, now=datetime.datetime.now(datetime.UTC))
    return success(out.model_dump(by_alias=True, mode="json"))
