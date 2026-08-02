"""Pharmacy operational profile, branch, and staff self-service (spec
11.1-11.10)."""

from __future__ import annotations

import datetime
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Request
from fastapi.responses import JSONResponse

from app.core.envelope import ErrorEnvelope, success
from app.core.idempotency import get_idempotent_response, save_idempotent_response
from app.modules.identity.api.deps import CurrentAuth
from app.modules.identity.domain.enums import PermissionCode
from app.modules.pharmacies.api.deps import (
    CurrentPharmacyId,
    DbSession,
    flush_and_refresh,
    get_branch_scoped,
    get_branch_service,
    get_pharmacy_profile_service,
    get_staff_service,
    require_permission,
)
from app.modules.pharmacies.application.branch_service import BranchService
from app.modules.pharmacies.application.pharmacy_profile_service import PharmacyProfileService
from app.modules.pharmacies.application.schemas import (
    BranchOut,
    CreateBranchRequest,
    CreateStaffAssignmentRequest,
    PharmacyOut,
    SetOperatingHoursRequest,
    StaffAssignmentOut,
    UpdateBranchRequest,
    UpdatePharmacyProfileRequest,
)
from app.modules.pharmacies.application.staff_service import StaffService
from app.modules.pharmacies.domain.exceptions import PharmacyError

router = APIRouter(prefix="/pharmacies", tags=["Pharmacies — Self-Service"], responses={401: {"model": ErrorEnvelope}})


def _pharmacy_out(pharmacy) -> dict:
    return PharmacyOut.model_validate(pharmacy, from_attributes=True).model_dump(by_alias=True, mode="json")


def _branch_out(branch) -> dict:
    return BranchOut.model_validate(branch, from_attributes=True).model_dump(by_alias=True, mode="json")


def _staff_out(assignment) -> dict:
    return StaffAssignmentOut.model_validate(assignment, from_attributes=True).model_dump(by_alias=True, mode="json")


# --- 11.1 / 11.2 — profile ---------------------------------------------------------


@router.get("/me", summary="Get current pharmacy")
async def get_current_pharmacy(
    auth: CurrentAuth,
    pharmacy_id: CurrentPharmacyId,
    service: Annotated[PharmacyProfileService, Depends(get_pharmacy_profile_service)],
):
    require_permission(auth, PermissionCode.PHARMACY_PROFILE_READ_SELF.value)
    pharmacy = await service.get_pharmacy(pharmacy_id)
    return success(_pharmacy_out(pharmacy))


@router.patch("/me", summary="Update operational profile")
async def update_current_pharmacy(
    auth: CurrentAuth,
    pharmacy_id: CurrentPharmacyId,
    body: UpdatePharmacyProfileRequest,
    db: DbSession,
    service: Annotated[PharmacyProfileService, Depends(get_pharmacy_profile_service)],
):
    require_permission(auth, PermissionCode.PHARMACY_PROFILE_UPDATE_SELF.value)
    pharmacy = await service.get_pharmacy(pharmacy_id)
    pharmacy, _ = await service.update_profile(
        pharmacy, updates=body.model_dump(exclude={"version"}, exclude_unset=True), expected_version=body.version
    )
    await flush_and_refresh(db, pharmacy)
    return success(_pharmacy_out(pharmacy))


# --- 11.3-11.8 — branches -----------------------------------------------------------


@router.get("/me/branches", summary="List branches")
async def list_branches(
    auth: CurrentAuth, pharmacy_id: CurrentPharmacyId, service: Annotated[BranchService, Depends(get_branch_service)]
):
    require_permission(auth, PermissionCode.PHARMACY_BRANCH_READ_SELF.value)
    branches = await service.list_for_pharmacy(pharmacy_id)
    return success([_branch_out(b) for b in branches])


@router.post("/me/branches", summary="Create branch")
async def create_branch(
    request: Request,
    auth: CurrentAuth,
    pharmacy_id: CurrentPharmacyId,
    body: CreateBranchRequest,
    db: DbSession,
    profile_service: Annotated[PharmacyProfileService, Depends(get_pharmacy_profile_service)],
    service: Annotated[BranchService, Depends(get_branch_service)],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
):
    require_permission(auth, PermissionCode.PHARMACY_BRANCH_MANAGE_SELF.value)
    raw_body = await request.body()
    if idempotency_key:
        cached = await get_idempotent_response(db, "pharmacies.branches.create", idempotency_key, raw_body)
        if cached is not None:
            return JSONResponse(status_code=cached.status, content=cached.body)

    pharmacy = await profile_service.get_pharmacy(pharmacy_id)
    branch = await service.create_branch(pharmacy, **body.model_dump())
    await flush_and_refresh(db, branch)
    body_out = success(_branch_out(branch))

    if idempotency_key:
        await save_idempotent_response(db, "pharmacies.branches.create", idempotency_key, raw_body, 200, body_out)
    return body_out


@router.patch("/me/branches/{branch_id}", summary="Update branch")
async def update_branch(
    branch_id: uuid.UUID,
    auth: CurrentAuth,
    pharmacy_id: CurrentPharmacyId,
    body: UpdateBranchRequest,
    db: DbSession,
    service: Annotated[BranchService, Depends(get_branch_service)],
):
    require_permission(auth, PermissionCode.PHARMACY_BRANCH_MANAGE_SELF.value)
    branch = await get_branch_scoped(branch_id, pharmacy_id, db)
    branch = await service.update_branch(
        branch, updates=body.model_dump(exclude={"version"}, exclude_unset=True), expected_version=body.version
    )
    await flush_and_refresh(db, branch)
    return success(_branch_out(branch))


@router.put("/me/branches/{branch_id}/operating-hours", summary="Set branch operating hours")
async def set_operating_hours(
    branch_id: uuid.UUID,
    auth: CurrentAuth,
    pharmacy_id: CurrentPharmacyId,
    body: SetOperatingHoursRequest,
    db: DbSession,
    service: Annotated[BranchService, Depends(get_branch_service)],
):
    require_permission(auth, PermissionCode.PHARMACY_BRANCH_MANAGE_SELF.value)
    branch = await get_branch_scoped(branch_id, pharmacy_id, db)
    branch = await service.set_operating_hours(
        branch,
        timezone=body.timezone,
        weekly_hours=[h.model_dump(by_alias=True) for h in body.weekly_hours],
        exceptions=body.exceptions,
    )
    await flush_and_refresh(db, branch)
    return success(_branch_out(branch))


@router.post("/me/branches/{branch_id}/activate", summary="Activate branch")
async def activate_branch(
    branch_id: uuid.UUID,
    auth: CurrentAuth,
    pharmacy_id: CurrentPharmacyId,
    db: DbSession,
    profile_service: Annotated[PharmacyProfileService, Depends(get_pharmacy_profile_service)],
    service: Annotated[BranchService, Depends(get_branch_service)],
):
    require_permission(auth, PermissionCode.PHARMACY_BRANCH_MANAGE_SELF.value)
    pharmacy = await profile_service.get_pharmacy(pharmacy_id)
    branch = await get_branch_scoped(branch_id, pharmacy_id, db)
    branch = await service.activate_branch(branch, pharmacy, now=datetime.datetime.now(datetime.UTC))
    await flush_and_refresh(db, branch)
    return success(_branch_out(branch))


@router.post("/me/branches/{branch_id}/temporarily-close", summary="Temporarily close branch")
async def temporarily_close_branch(
    branch_id: uuid.UUID,
    auth: CurrentAuth,
    pharmacy_id: CurrentPharmacyId,
    db: DbSession,
    service: Annotated[BranchService, Depends(get_branch_service)],
):
    require_permission(auth, PermissionCode.PHARMACY_BRANCH_MANAGE_SELF.value)
    branch = await get_branch_scoped(branch_id, pharmacy_id, db)
    branch = await service.temporarily_close_branch(branch, now=datetime.datetime.now(datetime.UTC))
    await flush_and_refresh(db, branch)
    # Affected open orders (spec 11.8): none yet — the order tables have
    # no writer until sections 14-16 are built (see handoff doc).
    return success({**_branch_out(branch), "affectedOpenOrders": []})


# --- 11.9 / 11.10 — staff ------------------------------------------------------------


@router.get("/me/staff", summary="List staff assignments")
async def list_staff(
    auth: CurrentAuth, pharmacy_id: CurrentPharmacyId, service: Annotated[StaffService, Depends(get_staff_service)]
):
    require_permission(auth, PermissionCode.PHARMACY_STAFF_READ_SELF.value)
    assignments = await service.list_for_pharmacy(pharmacy_id)
    return success([_staff_out(a) for a in assignments])


@router.post("/me/staff", summary="Assign staff")
async def assign_staff(
    auth: CurrentAuth,
    pharmacy_id: CurrentPharmacyId,
    body: CreateStaffAssignmentRequest,
    db: DbSession,
    profile_service: Annotated[PharmacyProfileService, Depends(get_pharmacy_profile_service)],
    service: Annotated[StaffService, Depends(get_staff_service)],
):
    require_permission(auth, PermissionCode.PHARMACY_STAFF_MANAGE_SELF.value)
    pharmacy = await profile_service.get_pharmacy(pharmacy_id)
    assignments = await service.assign_staff(
        pharmacy,
        user_id=body.user_id,
        provider_id=body.provider_id,
        assignment_role=body.assignment_role,
        branch_ids=body.branch_ids,
        effective_from=body.effective_from,
        effective_until=body.effective_until,
        assigned_by=auth.user.id,
    )
    await flush_and_refresh(db, *assignments)
    return success([_staff_out(a) for a in assignments])


@router.delete("/me/staff/{assignment_id}", summary="Revoke staff assignment", status_code=204)
async def revoke_staff(
    assignment_id: uuid.UUID,
    auth: CurrentAuth,
    pharmacy_id: CurrentPharmacyId,
    db: DbSession,
    service: Annotated[StaffService, Depends(get_staff_service)],
):
    require_permission(auth, PermissionCode.PHARMACY_STAFF_MANAGE_SELF.value)
    assignment = await service.get_assignment(assignment_id)
    if assignment.pharmacy_id != pharmacy_id:
        raise PharmacyError.for_code("PHARMACY_STAFF_NOT_FOUND")
    await service.revoke_assignment(
        assignment, ended_by=auth.user.id, reason=None, now=datetime.datetime.now(datetime.UTC)
    )
    await db.flush()
