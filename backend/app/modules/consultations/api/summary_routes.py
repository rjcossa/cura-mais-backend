"""Patient-visible consultation summary (spec section 16.6)."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends

from app.core.envelope import success
from app.core.exceptions import PermissionDeniedError
from app.modules.consultations.api.deps import CurrentAuth, get_summary_service
from app.modules.consultations.application.schemas import PatientSummaryOut
from app.modules.consultations.application.summary_service import SummaryService

router = APIRouter(prefix="/consultations", tags=["Consultations"])


@router.get("/{consultation_id}/summary", summary="Read patient-visible signed summary")
async def get_patient_summary(
    consultation_id: uuid.UUID,
    auth: CurrentAuth,
    service: SummaryService = Depends(get_summary_service),
):
    if "CONSULTATION_SUMMARY_READ_SELF" not in auth.claims.permissions:
        raise PermissionDeniedError()
    data = await service.get_for_patient(consultation_id, auth.user.id)
    out = PatientSummaryOut(
        consultation_id=uuid.UUID(data["consultationId"]),
        signed_at=data["signedAt"],
        patient_instructions=data["patientInstructions"],
        follow_up=data["followUp"],
        diagnoses=data["diagnoses"],
        disposition=data["disposition"],
        follow_up_recommended=data["followUpRecommended"],
        follow_up_target_date=data["followUpTargetDate"],
        prescription_id=uuid.UUID(data["prescriptionId"]) if data["prescriptionId"] else None,
        referral_id=uuid.UUID(data["referralId"]) if data["referralId"] else None,
    )
    return success(out.model_dump(by_alias=True, mode="json"))
