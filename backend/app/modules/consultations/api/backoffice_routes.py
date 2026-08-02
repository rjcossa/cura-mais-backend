"""Back-office operational endpoints (spec section 21). Forced termination
is part of the encounter-lifecycle state machine (spec 14.5); search,
operational detail, and provisioning retry are this module's own spec-21
projections — all deliberately exclude clinical content (notes, diagnoses,
messages, recordings, attachments), which spec 21.1/21.2 reserve for a
separate, purpose-bound elevated clinical-access permission this router
does not grant.
"""

from __future__ import annotations

import datetime
import math
import uuid

from fastapi import APIRouter, Depends, Query

from app.core.envelope import success
from app.core.exceptions import PermissionDeniedError
from app.modules.consultations.api.deps import (
    CurrentAuth,
    MfaVerifiedAuth,
    get_consultation_query_service,
    get_lifecycle_service,
    get_provisioning_service,
)
from app.modules.consultations.application.lifecycle_service import LifecycleService
from app.modules.consultations.application.provisioning_service import ProvisioningService
from app.modules.consultations.application.query_service import ConsultationQueryService
from app.modules.consultations.application.schemas import (
    ConsultationBackOfficeOut,
    ConsultationLifecycleOut,
    ConsultationOperationalDetailOut,
    IncidentSummaryOut,
    PagedConsultationsBackOfficeOut,
    StatusHistoryEntryOut,
    TerminateConsultationRequest,
)
from app.modules.consultations.domain.models import Consultation

router = APIRouter(prefix="/back-office/consultations", tags=["Consultations — Back Office"])


def _mask_patient_id(patient_id: uuid.UUID) -> str:
    return f"{str(patient_id)[:8]}…"


def _to_backoffice_out(consultation: Consultation) -> ConsultationBackOfficeOut:
    return ConsultationBackOfficeOut(
        id=consultation.id,
        consultation_number=consultation.consultation_number,
        appointment_id=consultation.appointment_id,
        provider_id=consultation.provider_id,
        patient_id_masked=_mask_patient_id(consultation.patient_id),
        status=consultation.status,
        provisioning_status=consultation.provisioning_status,
        documentation_status=consultation.documentation_status,
        delivery_mode=consultation.delivery_mode,
        scheduled_start_at=consultation.scheduled_start_at,
        scheduled_end_at=consultation.scheduled_end_at,
        failure_code=consultation.failure_code,
        cancellation_reason_code=consultation.cancellation_reason_code,
    )


@router.get("", summary="Search consultation operational metadata")
async def search_consultations(
    auth: CurrentAuth,
    query: ConsultationQueryService = Depends(get_consultation_query_service),
    consultation_number: str | None = Query(None, alias="consultationNumber"),
    appointment_id: uuid.UUID | None = Query(None, alias="appointmentId"),
    provider_id: uuid.UUID | None = Query(None, alias="providerId"),
    patient_id: uuid.UUID | None = Query(None, alias="patientId"),
    status: str | None = Query(None),
    provisioning_status: str | None = Query(None, alias="provisioningStatus"),
    delivery_mode: str | None = Query(None, alias="deliveryMode"),
    date_from: datetime.date | None = Query(None, alias="dateFrom"),
    date_to: datetime.date | None = Query(None, alias="dateTo"),
    page: int = Query(0, ge=0),
    size: int = Query(20, ge=1, le=100),
):
    if "CONSULTATION_SEARCH" not in auth.claims.permissions:
        raise PermissionDeniedError()

    date_from_dt = datetime.datetime.combine(date_from, datetime.time.min, tzinfo=datetime.UTC) if date_from else None
    date_to_dt = datetime.datetime.combine(date_to, datetime.time.max, tzinfo=datetime.UTC) if date_to else None

    rows, total = await query.search(
        consultation_number=consultation_number,
        appointment_id=appointment_id,
        provider_id=provider_id,
        patient_id=patient_id,
        status=status,
        provisioning_status=provisioning_status,
        delivery_mode=delivery_mode,
        date_from=date_from_dt,
        date_to=date_to_dt,
        page=page,
        size=size,
    )
    return success(
        PagedConsultationsBackOfficeOut(
            content=[_to_backoffice_out(c) for c in rows],
            page=page,
            size=size,
            total_elements=total,
            total_pages=math.ceil(total / size) if size else 0,
        ).model_dump(by_alias=True, mode="json")
    )


@router.get("/{consultation_id}", summary="Get minimum necessary operational detail")
async def get_operational_detail(
    consultation_id: uuid.UUID,
    auth: CurrentAuth,
    query: ConsultationQueryService = Depends(get_consultation_query_service),
):
    if "CONSULTATION_OPERATIONAL_READ" not in auth.claims.permissions:
        raise PermissionDeniedError()

    consultation, status_history, incidents = await query.get_operational_detail(consultation_id)
    out = ConsultationOperationalDetailOut(
        id=consultation.id,
        consultation_number=consultation.consultation_number,
        appointment_id=consultation.appointment_id,
        provider_id=consultation.provider_id,
        patient_id_masked=_mask_patient_id(consultation.patient_id),
        status=consultation.status,
        provisioning_status=consultation.provisioning_status,
        documentation_status=consultation.documentation_status,
        consent_state=consultation.consent_state,
        delivery_mode=consultation.delivery_mode,
        scheduled_start_at=consultation.scheduled_start_at,
        scheduled_end_at=consultation.scheduled_end_at,
        actual_start_at=consultation.actual_start_at,
        actual_end_at=consultation.actual_end_at,
        failure_code=consultation.failure_code,
        failure_summary=consultation.failure_summary,
        cancellation_reason_code=consultation.cancellation_reason_code,
        emergency_escalation=consultation.emergency_escalation,
        status_history=[
            StatusHistoryEntryOut(
                id=h.id,
                status_dimension=h.status_dimension,
                previous_status=h.previous_status,
                new_status=h.new_status,
                reason_code=h.reason_code,
                comments=h.comments,
                created_at=h.created_at,
            )
            for h in status_history
        ],
        incidents=[
            IncidentSummaryOut(
                id=i.id, category=i.category, severity=i.severity, status=i.status, raised_at=i.raised_at
            )
            for i in incidents
        ],
    )
    return success(out.model_dump(by_alias=True, mode="json"))


@router.post("/{consultation_id}/provisioning/retry", summary="Manually retry communication-session provisioning")
async def retry_provisioning(
    consultation_id: uuid.UUID,
    auth: CurrentAuth,
    service: ProvisioningService = Depends(get_provisioning_service),
):
    if "CONSULTATION_PROVISIONING_RETRY" not in auth.claims.permissions:
        raise PermissionDeniedError()

    consultation = await service.provision(consultation_id, now=datetime.datetime.now(datetime.UTC))
    return success(_to_backoffice_out(consultation).model_dump(by_alias=True, mode="json"))


@router.post("/{consultation_id}/terminate", summary="Incident-based forced termination")
async def terminate_consultation(
    consultation_id: uuid.UUID,
    body: TerminateConsultationRequest,
    auth: MfaVerifiedAuth,
    service: LifecycleService = Depends(get_lifecycle_service),
):
    if "CONSULTATION_FORCE_TERMINATE" not in auth.claims.permissions:
        raise PermissionDeniedError()

    consultation = await service.force_terminate(
        consultation_id,
        actor_user_id=auth.user.id,
        reason_code=body.reason_code,
        comments=body.comments,
        expected_version=body.expected_version,
        now=datetime.datetime.now(datetime.UTC),
    )
    return success(
        ConsultationLifecycleOut(
            id=consultation.id,
            status=consultation.status,
            documentation_status=consultation.documentation_status,
            actual_start_at=consultation.actual_start_at,
            actual_end_at=consultation.actual_end_at,
            version=consultation.version,
        ).model_dump(by_alias=True, mode="json")
    )
