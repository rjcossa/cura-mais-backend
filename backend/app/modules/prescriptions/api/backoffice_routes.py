"""Back-office prescription endpoints (spec section 24)."""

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
    get_backoffice_service,
    get_fulfilment_query_service,
    get_query_service,
)
from app.modules.prescriptions.api.dto import fulfilment_history_out
from app.modules.prescriptions.application.backoffice_service import BackOfficeService
from app.modules.prescriptions.application.fulfilment_query_service import FulfilmentQueryService
from app.modules.prescriptions.application.query_service import PrescriptionQueryService
from app.modules.prescriptions.application.schemas import (
    BackOfficePrescriptionSummaryOut,
    BlockDispensingRequest,
    PagedPrescriptionsOut,
    UnblockDispensingRequest,
    VerifyIntegrityOut,
    VoidPrescriptionRequest,
)

router = APIRouter(prefix="/back-office/prescriptions", tags=["Prescriptions — Back Office"])


def _require(auth: CurrentAuth, code: str) -> None:
    if code not in auth.claims.permissions:
        raise PermissionDeniedError()


def _mask_patient_id(patient_id: uuid.UUID) -> str:
    return f"{str(patient_id)[:8]}…"


@router.get("", summary="Search prescriptions")
async def search_prescriptions(
    auth: CurrentAuth,
    query: Annotated[PrescriptionQueryService, Depends(get_query_service)],
    prescription_number: str | None = None,
    patient_id: uuid.UUID | None = None,
    prescriber_provider_id: uuid.UUID | None = None,
    status: str | None = None,
    fulfilment_status: str | None = None,
    page: Annotated[int, Query(ge=0)] = 0,
    size: Annotated[int, Query(ge=1, le=100)] = 20,
):
    _require(auth, "PRESCRIPTION_SEARCH")
    rows, total = await query.search(
        prescription_number=prescription_number,
        patient_id=patient_id,
        prescriber_provider_id=prescriber_provider_id,
        status=status,
        fulfilment_status=fulfilment_status,
        page=page,
        size=size,
    )
    content = [
        BackOfficePrescriptionSummaryOut(
            id=p.id,
            prescription_number=p.prescription_number,
            clinical_status=p.clinical_status,
            fulfilment_status=p.fulfilment_status,
            patient_id_masked=_mask_patient_id(p.patient_id),
            prescriber_provider_id=p.prescriber_provider_id,
            created_at=p.created_at,
            issued_at=p.issued_at,
        ).model_dump(by_alias=True, mode="json")
        for p in rows
    ]
    out = PagedPrescriptionsOut(
        content=content, page=page, size=size, total_elements=total, total_pages=math.ceil(total / size) if size else 0
    )
    return success(out.model_dump(by_alias=True, mode="json"))


@router.get("/{prescription_id}", summary="Get restricted prescription detail")
async def get_detail(
    prescription_id: uuid.UUID,
    auth: CurrentAuth,
    query: Annotated[PrescriptionQueryService, Depends(get_query_service)],
):
    _require(auth, "PRESCRIPTION_READ_RESTRICTED")
    prescription = await query.require(prescription_id)
    out = BackOfficePrescriptionSummaryOut(
        id=prescription.id,
        prescription_number=prescription.prescription_number,
        clinical_status=prescription.clinical_status,
        fulfilment_status=prescription.fulfilment_status,
        patient_id_masked=_mask_patient_id(prescription.patient_id),
        prescriber_provider_id=prescription.prescriber_provider_id,
        created_at=prescription.created_at,
        issued_at=prescription.issued_at,
    )
    return success(out.model_dump(by_alias=True, mode="json"))


@router.get("/{prescription_id}/fulfilments", summary="Get prescription fulfilment history")
async def get_fulfilment_history(
    prescription_id: uuid.UUID,
    auth: CurrentAuth,
    service: Annotated[FulfilmentQueryService, Depends(get_fulfilment_query_service)],
):
    # Unscoped by pharmacy, unlike the pharmacy-facing view: investigating a
    # dispensing dispute is exactly the case where every pharmacy's activity
    # on one prescription has to be visible in one place.
    _require(auth, "PRESCRIPTION_READ_RESTRICTED")
    history = await service.get_history(prescription_id)
    return success(fulfilment_history_out(history))


@router.post("/{prescription_id}/block-dispensing", summary="Block dispensing")
async def block_dispensing(
    prescription_id: uuid.UUID,
    body: BlockDispensingRequest,
    auth: CurrentAuth,
    db: DbSession,
    service: Annotated[BackOfficeService, Depends(get_backoffice_service)],
):
    _require(auth, "PRESCRIPTION_DISPENSING_BLOCK")
    prescription = await service.block_dispensing(
        prescription_id,
        reason_code=body.reason_code,
        comments=body.comments,
        actor_user_id=auth.user.id,
        now=datetime.datetime.now(datetime.UTC),
    )
    await flush_and_refresh(db, prescription)
    return success({"id": str(prescription.id), "fulfilmentStatus": prescription.fulfilment_status})


@router.post("/{prescription_id}/unblock-dispensing", summary="Unblock dispensing")
async def unblock_dispensing(
    prescription_id: uuid.UUID,
    body: UnblockDispensingRequest,
    auth: CurrentAuth,
    db: DbSession,
    service: Annotated[BackOfficeService, Depends(get_backoffice_service)],
):
    _require(auth, "PRESCRIPTION_DISPENSING_UNBLOCK")
    prescription = await service.unblock_dispensing(
        prescription_id,
        reason_code=body.reason_code,
        comments=body.comments,
        actor_user_id=auth.user.id,
        now=datetime.datetime.now(datetime.UTC),
    )
    await flush_and_refresh(db, prescription)
    return success({"id": str(prescription.id), "fulfilmentStatus": prescription.fulfilment_status})


@router.post("/{prescription_id}/void", summary="Void prescription")
async def void_prescription(
    prescription_id: uuid.UUID,
    body: VoidPrescriptionRequest,
    auth: CurrentAuth,
    db: DbSession,
    service: Annotated[BackOfficeService, Depends(get_backoffice_service)],
):
    _require(auth, "PRESCRIPTION_VOID")
    prescription = await service.void(
        prescription_id,
        reason_code=body.reason_code,
        comments=body.comments,
        expected_version=body.expected_version,
        actor_user_id=auth.user.id,
        now=datetime.datetime.now(datetime.UTC),
    )
    await flush_and_refresh(db, prescription)
    return success({"id": str(prescription.id), "clinicalStatus": prescription.clinical_status})


@router.post("/{prescription_id}/verify-integrity", summary="Verify integrity")
async def verify_integrity(
    prescription_id: uuid.UUID,
    auth: CurrentAuth,
    service: Annotated[BackOfficeService, Depends(get_backoffice_service)],
):
    _require(auth, "PRESCRIPTION_AUDIT_READ")
    report = await service.verify_integrity(prescription_id)
    out = VerifyIntegrityOut(
        prescription_id=report.prescription_id,
        canonical_hash_match=report.canonical_hash_match,
        signature_valid=report.signature_valid,
        key_status=report.key_status,
    )
    return success(out.model_dump(by_alias=True, mode="json"))
