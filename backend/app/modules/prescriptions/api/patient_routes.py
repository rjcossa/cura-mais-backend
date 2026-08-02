"""Patient-facing prescription endpoints (spec section 12)."""

from __future__ import annotations

import datetime
import math
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.core.envelope import success
from app.core.exceptions import PermissionDeniedError
from app.modules.identity.api.deps import CurrentAuth
from app.modules.prescriptions.api.deps import (
    DbSession,
    flush_and_refresh,
    get_document_access_service,
    get_fulfilment_query_service,
    get_pharmacy_review_service,
    get_query_service,
)
from app.modules.prescriptions.api.dto import fulfilment_history_out
from app.modules.prescriptions.application.document_access_service import DocumentAccessService
from app.modules.prescriptions.application.fulfilment_query_service import FulfilmentQueryService
from app.modules.prescriptions.application.pharmacy_service import PharmacyReviewService
from app.modules.prescriptions.application.query_service import PrescriptionQueryService
from app.modules.prescriptions.application.schemas import (
    AccessGrantOut,
    DocumentStatusOut,
    GrantAccessOut,
    GrantAccessRequest,
    PagedPrescriptionsOut,
    PatientPrescriptionItemOut,
    PatientPrescriptionOut,
    SubstitutionDecisionRequest,
    SubstitutionOut,
)
from app.modules.prescriptions.domain.exceptions import PrescriptionError
from app.modules.prescriptions.domain.models import Prescription

router = APIRouter(prefix="/patients/me/prescriptions", tags=["Prescriptions — Patient"])


def _require(auth: CurrentAuth, code: str) -> None:
    if code not in auth.claims.permissions:
        raise PermissionDeniedError()


async def _patient_out(prescription: Prescription, query: PrescriptionQueryService, document_available: bool) -> dict:
    items = await query.get_items(prescription.id)
    out = PatientPrescriptionOut(
        id=prescription.id,
        prescription_number=prescription.prescription_number,
        clinical_status=prescription.clinical_status,
        fulfilment_status=prescription.fulfilment_status,
        issued_at=prescription.issued_at,
        expires_at=prescription.expires_at,
        prescriber=prescription.prescriber_snapshot or {},
        items=[
            PatientPrescriptionItemOut(
                id=i.id,
                medication_snapshot=i.medication_snapshot,
                route_code=i.route_code,
                frequency_code=i.frequency_code,
                frequency_text=i.frequency_text,
                duration_days=i.duration_days,
                authorised_quantity=float(i.authorised_quantity),
                quantity_unit_code=i.quantity_unit_code,
                available_quantity=None,
                substitution_allowed=i.substitution_allowed,
                patient_directions=i.patient_directions,
                item_status=i.item_status,
            )
            for i in items
            if i.item_status == "ACTIVE"
        ],
        document_available=document_available,
    )
    return out.model_dump(by_alias=True, mode="json")


@router.get("", summary="List patient's prescriptions")
async def list_my_prescriptions(
    auth: CurrentAuth,
    query: Annotated[PrescriptionQueryService, Depends(get_query_service)],
    status: str | None = None,
    page: Annotated[int, Query(ge=0)] = 0,
    size: Annotated[int, Query(ge=1, le=100)] = 20,
):
    _require(auth, "PRESCRIPTION_READ_SELF")
    status_list = [s.strip() for s in status.split(",")] if status else None
    rows, total = await query.list_for_patient(auth.user.id, status=status_list, page=page, size=size)
    content = [
        {
            "id": str(p.id),
            "prescriptionNumber": p.prescription_number,
            "clinicalStatus": p.clinical_status,
            "fulfilmentStatus": p.fulfilment_status,
            "issuedAt": p.issued_at.isoformat() if p.issued_at else None,
        }
        for p in rows
    ]
    out = PagedPrescriptionsOut(
        content=content, page=page, size=size, total_elements=total, total_pages=math.ceil(total / size) if size else 0
    )
    return success(out.model_dump(by_alias=True, mode="json"))


@router.get("/{prescription_id}", summary="Get patient prescription")
async def get_prescription(
    prescription_id: uuid.UUID,
    auth: CurrentAuth,
    query: Annotated[PrescriptionQueryService, Depends(get_query_service)],
    documents: Annotated[DocumentAccessService, Depends(get_document_access_service)],
):
    _require(auth, "PRESCRIPTION_READ_SELF")
    prescription = await query.require(prescription_id)
    if prescription.patient_id != auth.user.id:
        raise PrescriptionError.for_code("PRESCRIPTION_NOT_FOUND")
    document_available = False
    try:
        document = await documents.get_document_status(prescription_id, patient_id=auth.user.id)
        document_available = document.generation_status == "AVAILABLE"
    except PrescriptionError:
        document_available = False
    return success(await _patient_out(prescription, query, document_available))


@router.get("/{prescription_id}/fulfilments", summary="Get prescription fulfilment history")
async def get_fulfilment_history(
    prescription_id: uuid.UUID,
    auth: CurrentAuth,
    query: Annotated[PrescriptionQueryService, Depends(get_query_service)],
    fulfilments: Annotated[FulfilmentQueryService, Depends(get_fulfilment_query_service)],
):
    _require(auth, "PRESCRIPTION_FULFILMENT_READ_SELF")
    prescription = await query.require(prescription_id)
    if prescription.patient_id != auth.user.id:
        # 404, not 403 — the same non-disclosure the rest of this router
        # uses: another patient's prescription must not be distinguishable
        # from one that does not exist.
        raise PrescriptionError.for_code("PRESCRIPTION_NOT_FOUND")
    history = await fulfilments.get_history(prescription_id)
    return success(fulfilment_history_out(history))


@router.get("/{prescription_id}/document", summary="Get prescription document status")
async def get_document_status(
    prescription_id: uuid.UUID,
    auth: CurrentAuth,
    service: Annotated[DocumentAccessService, Depends(get_document_access_service)],
):
    _require(auth, "PRESCRIPTION_DOCUMENT_READ_SELF")
    document = await service.get_document_status(prescription_id, patient_id=auth.user.id)
    out = DocumentStatusOut(
        document_id=document.document_id,
        generation_status=document.generation_status,
        generated_at=document.generated_at,
    )
    return success(out.model_dump(by_alias=True, mode="json"))


@router.post("/{prescription_id}/access-grants", summary="Grant pharmacy access")
async def grant_access(
    prescription_id: uuid.UUID,
    body: GrantAccessRequest,
    auth: CurrentAuth,
    db: DbSession,
    service: Annotated[DocumentAccessService, Depends(get_document_access_service)],
):
    _require(auth, "PRESCRIPTION_ACCESS_GRANT_SELF")
    grant, raw_token = await service.grant_access(
        prescription_id,
        patient_id=auth.user.id,
        pharmacy_id=body.pharmacy_id,
        pharmacy_branch_id=body.pharmacy_branch_id,
        purpose=body.purpose,
        expires_at=body.expires_at,
        now=datetime.datetime.now(datetime.UTC),
    )
    await flush_and_refresh(db, grant)
    out = GrantAccessOut(id=grant.id, verification_token=raw_token, expires_at=grant.expires_at)
    return success(out.model_dump(by_alias=True, mode="json"))


@router.get("/{prescription_id}/access-grants", summary="List access grants")
async def list_access_grants(
    prescription_id: uuid.UUID,
    auth: CurrentAuth,
    service: Annotated[DocumentAccessService, Depends(get_document_access_service)],
):
    _require(auth, "PRESCRIPTION_ACCESS_GRANT_SELF")
    grants = await service.list_grants(prescription_id, patient_id=auth.user.id)
    out = [
        AccessGrantOut(
            id=g.id,
            pharmacy_id=g.pharmacy_id,
            pharmacy_branch_id=g.pharmacy_branch_id,
            purpose=g.purpose,
            status=g.status,
            expires_at=g.expires_at,
            created_at=g.created_at,
        ).model_dump(by_alias=True, mode="json")
        for g in grants
    ]
    return success(out)


@router.delete("/{prescription_id}/access-grants/{grant_id}", summary="Revoke access grant")
async def revoke_access_grant(
    prescription_id: uuid.UUID,
    grant_id: uuid.UUID,
    auth: CurrentAuth,
    service: Annotated[DocumentAccessService, Depends(get_document_access_service)],
):
    _require(auth, "PRESCRIPTION_ACCESS_REVOKE_SELF")
    await service.revoke_grant(
        prescription_id, grant_id, patient_id=auth.user.id, now=datetime.datetime.now(datetime.UTC)
    )
    return success({"revoked": True})


@router.post("/{prescription_id}/substitutions/{substitution_id}/decision", summary="Respond to substitution request")
async def decide_substitution(
    prescription_id: uuid.UUID,
    substitution_id: uuid.UUID,
    body: SubstitutionDecisionRequest,
    auth: CurrentAuth,
    db: DbSession,
    service: Annotated[PharmacyReviewService, Depends(get_pharmacy_review_service)],
):
    _require(auth, "PRESCRIPTION_SUBSTITUTION_DECIDE_SELF")
    request = await service.patient_decide_substitution(
        substitution_id, patient_user_id=auth.user.id, decision=body.decision, now=datetime.datetime.now(datetime.UTC)
    )
    await flush_and_refresh(db, request)
    out = SubstitutionOut(
        id=request.id,
        prescription_item_id=request.prescription_item_id,
        proposed_medication_snapshot=request.proposed_medication_snapshot,
        reason_code=request.reason_code,
        status=request.status,
        patient_decision=request.patient_decision,
        prescriber_decision=request.prescriber_decision,
    )
    return success(out.model_dump(by_alias=True, mode="json"))
