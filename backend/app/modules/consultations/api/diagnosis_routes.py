"""Diagnosis endpoints (spec section 17.1-17.2)."""

from __future__ import annotations

import datetime
import uuid

from fastapi import APIRouter, Depends

from app.core.envelope import success
from app.core.exceptions import PermissionDeniedError
from app.modules.consultations.api.deps import CurrentAuth, CurrentProviderId, get_diagnosis_service
from app.modules.consultations.application.diagnosis_service import DiagnosisService
from app.modules.consultations.application.schemas import (
    AddDiagnosisRequest,
    DiagnosisOut,
    UpdateDiagnosisRequest,
)

router = APIRouter(prefix="/provider/consultations", tags=["Consultations"])


def _to_out(d) -> dict:
    return DiagnosisOut(
        id=d.id,
        diagnosis_type=d.diagnosis_type,
        coding_system=d.coding_system,
        code=d.code,
        display=d.display,
        clinical_text=d.clinical_text,
        rank=d.rank,
        patient_visible=d.patient_visible,
        status=d.status,
        version=d.version,
    ).model_dump(by_alias=True, mode="json")


@router.post("/{consultation_id}/diagnoses", summary="Add diagnosis")
async def add_diagnosis(
    consultation_id: uuid.UUID,
    body: AddDiagnosisRequest,
    provider_id: CurrentProviderId,
    auth: CurrentAuth,
    service: DiagnosisService = Depends(get_diagnosis_service),
):
    if "CONSULTATION_DIAGNOSIS_MANAGE_ASSIGNED" not in auth.claims.permissions:
        raise PermissionDeniedError()
    diagnosis = await service.add(
        consultation_id,
        provider_id=provider_id,
        diagnosis_type=body.diagnosis_type,
        coding_system=body.coding_system,
        coding_system_version=body.coding_system_version,
        code=body.code,
        display=body.display,
        clinical_text=body.clinical_text,
        rank=body.rank,
        patient_visible=body.patient_visible,
        now=datetime.datetime.now(datetime.UTC),
    )
    return success(_to_out(diagnosis))


@router.get("/{consultation_id}/diagnoses", summary="List diagnoses and correction state")
async def list_diagnoses(
    consultation_id: uuid.UUID,
    auth: CurrentAuth,
    provider_id: CurrentProviderId,
    service: DiagnosisService = Depends(get_diagnosis_service),
):
    if "CONSULTATION_DIAGNOSIS_MANAGE_ASSIGNED" not in auth.claims.permissions:
        raise PermissionDeniedError()
    diagnoses = await service.list_for_consultation(consultation_id)
    return success([_to_out(d) for d in diagnoses])


@router.patch("/{consultation_id}/diagnoses/{diagnosis_id}", summary="Update/retract diagnosis before signature")
async def update_diagnosis(
    consultation_id: uuid.UUID,
    diagnosis_id: uuid.UUID,
    body: UpdateDiagnosisRequest,
    provider_id: CurrentProviderId,
    auth: CurrentAuth,
    service: DiagnosisService = Depends(get_diagnosis_service),
):
    if "CONSULTATION_DIAGNOSIS_MANAGE_ASSIGNED" not in auth.claims.permissions:
        raise PermissionDeniedError()

    if body.status == "RETRACTED":
        diagnosis = await service.retract(
            consultation_id,
            diagnosis_id,
            provider_id=provider_id,
            reason=body.retraction_reason or "Retracted by provider.",
            now=datetime.datetime.now(datetime.UTC),
        )
    else:
        diagnosis = await service.update(
            consultation_id,
            diagnosis_id,
            provider_id=provider_id,
            expected_version=body.expected_version,
            fields={
                "diagnosis_type": body.diagnosis_type,
                "code": body.code,
                "display": body.display,
                "clinical_text": body.clinical_text,
                "rank": body.rank,
                "patient_visible": body.patient_visible,
            },
        )
    return success(_to_out(diagnosis))
