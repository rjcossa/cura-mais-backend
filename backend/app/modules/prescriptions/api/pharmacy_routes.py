"""Pharmacy-facing prescription endpoints (spec section 13)."""

from __future__ import annotations

import datetime
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Query, Request
from fastapi.responses import JSONResponse

from app.core.envelope import success
from app.core.exceptions import PermissionDeniedError
from app.core.idempotency import get_idempotent_response, save_idempotent_response
from app.modules.identity.api.deps import CurrentAuth
from app.modules.prescriptions.api.deps import (
    DbSession,
    flush_and_refresh,
    get_dispensing_service,
    get_fulfilment_query_service,
    get_pharmacy_review_service,
)
from app.modules.prescriptions.api.dto import fulfilment_history_out
from app.modules.prescriptions.application.dispensing_service import (
    DispensationItemRequest,
    DispenseItemRequest,
    DispensingService,
    ReversalItemRequest,
)
from app.modules.prescriptions.application.fulfilment_query_service import FulfilmentQueryService
from app.modules.prescriptions.application.pharmacy_service import PharmacyReviewService
from app.modules.prescriptions.application.schemas import (
    ApproveReviewRequest,
    ClarificationOut,
    CreateDispenseClaimRequest,
    CreateReviewRequest,
    DispensationOut,
    DispenseClaimOut,
    PrescriberSubstitutionDecisionRequest,
    ProposeSubstitutionRequest,
    RecordDispensationRequest,
    RejectReviewRequest,
    RequestClarificationRequest,
    ResolveClarificationRequest,
    ReverseDispensationRequest,
    ReviewOut,
    SubstitutionOut,
    VerifiedItemOut,
    VerifyPrescriptionOut,
    VerifyPrescriptionRequest,
)

router = APIRouter(prefix="/pharmacy/prescriptions", tags=["Prescriptions — Pharmacy"])


def _require(auth: CurrentAuth, code: str) -> None:
    if code not in auth.claims.permissions:
        raise PermissionDeniedError()


@router.post("/verify", summary="Verify prescription")
async def verify_prescription(
    body: VerifyPrescriptionRequest,
    auth: CurrentAuth,
    service: Annotated[PharmacyReviewService, Depends(get_pharmacy_review_service)],
):
    _require(auth, "PRESCRIPTION_VERIFY")
    result = await service.verify(
        prescription_number=body.prescription_number,
        verification_token=body.verification_token,
        pharmacy_id=body.pharmacy_id,
        pharmacy_branch_id=body.pharmacy_branch_id,
        now=datetime.datetime.now(datetime.UTC),
    )
    out = VerifyPrescriptionOut(
        prescription_id=result.prescription.id,
        signature_valid=result.signature_valid,
        status=result.prescription.clinical_status,
        expires_at=result.prescription.expires_at,
        patient_match_required=result.patient_match_required,
        fulfilment_status=result.prescription.fulfilment_status,
        items=[
            VerifiedItemOut(
                item_id=i.item_id,
                medication=i.medication_snapshot,
                authorised_quantity=i.authorised_quantity,
                available_quantity=i.available_quantity,
                quantity_unit_code=i.quantity_unit_code,
                substitution_allowed=i.substitution_allowed,
            )
            for i in result.items
        ],
    )
    return success(out.model_dump(by_alias=True, mode="json"))


@router.post("/{prescription_id}/reviews", summary="Create pharmacy review")
async def create_review(
    prescription_id: uuid.UUID,
    body: CreateReviewRequest,
    auth: CurrentAuth,
    db: DbSession,
    service: Annotated[PharmacyReviewService, Depends(get_pharmacy_review_service)],
):
    _require(auth, "PRESCRIPTION_PHARMACY_REVIEW")
    review = await service.create_review(
        prescription_id,
        access_grant_id=body.access_grant_id,
        pharmacy_id=body.pharmacy_id,
        pharmacy_branch_id=body.pharmacy_branch_id,
        pharmacist_user_id=auth.user.id,
        patient_identity_confirmed=body.patient_identity_confirmed,
        signature_confirmed=body.signature_confirmed,
        now=datetime.datetime.now(datetime.UTC),
    )
    await flush_and_refresh(db, review)
    out = ReviewOut(
        id=review.id, prescription_id=review.prescription_id, status=review.status, created_at=review.created_at
    )
    return success(out.model_dump(by_alias=True, mode="json"))


@router.post("/{prescription_id}/reviews/{review_id}/approve", summary="Approve pharmacy review")
async def approve_review(
    prescription_id: uuid.UUID,
    review_id: uuid.UUID,
    body: ApproveReviewRequest,
    auth: CurrentAuth,
    db: DbSession,
    service: Annotated[PharmacyReviewService, Depends(get_pharmacy_review_service)],
):
    _require(auth, "PRESCRIPTION_PHARMACY_REVIEW")
    review = await service.approve_review(
        review_id,
        pharmacist_user_id=auth.user.id,
        comments=body.comments,
        pharmacist_attestation=body.pharmacist_attestation,
        now=datetime.datetime.now(datetime.UTC),
    )
    await flush_and_refresh(db, review)
    out = ReviewOut(
        id=review.id, prescription_id=review.prescription_id, status=review.status, created_at=review.created_at
    )
    return success(out.model_dump(by_alias=True, mode="json"))


@router.post("/{prescription_id}/reviews/{review_id}/reject", summary="Reject pharmacy review")
async def reject_review(
    prescription_id: uuid.UUID,
    review_id: uuid.UUID,
    body: RejectReviewRequest,
    auth: CurrentAuth,
    db: DbSession,
    service: Annotated[PharmacyReviewService, Depends(get_pharmacy_review_service)],
):
    _require(auth, "PRESCRIPTION_PHARMACY_REVIEW")
    review = await service.reject_review(
        review_id,
        pharmacist_user_id=auth.user.id,
        reason_code=body.reason_code,
        comments=body.comments,
        now=datetime.datetime.now(datetime.UTC),
    )
    await flush_and_refresh(db, review)
    out = ReviewOut(
        id=review.id, prescription_id=review.prescription_id, status=review.status, created_at=review.created_at
    )
    return success(out.model_dump(by_alias=True, mode="json"))


@router.post("/{prescription_id}/clarifications", summary="Request clarification")
async def request_clarification(
    prescription_id: uuid.UUID,
    body: RequestClarificationRequest,
    auth: CurrentAuth,
    db: DbSession,
    service: Annotated[PharmacyReviewService, Depends(get_pharmacy_review_service)],
):
    _require(auth, "PRESCRIPTION_CLARIFICATION_REQUEST")
    case = await service.request_clarification(
        prescription_id,
        pharmacy_review_id=body.pharmacy_review_id,
        opened_by_user_id=auth.user.id,
        opened_by_actor_type="PHARMACIST",
        target_actor_type=body.target,
        reason_code=body.reason_code,
        message=body.message,
        now=datetime.datetime.now(datetime.UTC),
    )
    await flush_and_refresh(db, case)
    out = ClarificationOut(
        id=case.id,
        prescription_id=case.prescription_id,
        status=case.status,
        reason_code=case.reason_code,
        summary=case.summary,
    )
    return success(out.model_dump(by_alias=True, mode="json"))


@router.post("/{prescription_id}/clarifications/{case_id}/resolve", summary="Resolve clarification")
async def resolve_clarification(
    prescription_id: uuid.UUID,
    case_id: uuid.UUID,
    body: ResolveClarificationRequest,
    auth: CurrentAuth,
    db: DbSession,
    service: Annotated[PharmacyReviewService, Depends(get_pharmacy_review_service)],
):
    _require(auth, "PRESCRIPTION_CLARIFICATION_RESPOND_SELF")
    case = await service.resolve_clarification(
        case_id,
        actor_user_id=auth.user.id,
        resolution_code=body.resolution_code,
        resolution_summary=body.resolution_summary,
        now=datetime.datetime.now(datetime.UTC),
    )
    await flush_and_refresh(db, case)
    out = ClarificationOut(
        id=case.id,
        prescription_id=case.prescription_id,
        status=case.status,
        reason_code=case.reason_code,
        summary=case.summary,
    )
    return success(out.model_dump(by_alias=True, mode="json"))


@router.post("/{prescription_id}/items/{item_id}/substitutions", summary="Propose substitution")
async def propose_substitution(
    prescription_id: uuid.UUID,
    item_id: uuid.UUID,
    body: ProposeSubstitutionRequest,
    auth: CurrentAuth,
    db: DbSession,
    service: Annotated[PharmacyReviewService, Depends(get_pharmacy_review_service)],
):
    _require(auth, "PRESCRIPTION_SUBSTITUTION_PROPOSE")
    request = await service.propose_substitution(
        prescription_id,
        item_id,
        pharmacy_review_id=body.pharmacy_review_id,
        requested_by_pharmacist_user_id=auth.user.id,
        pharmacy_id=body.pharmacy_id,
        pharmacy_branch_id=body.pharmacy_branch_id,
        proposed_medication_catalogue_item_id=body.proposed_medication_catalogue_item_id,
        reason_code=body.reason_code,
        equivalence_basis=body.equivalence_basis,
        comments=body.comments,
        now=datetime.datetime.now(datetime.UTC),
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


substitution_decision_router = APIRouter(prefix="/prescriptions", tags=["Prescriptions — Pharmacy"])


@substitution_decision_router.post(
    "/{prescription_id}/substitutions/{substitution_id}/prescriber-decision", summary="Prescriber substitution decision"
)
async def prescriber_decide_substitution(
    prescription_id: uuid.UUID,
    substitution_id: uuid.UUID,
    body: PrescriberSubstitutionDecisionRequest,
    auth: CurrentAuth,
    db: DbSession,
    service: Annotated[PharmacyReviewService, Depends(get_pharmacy_review_service)],
):
    _require(auth, "PRESCRIPTION_SUBSTITUTION_DECIDE_SELF")
    # Resolved inline (not via the CurrentProviderId dependency alias) to
    # keep this cross-cutting router self-contained.
    from app.modules.prescriptions.api.deps import _providers_adapter

    provider = await _providers_adapter(db).get_provider_by_user_id(auth.user.id)
    if provider is None:
        raise PermissionDeniedError("No provider profile exists for this account.")

    request = await service.prescriber_decide_substitution(
        substitution_id,
        provider_id=provider.id,
        decision=body.decision,
        clinical_rationale=body.clinical_rationale,
        now=datetime.datetime.now(datetime.UTC),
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


@router.post("/{prescription_id}/dispense-claims", summary="Create dispense claim")
async def create_dispense_claim(
    request: Request,
    prescription_id: uuid.UUID,
    body: CreateDispenseClaimRequest,
    auth: CurrentAuth,
    db: DbSession,
    service: Annotated[DispensingService, Depends(get_dispensing_service)],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
):
    _require(auth, "PRESCRIPTION_DISPENSE_CLAIM_CREATE")
    raw_body = await request.body()
    if idempotency_key:
        cached = await get_idempotent_response(db, "prescriptions.create_dispense_claim", idempotency_key, raw_body)
        if cached is not None:
            return JSONResponse(status_code=cached.status, content=cached.body)

    claim = await service.create_dispense_claim(
        prescription_id,
        review_id=body.review_id,
        pharmacy_order_id=body.pharmacy_order_id,
        pharmacy_id=body.pharmacy_id,
        pharmacy_branch_id=body.pharmacy_branch_id,
        pharmacist_user_id=auth.user.id,
        expires_in_seconds=body.expires_in_seconds,
        items=[
            DispenseItemRequest(i.prescription_item_id, i.quantity, i.quantity_unit_code, i.substitution_request_id)
            for i in body.items
        ],
        idempotency_key=idempotency_key,
        now=datetime.datetime.now(datetime.UTC),
    )
    await flush_and_refresh(db, claim)
    out = success(
        DispenseClaimOut(
            id=claim.id, prescription_id=claim.prescription_id, status=claim.status, expires_at=claim.expires_at
        ).model_dump(by_alias=True, mode="json")
    )
    if idempotency_key:
        await save_idempotent_response(db, "prescriptions.create_dispense_claim", idempotency_key, raw_body, 200, out)
    return out


@router.delete("/{prescription_id}/dispense-claims/{claim_id}", summary="Release dispense claim")
async def release_dispense_claim(
    prescription_id: uuid.UUID,
    claim_id: uuid.UUID,
    pharmacy_id: uuid.UUID,
    auth: CurrentAuth,
    db: DbSession,
    service: Annotated[DispensingService, Depends(get_dispensing_service)],
):
    _require(auth, "PRESCRIPTION_DISPENSE_CLAIM_RELEASE")
    await service.release_dispense_claim(claim_id, pharmacy_id=pharmacy_id, now=datetime.datetime.now(datetime.UTC))
    return success({"released": True})


@router.post("/{prescription_id}/dispensations", summary="Record dispensation")
async def record_dispensation(
    request: Request,
    prescription_id: uuid.UUID,
    body: RecordDispensationRequest,
    auth: CurrentAuth,
    db: DbSession,
    service: Annotated[DispensingService, Depends(get_dispensing_service)],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
):
    _require(auth, "PRESCRIPTION_DISPENSATION_RECORD")
    raw_body = await request.body()
    if idempotency_key:
        cached = await get_idempotent_response(db, "prescriptions.record_dispensation", idempotency_key, raw_body)
        if cached is not None:
            return JSONResponse(status_code=cached.status, content=cached.body)

    dispensation = await service.record_dispensation(
        prescription_id,
        dispense_claim_id=body.dispense_claim_id,
        pharmacy_order_id=body.pharmacy_order_id,
        pharmacy_id=body.pharmacy_id,
        pharmacy_branch_id=body.pharmacy_branch_id,
        pharmacist_user_id=auth.user.id,
        fulfilment_mode=body.fulfilment_mode,
        dispensed_at=body.dispensed_at,
        pharmacist_attestation=body.pharmacist_attestation,
        items=[
            DispensationItemRequest(
                i.prescription_item_id,
                i.dispensed_medication_catalogue_item_id,
                i.quantity,
                i.quantity_unit_code,
                i.batch_number,
                i.product_expiry_date,
                i.substitution_request_id,
            )
            for i in body.items
        ],
        idempotency_key=idempotency_key,
        now=datetime.datetime.now(datetime.UTC),
    )
    await flush_and_refresh(db, dispensation)
    out = success(
        DispensationOut(
            id=dispensation.id,
            dispensation_number=dispensation.dispensation_number,
            prescription_id=dispensation.prescription_id,
            fulfilment_mode=dispensation.fulfilment_mode,
            dispensed_at=dispensation.dispensed_at,
        ).model_dump(by_alias=True, mode="json")
    )
    if idempotency_key:
        await save_idempotent_response(db, "prescriptions.record_dispensation", idempotency_key, raw_body, 200, out)
    return out


@router.get("/{prescription_id}/fulfilments", summary="Get fulfilment history within pharmacy scope")
async def get_pharmacy_fulfilment_history(
    prescription_id: uuid.UUID,
    pharmacy_id: Annotated[uuid.UUID, Query(alias="pharmacyId")],
    auth: CurrentAuth,
    service: Annotated[FulfilmentQueryService, Depends(get_fulfilment_query_service)],
):
    _require(auth, "PRESCRIPTION_FULFILMENT_READ")
    now = datetime.datetime.now(datetime.UTC)
    await service.require_pharmacy_access(prescription_id, pharmacy_id=pharmacy_id, actor_user_id=auth.user.id, now=now)
    # Dispensations are filtered to this pharmacy's own records; the item
    # balances are not, because a pharmacist about to dispense needs the
    # prescription's true remaining quantity, not their own branch's share
    # of it.
    history = await service.get_history(prescription_id, pharmacy_id=pharmacy_id)
    return success(fulfilment_history_out(history))


@router.post("/{prescription_id}/dispensations/{dispensation_id}/reverse", summary="Reverse dispensation")
async def reverse_dispensation(
    request: Request,
    prescription_id: uuid.UUID,
    dispensation_id: uuid.UUID,
    body: ReverseDispensationRequest,
    auth: CurrentAuth,
    db: DbSession,
    service: Annotated[DispensingService, Depends(get_dispensing_service)],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
):
    _require(auth, "PRESCRIPTION_DISPENSATION_REVERSE")
    raw_body = await request.body()
    if idempotency_key:
        cached = await get_idempotent_response(db, "prescriptions.reverse_dispensation", idempotency_key, raw_body)
        if cached is not None:
            return JSONResponse(status_code=cached.status, content=cached.body)

    reversals = await service.reverse_dispensation(
        dispensation_id,
        reversed_by_user_id=auth.user.id,
        reason_code=body.reason_code,
        comments=body.comments,
        items=[ReversalItemRequest(i.dispensation_item_id, i.reversal_quantity) for i in body.items],
        idempotency_key=idempotency_key,
        now=datetime.datetime.now(datetime.UTC),
    )
    await db.flush()
    for r in reversals:
        await db.refresh(r)
    out = success(
        [
            {
                "id": str(r.id),
                "dispensationItemId": str(r.dispensation_item_id),
                "reversalQuantity": float(r.reversal_quantity),
            }
            for r in reversals
        ]
    )
    if idempotency_key:
        await save_idempotent_response(db, "prescriptions.reverse_dispensation", idempotency_key, raw_body, 200, out)
    return out
