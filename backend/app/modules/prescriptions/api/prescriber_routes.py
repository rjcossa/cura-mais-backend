"""Prescriber-facing prescription endpoints (spec section 11)."""

from __future__ import annotations

import datetime
import math
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Query, Request
from fastapi.responses import JSONResponse

from app.core.envelope import success
from app.core.exceptions import PermissionDeniedError
from app.core.idempotency import get_idempotent_response, save_idempotent_response
from app.modules.identity.api.deps import CurrentAuth
from app.modules.prescriptions.api.deps import (
    CurrentProviderId,
    DbSession,
    flush_and_refresh,
    get_draft_service,
    get_issuance_service,
    get_lifecycle_service,
    get_query_service,
    get_validation_service,
)
from app.modules.prescriptions.application.draft_service import DraftService
from app.modules.prescriptions.application.issuance_service import IssuanceService
from app.modules.prescriptions.application.lifecycle_service import LifecycleService
from app.modules.prescriptions.application.query_service import PrescriptionQueryService
from app.modules.prescriptions.application.schemas import (
    AcknowledgeFindingRequest,
    AddPrescriptionItemRequest,
    AmendPrescriptionOut,
    AmendPrescriptionRequest,
    CancelPrescriptionRequest,
    CreatePrescriptionDraftRequest,
    DispensedItemSummaryOut,
    IssuePrescriptionOut,
    IssuePrescriptionRequest,
    LineageEntryOut,
    PagedPrescriptionsOut,
    PrescriptionCreatedOut,
    PrescriptionItemOut,
    PrescriptionLineageOut,
    PrescriptionOut,
    PrescriptionSummaryOut,
    RenewPrescriptionRequest,
    SafetyAcknowledgementOut,
    UpdatePrescriptionDraftRequest,
    UpdatePrescriptionItemRequest,
    ValidateDraftRequest,
    ValidationFindingOut,
    ValidationRunOut,
)
from app.modules.prescriptions.application.validation_service import ValidationService
from app.modules.prescriptions.domain.exceptions import PrescriptionError
from app.modules.prescriptions.domain.models import Prescription, PrescriptionItem

router = APIRouter(prefix="/prescriptions", tags=["Prescriptions — Prescriber"])


def _require(auth: CurrentAuth, code: str) -> None:
    if code not in auth.claims.permissions:
        raise PermissionDeniedError()


def _item_out(item: PrescriptionItem) -> dict:
    return PrescriptionItemOut(
        id=item.id,
        sequence_number=item.sequence_number,
        medication_catalogue_item_id=item.medication_catalogue_item_id,
        medication_snapshot=item.medication_snapshot,
        route_code=item.route_code,
        dose_value=float(item.dose_value) if item.dose_value is not None else None,
        dose_unit_code=item.dose_unit_code,
        frequency_code=item.frequency_code,
        frequency_text=item.frequency_text,
        timing_instructions=item.timing_instructions,
        duration_days=item.duration_days,
        start_date=item.start_date,
        end_date=item.end_date,
        authorised_quantity=float(item.authorised_quantity),
        quantity_unit_code=item.quantity_unit_code,
        authorised_fills=item.authorised_fills,
        minimum_refill_interval_days=item.minimum_refill_interval_days,
        as_needed=item.as_needed,
        maximum_daily_dose=float(item.maximum_daily_dose) if item.maximum_daily_dose is not None else None,
        maximum_daily_dose_unit_code=item.maximum_daily_dose_unit_code,
        substitution_allowed=item.substitution_allowed,
        patient_directions=item.patient_directions,
        pharmacist_instructions=item.pharmacist_instructions,
        item_status=item.item_status,
        version=item.version,
    ).model_dump(by_alias=True, mode="json")


async def _prescription_out(prescription: Prescription, query: PrescriptionQueryService) -> dict:
    items = await query.get_items(prescription.id)
    out = PrescriptionOut(
        id=prescription.id,
        prescription_number=prescription.prescription_number,
        root_prescription_id=prescription.root_prescription_id,
        supersedes_prescription_id=prescription.supersedes_prescription_id,
        patient_id=prescription.patient_id,
        dependant_id=prescription.dependant_id,
        prescriber_provider_id=prescription.prescriber_provider_id,
        consultation_id=prescription.consultation_id,
        encounter_id=prescription.encounter_id,
        appointment_id=prescription.appointment_id,
        jurisdiction_country_code=prescription.jurisdiction_country_code,
        prescription_type=prescription.prescription_type,
        intent=prescription.intent,
        clinical_status=prescription.clinical_status,
        fulfilment_status=prescription.fulfilment_status,
        valid_from=prescription.valid_from,
        expires_at=prescription.expires_at,
        issued_at=prescription.issued_at,
        clinical_indication_code=prescription.clinical_indication_code,
        clinical_indication_text=prescription.clinical_indication_text,
        notes_to_pharmacist=prescription.notes_to_pharmacist,
        verification_code_masked=prescription.verification_code_masked,
        items=[],
        version=prescription.version,
        created_at=prescription.created_at,
        updated_at=prescription.updated_at,
    ).model_dump(by_alias=True, mode="json")
    out["items"] = [_item_out(i) for i in items]
    return out


def _summary_out(p: Prescription) -> dict:
    return PrescriptionSummaryOut(
        id=p.id,
        prescription_number=p.prescription_number,
        clinical_status=p.clinical_status,
        fulfilment_status=p.fulfilment_status,
        patient_id=p.patient_id,
        prescriber_provider_id=p.prescriber_provider_id,
        created_at=p.created_at,
        issued_at=p.issued_at,
    ).model_dump(by_alias=True, mode="json")


@router.post("", summary="Create a prescription draft")
async def create_draft(
    request: Request,
    body: CreatePrescriptionDraftRequest,
    auth: CurrentAuth,
    db: DbSession,
    service: Annotated[DraftService, Depends(get_draft_service)],
    query: Annotated[PrescriptionQueryService, Depends(get_query_service)],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
):
    _require(auth, "PRESCRIPTION_CREATE_SELF")
    raw_body = await request.body()
    if idempotency_key:
        cached = await get_idempotent_response(db, "prescriptions.create_draft", idempotency_key, raw_body)
        if cached is not None:
            return JSONResponse(status_code=cached.status, content=cached.body)

    prescription = await service.create_draft(
        actor_user_id=auth.user.id,
        patient_id=body.patient_id,
        dependant_id=body.dependant_id,
        consultation_id=body.consultation_id,
        encounter_id=body.encounter_id,
        appointment_id=body.appointment_id,
        prescription_type=body.prescription_type,
        intent=body.intent,
        jurisdiction_country_code=body.jurisdiction_country_code,
        now=datetime.datetime.now(datetime.UTC),
    )
    await flush_and_refresh(db, prescription)
    out = success(
        PrescriptionCreatedOut(
            id=prescription.id,
            status=prescription.clinical_status,
            fulfilment_status=prescription.fulfilment_status,
            version=prescription.version,
            created_at=prescription.created_at,
        ).model_dump(by_alias=True, mode="json")
    )
    if idempotency_key:
        await save_idempotent_response(db, "prescriptions.create_draft", idempotency_key, raw_body, 200, out)
    return out


@router.get("/provider/me", summary="List prescriber's prescriptions")
async def list_my_prescriptions(
    auth: CurrentAuth,
    provider_id: CurrentProviderId,
    query: Annotated[PrescriptionQueryService, Depends(get_query_service)],
    status: str | None = None,
    page: Annotated[int, Query(ge=0)] = 0,
    size: Annotated[int, Query(ge=1, le=100)] = 20,
):
    _require(auth, "PRESCRIPTION_READ_SELF")
    status_list = [s.strip() for s in status.split(",")] if status else None
    rows, total = await query.list_for_provider(provider_id, status=status_list, page=page, size=size)
    out = PagedPrescriptionsOut(
        content=[_summary_out(p) for p in rows],
        page=page,
        size=size,
        total_elements=total,
        total_pages=math.ceil(total / size) if size else 0,
    )
    return success(out.model_dump(by_alias=True, mode="json"))


@router.get("/{prescription_id}", summary="Get a prescription")
async def get_prescription(
    prescription_id: uuid.UUID,
    auth: CurrentAuth,
    provider_id: CurrentProviderId,
    query: Annotated[PrescriptionQueryService, Depends(get_query_service)],
):
    _require(auth, "PRESCRIPTION_READ_SELF")
    prescription = await query.require(prescription_id)
    if prescription.prescriber_provider_id != provider_id:
        raise PrescriptionError.for_code("PRESCRIPTION_NOT_FOUND")
    return success(await _prescription_out(prescription, query))


@router.get("/{prescription_id}/lineage", summary="Get prescription lineage")
async def get_lineage(
    prescription_id: uuid.UUID,
    auth: CurrentAuth,
    provider_id: CurrentProviderId,
    query: Annotated[PrescriptionQueryService, Depends(get_query_service)],
):
    _require(auth, "PRESCRIPTION_READ_SELF")
    prescription = await query.require(prescription_id)
    if prescription.prescriber_provider_id != provider_id:
        raise PrescriptionError.for_code("PRESCRIPTION_NOT_FOUND")
    lineage = await query.get_lineage(prescription_id)
    out = PrescriptionLineageOut(
        root_prescription_id=prescription.root_prescription_id,
        versions=[
            LineageEntryOut(
                id=p.id,
                prescription_number=p.prescription_number,
                clinical_status=p.clinical_status,
                created_at=p.created_at,
                issued_at=p.issued_at,
            )
            for p in lineage
        ],
    )
    return success(out.model_dump(by_alias=True, mode="json"))


@router.patch("/{prescription_id}", summary="Update draft header")
async def update_draft(
    prescription_id: uuid.UUID,
    body: UpdatePrescriptionDraftRequest,
    auth: CurrentAuth,
    provider_id: CurrentProviderId,
    db: DbSession,
    service: Annotated[DraftService, Depends(get_draft_service)],
    query: Annotated[PrescriptionQueryService, Depends(get_query_service)],
):
    _require(auth, "PRESCRIPTION_UPDATE_DRAFT_SELF")
    prescription = await service.update_header(
        prescription_id,
        provider_id=provider_id,
        actor_user_id=auth.user.id,
        expected_version=body.version,
        valid_from=body.valid_from,
        expires_at=body.expires_at,
        clinical_indication_code=body.clinical_indication_code,
        clinical_indication_text=body.clinical_indication_text,
        notes_to_pharmacist=body.notes_to_pharmacist,
        now=datetime.datetime.now(datetime.UTC),
    )
    await flush_and_refresh(db, prescription)
    return success(await _prescription_out(prescription, query))


@router.post("/{prescription_id}/items", summary="Add prescription item")
async def add_item(
    prescription_id: uuid.UUID,
    body: AddPrescriptionItemRequest,
    auth: CurrentAuth,
    provider_id: CurrentProviderId,
    db: DbSession,
    service: Annotated[DraftService, Depends(get_draft_service)],
    query: Annotated[PrescriptionQueryService, Depends(get_query_service)],
):
    _require(auth, "PRESCRIPTION_UPDATE_DRAFT_SELF")
    item = await service.add_item(
        prescription_id,
        provider_id=provider_id,
        actor_user_id=auth.user.id,
        expected_version=body.version,
        medication_catalogue_item_id=body.medication_catalogue_item_id,
        route_code=body.route_code,
        dose_value=body.dose_value,
        dose_unit_code=body.dose_unit_code,
        frequency_code=body.frequency_code,
        frequency_text=body.frequency_text,
        timing_instructions=body.timing_instructions,
        duration_days=body.duration_days,
        start_date=body.start_date,
        authorised_quantity=body.authorised_quantity,
        quantity_unit_code=body.quantity_unit_code,
        authorised_fills=body.authorised_fills,
        minimum_refill_interval_days=body.minimum_refill_interval_days,
        as_needed=body.as_needed,
        maximum_daily_dose=body.maximum_daily_dose,
        maximum_daily_dose_unit_code=body.maximum_daily_dose_unit_code,
        substitution_allowed=body.substitution_allowed,
        patient_directions=body.patient_directions,
        pharmacist_instructions=body.pharmacist_instructions,
        now=datetime.datetime.now(datetime.UTC),
    )
    await flush_and_refresh(db, item)
    prescription = await query.require(prescription_id)
    return success({"item": _item_out(item), "prescriptionVersion": prescription.version})


@router.patch("/{prescription_id}/items/{item_id}", summary="Update prescription item")
async def update_item(
    prescription_id: uuid.UUID,
    item_id: uuid.UUID,
    body: UpdatePrescriptionItemRequest,
    auth: CurrentAuth,
    provider_id: CurrentProviderId,
    db: DbSession,
    service: Annotated[DraftService, Depends(get_draft_service)],
    query: Annotated[PrescriptionQueryService, Depends(get_query_service)],
):
    _require(auth, "PRESCRIPTION_UPDATE_DRAFT_SELF")
    updates = {k: v for k, v in body.model_dump(exclude={"version"}).items() if v is not None}
    item = await service.update_item(
        prescription_id,
        item_id,
        provider_id=provider_id,
        actor_user_id=auth.user.id,
        expected_version=body.version,
        updates=updates,
        now=datetime.datetime.now(datetime.UTC),
    )
    await flush_and_refresh(db, item)
    prescription = await query.require(prescription_id)
    return success({"item": _item_out(item), "prescriptionVersion": prescription.version})


@router.delete("/{prescription_id}/items/{item_id}", summary="Remove prescription item")
async def remove_item(
    prescription_id: uuid.UUID,
    item_id: uuid.UUID,
    auth: CurrentAuth,
    provider_id: CurrentProviderId,
    db: DbSession,
    service: Annotated[DraftService, Depends(get_draft_service)],
    version: int = 0,
):
    _require(auth, "PRESCRIPTION_UPDATE_DRAFT_SELF")
    await service.remove_item(
        prescription_id,
        item_id,
        provider_id=provider_id,
        actor_user_id=auth.user.id,
        expected_version=version,
        now=datetime.datetime.now(datetime.UTC),
    )
    return success({"removed": True})


@router.post("/{prescription_id}/validate", summary="Validate draft")
async def validate_draft(
    prescription_id: uuid.UUID,
    body: ValidateDraftRequest,
    auth: CurrentAuth,
    provider_id: CurrentProviderId,
    db: DbSession,
    service: Annotated[ValidationService, Depends(get_validation_service)],
):
    _require(auth, "PRESCRIPTION_VALIDATE_SELF")
    run, findings = await service.validate(
        prescription_id,
        provider_id=provider_id,
        actor_user_id=auth.user.id,
        validation_scope=body.validation_scope,
        expected_version=body.expected_version,
        now=datetime.datetime.now(datetime.UTC),
    )
    await db.flush()
    out = ValidationRunOut(
        validation_run_id=run.id,
        result=run.result,
        prescription_version=run.prescription_version,
        valid_until=run.valid_until,
        findings=[
            ValidationFindingOut(
                id=f.id,
                category=f.category,
                severity=f.severity,
                code=f.finding_code,
                message=f.message,
                item_ids=[f.prescription_item_id] if f.prescription_item_id else [],
                override_allowed=f.override_allowed,
                acknowledgement_allowed=f.acknowledgement_allowed,
            )
            for f in findings
        ],
    )
    return success(out.model_dump(by_alias=True, mode="json"))


@router.post(
    "/{prescription_id}/validation-findings/{finding_id}/acknowledge", summary="Acknowledge or override finding"
)
async def acknowledge_finding(
    prescription_id: uuid.UUID,
    finding_id: uuid.UUID,
    body: AcknowledgeFindingRequest,
    auth: CurrentAuth,
    provider_id: CurrentProviderId,
    db: DbSession,
    service: Annotated[ValidationService, Depends(get_validation_service)],
):
    permission = (
        "PRESCRIPTION_SAFETY_OVERRIDE_SELF" if body.action == "OVERRIDDEN" else "PRESCRIPTION_SAFETY_ACKNOWLEDGE_SELF"
    )
    _require(auth, permission)
    ack = await service.acknowledge_finding(
        prescription_id,
        finding_id,
        provider_id=provider_id,
        actor_user_id=auth.user.id,
        action=body.action,
        reason_code=body.reason_code,
        clinical_rationale=body.clinical_rationale,
        expected_prescription_version=body.prescription_version,
        mfa_verified=auth.claims.mfa_verified,
        now=datetime.datetime.now(datetime.UTC),
    )
    await flush_and_refresh(db, ack)
    out = SafetyAcknowledgementOut(
        id=ack.id, finding_id=ack.finding_id, action=ack.action, reason_code=ack.reason_code, created_at=ack.created_at
    )
    return success(out.model_dump(by_alias=True, mode="json"))


@router.post("/{prescription_id}/issue", summary="Issue prescription")
async def issue_prescription(
    request: Request,
    prescription_id: uuid.UUID,
    body: IssuePrescriptionRequest,
    auth: CurrentAuth,
    provider_id: CurrentProviderId,
    db: DbSession,
    service: Annotated[IssuanceService, Depends(get_issuance_service)],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
):
    _require(auth, "PRESCRIPTION_ISSUE_SELF")
    raw_body = await request.body()
    if idempotency_key:
        cached = await get_idempotent_response(db, "prescriptions.issue", idempotency_key, raw_body)
        if cached is not None:
            return JSONResponse(status_code=cached.status, content=cached.body)

    prescription, verification_code = await service.issue(
        prescription_id,
        provider_id=provider_id,
        actor_user_id=auth.user.id,
        expected_version=body.expected_version,
        confirm_patient_identity=body.confirm_patient_identity,
        confirm_clinical_accuracy=body.confirm_clinical_accuracy,
        mfa_verified=auth.claims.mfa_verified,
        now=datetime.datetime.now(datetime.UTC),
    )
    await flush_and_refresh(db, prescription)
    out = success(
        IssuePrescriptionOut(
            id=prescription.id,
            prescription_number=prescription.prescription_number,
            status=prescription.clinical_status,
            fulfilment_status=prescription.fulfilment_status,
            issued_at=prescription.issued_at,
            expires_at=prescription.expires_at,
            verification_code=verification_code,
            document_status="PROCESSING",
        ).model_dump(by_alias=True, mode="json")
    )
    if idempotency_key:
        await save_idempotent_response(db, "prescriptions.issue", idempotency_key, raw_body, 200, out)
    return out


@router.post("/{prescription_id}/amend", summary="Amend prescription")
async def amend_prescription(
    prescription_id: uuid.UUID,
    body: AmendPrescriptionRequest,
    auth: CurrentAuth,
    provider_id: CurrentProviderId,
    db: DbSession,
    service: Annotated[LifecycleService, Depends(get_lifecycle_service)],
):
    _require(auth, "PRESCRIPTION_AMEND_SELF")
    new_prescription, dispensed_summary = await service.amend(
        prescription_id,
        provider_id=provider_id,
        actor_user_id=auth.user.id,
        reason_code=body.reason_code,
        clinical_rationale=body.clinical_rationale,
        copy_unfulfilled_items=body.copy_unfulfilled_items,
        now=datetime.datetime.now(datetime.UTC),
    )
    await flush_and_refresh(db, new_prescription)
    out = AmendPrescriptionOut(
        id=new_prescription.id,
        status=new_prescription.clinical_status,
        version=new_prescription.version,
        prior_dispensed_items=[
            DispensedItemSummaryOut(
                prescription_item_id=d.prescription_item_id,
                dispensed_quantity=d.dispensed_quantity,
                quantity_unit_code=d.quantity_unit_code,
            )
            for d in dispensed_summary
        ],
    )
    return success(out.model_dump(by_alias=True, mode="json"))


@router.post("/{prescription_id}/renew", summary="Renew prescription")
async def renew_prescription(
    prescription_id: uuid.UUID,
    body: RenewPrescriptionRequest,
    auth: CurrentAuth,
    provider_id: CurrentProviderId,
    db: DbSession,
    service: Annotated[LifecycleService, Depends(get_lifecycle_service)],
):
    _require(auth, "PRESCRIPTION_RENEW_SELF")
    new_prescription = await service.renew(
        prescription_id,
        provider_id=provider_id,
        actor_user_id=auth.user.id,
        consultation_id=body.consultation_id,
        encounter_id=body.encounter_id,
        reason_code=body.reason_code,
        now=datetime.datetime.now(datetime.UTC),
    )
    await flush_and_refresh(db, new_prescription)
    return success(
        PrescriptionCreatedOut(
            id=new_prescription.id,
            status=new_prescription.clinical_status,
            fulfilment_status=new_prescription.fulfilment_status,
            version=new_prescription.version,
            created_at=new_prescription.created_at,
        ).model_dump(by_alias=True, mode="json")
    )


@router.post("/{prescription_id}/cancel", summary="Cancel prescription")
async def cancel_prescription(
    prescription_id: uuid.UUID,
    body: CancelPrescriptionRequest,
    auth: CurrentAuth,
    provider_id: CurrentProviderId,
    db: DbSession,
    service: Annotated[LifecycleService, Depends(get_lifecycle_service)],
    query: Annotated[PrescriptionQueryService, Depends(get_query_service)],
):
    _require(auth, "PRESCRIPTION_CANCEL_SELF")
    prescription = await service.cancel(
        prescription_id,
        provider_id=provider_id,
        actor_user_id=auth.user.id,
        reason_code=body.reason_code,
        clinical_rationale=body.clinical_rationale,
        expected_version=body.expected_version,
        now=datetime.datetime.now(datetime.UTC),
    )
    await flush_and_refresh(db, prescription)
    return success(await _prescription_out(prescription, query))
