"""Back-office pharmacy/branch/listing administration (spec 16.1-16.6).

Sections 16.7-16.10 (order search, operational cancellation, inventory
correction, recall response) are not implemented — they require the
order/fulfilment tables from spec sections 14-15, which this module has
not built yet (see the module's handoff document).

`PHARMACY_SUSPEND`/`PHARMACY_REINSTATE` (seeded with the description
"Suspend/reinstate a pharmacy or branch") are reused for the marketplace
hide/publish actions (16.3) rather than adding two more narrowly-scoped
permission codes — hiding and suspending both remove commercial exposure,
just through different status fields (`marketplace_status` vs
`operational_status`).
"""

from __future__ import annotations

import datetime
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.core.envelope import ErrorEnvelope, success
from app.modules.identity.api.deps import CurrentAuth
from app.modules.identity.domain.enums import PermissionCode
from app.modules.pharmacies.api.deps import (
    DbSession,
    flush_and_refresh,
    get_branch_service,
    get_listing_service,
    get_pharmacy_profile_service,
    require_permission,
)
from app.modules.pharmacies.application.branch_service import BranchService
from app.modules.pharmacies.application.listing_service import ListingService
from app.modules.pharmacies.application.pharmacy_profile_service import PharmacyProfileService
from app.modules.pharmacies.application.schemas import (
    ApproveListingRequest,
    BranchOut,
    HidePharmacyRequest,
    ListingOut,
    PharmacyOut,
    ReinstatePharmacyRequest,
    RejectListingRequest,
    SuspendBranchRequest,
    SuspendPharmacyRequest,
)
from app.modules.pharmacies.domain.exceptions import PharmacyError

pharmacy_router = APIRouter(
    prefix="/back-office/pharmacies",
    tags=["Pharmacies — Back Office"],
    responses={401: {"model": ErrorEnvelope}, 403: {"model": ErrorEnvelope}},
)
listing_router = APIRouter(
    prefix="/back-office/pharmacy-listings",
    tags=["Pharmacies — Back Office"],
    responses={401: {"model": ErrorEnvelope}, 403: {"model": ErrorEnvelope}},
)


def _pharmacy_out(pharmacy) -> dict:
    return PharmacyOut.model_validate(pharmacy, from_attributes=True).model_dump(by_alias=True, mode="json")


def _branch_out(branch) -> dict:
    return BranchOut.model_validate(branch, from_attributes=True).model_dump(by_alias=True, mode="json")


def _listing_out(listing) -> dict:
    return ListingOut.model_validate(listing, from_attributes=True).model_dump(by_alias=True, mode="json")


async def _get_owned_branch(branch_service: BranchService, pharmacy_id: uuid.UUID, branch_id: uuid.UUID):
    branch = await branch_service.get_branch(branch_id)
    if branch.pharmacy_id != pharmacy_id:
        raise PharmacyError.for_code("PHARMACY_BRANCH_NOT_FOUND")
    return branch


# --- 16.1 / 16.2 — search and detail ------------------------------------------------


@pharmacy_router.get("", summary="Search pharmacies")
async def search_pharmacies(
    auth: CurrentAuth,
    service: Annotated[PharmacyProfileService, Depends(get_pharmacy_profile_service)],
    verification_status: Annotated[str | None, Query(alias="verificationStatus")] = None,
    operational_status: Annotated[str | None, Query(alias="operationalStatus")] = None,
    marketplace_status: Annotated[str | None, Query(alias="marketplaceStatus")] = None,
    country_code: Annotated[str | None, Query(alias="countryCode")] = None,
    name: Annotated[str | None, Query()] = None,
    page: Annotated[int, Query(ge=0)] = 0,
    size: Annotated[int, Query(ge=1, le=100)] = 20,
):
    require_permission(auth, PermissionCode.PHARMACY_SEARCH.value)
    rows, total = await service.search(
        verification_status=verification_status,
        operational_status=operational_status,
        marketplace_status=marketplace_status,
        country_code=country_code,
        name=name,
        page=page,
        size=size,
    )
    return success({"content": [_pharmacy_out(p) for p in rows], "page": page, "size": size, "totalElements": total})


@pharmacy_router.get("/{pharmacy_id}", summary="Get pharmacy detail")
async def get_pharmacy_detail(
    pharmacy_id: uuid.UUID,
    auth: CurrentAuth,
    profile_service: Annotated[PharmacyProfileService, Depends(get_pharmacy_profile_service)],
    branch_service: Annotated[BranchService, Depends(get_branch_service)],
):
    require_permission(auth, PermissionCode.PHARMACY_READ.value)
    pharmacy = await profile_service.get_pharmacy(pharmacy_id)
    branches = await branch_service.list_for_pharmacy(pharmacy_id)
    return success({"pharmacy": _pharmacy_out(pharmacy), "branches": [_branch_out(b) for b in branches]})


# --- 7.2 / 16.3 — operational suspend/reinstate/hide/publish -----------------------


@pharmacy_router.post("/{pharmacy_id}/suspend", summary="Suspend a pharmacy")
async def suspend_pharmacy(
    pharmacy_id: uuid.UUID,
    auth: CurrentAuth,
    body: SuspendPharmacyRequest,
    db: DbSession,
    service: Annotated[PharmacyProfileService, Depends(get_pharmacy_profile_service)],
):
    require_permission(auth, PermissionCode.PHARMACY_SUSPEND.value)
    pharmacy = await service.get_pharmacy(pharmacy_id)
    pharmacy = await service.suspend_pharmacy(
        pharmacy, reason_code=body.reason_code, comments=body.comments, now=datetime.datetime.now(datetime.UTC)
    )
    await flush_and_refresh(db, pharmacy)
    return success(_pharmacy_out(pharmacy))


@pharmacy_router.post("/{pharmacy_id}/reinstate", summary="Reinstate a pharmacy")
async def reinstate_pharmacy(
    pharmacy_id: uuid.UUID,
    auth: CurrentAuth,
    body: ReinstatePharmacyRequest,
    db: DbSession,
    service: Annotated[PharmacyProfileService, Depends(get_pharmacy_profile_service)],
):
    require_permission(auth, PermissionCode.PHARMACY_REINSTATE.value)
    pharmacy = await service.get_pharmacy(pharmacy_id)
    pharmacy = await service.reinstate_pharmacy(
        pharmacy,
        approval_reference=body.approval_reference or pharmacy.onboarding_approval_reference,
        comments=body.comments,
    )
    await flush_and_refresh(db, pharmacy)
    return success(_pharmacy_out(pharmacy))


@pharmacy_router.post("/{pharmacy_id}/hide", summary="Hide pharmacy from marketplace")
async def hide_pharmacy(
    pharmacy_id: uuid.UUID,
    auth: CurrentAuth,
    body: HidePharmacyRequest,
    db: DbSession,
    service: Annotated[PharmacyProfileService, Depends(get_pharmacy_profile_service)],
):
    require_permission(auth, PermissionCode.PHARMACY_SUSPEND.value)
    pharmacy = await service.get_pharmacy(pharmacy_id)
    pharmacy = await service.hide_marketplace(pharmacy, reason_code=body.reason_code)
    await flush_and_refresh(db, pharmacy)
    # Existing orders routed for operational review (spec 16.3): none yet —
    # the order tables have no writer until sections 14-16 are built.
    return success({**_pharmacy_out(pharmacy), "affectedOrders": []})


@pharmacy_router.post("/{pharmacy_id}/publish", summary="Publish pharmacy to marketplace")
async def publish_pharmacy(
    pharmacy_id: uuid.UUID,
    auth: CurrentAuth,
    db: DbSession,
    service: Annotated[PharmacyProfileService, Depends(get_pharmacy_profile_service)],
):
    require_permission(auth, PermissionCode.PHARMACY_REINSTATE.value)
    pharmacy = await service.get_pharmacy(pharmacy_id)
    pharmacy = await service.publish_marketplace(pharmacy)
    await flush_and_refresh(db, pharmacy)
    return success(_pharmacy_out(pharmacy))


# --- 16.4 — branch suspend -----------------------------------------------------------


@pharmacy_router.post("/{pharmacy_id}/branches/{branch_id}/suspend", summary="Suspend a branch")
async def suspend_branch(
    pharmacy_id: uuid.UUID,
    branch_id: uuid.UUID,
    auth: CurrentAuth,
    body: SuspendBranchRequest,
    db: DbSession,
    service: Annotated[BranchService, Depends(get_branch_service)],
):
    require_permission(auth, PermissionCode.PHARMACY_SUSPEND.value)
    branch = await _get_owned_branch(service, pharmacy_id, branch_id)
    branch = await service.suspend_branch(
        branch, reason_code=body.reason_code, comments=body.comments, now=datetime.datetime.now(datetime.UTC)
    )
    await flush_and_refresh(db, branch)
    return success(_branch_out(branch))


# --- 16.5 / 16.6 — listing search and moderation ------------------------------------


@listing_router.get("", summary="Search listings")
async def search_listings(
    auth: CurrentAuth,
    service: Annotated[ListingService, Depends(get_listing_service)],
    pharmacy_id: Annotated[uuid.UUID | None, Query(alias="pharmacyId")] = None,
    branch_id: Annotated[uuid.UUID | None, Query(alias="branchId")] = None,
    catalogue_item_id: Annotated[uuid.UUID | None, Query(alias="catalogueItemId")] = None,
    status: Annotated[str | None, Query()] = None,
    moderation_status: Annotated[str | None, Query(alias="moderationStatus")] = None,
    classification: Annotated[str | None, Query()] = None,
    recalled: Annotated[bool | None, Query()] = None,
    page: Annotated[int, Query(ge=0)] = 0,
    size: Annotated[int, Query(ge=1, le=200)] = 50,
):
    require_permission(auth, PermissionCode.PHARMACY_READ.value)
    rows, total = await service.search_back_office(
        pharmacy_id=pharmacy_id,
        branch_id=branch_id,
        catalogue_item_id=catalogue_item_id,
        status=status,
        moderation_status=moderation_status,
        classification=classification,
        recalled=recalled,
        page=page,
        size=size,
    )
    return success(
        {"content": [_listing_out(listing) for listing in rows], "page": page, "size": size, "totalElements": total}
    )


@listing_router.get("/{listing_id}", summary="Get listing detail")
async def get_listing_detail(
    listing_id: uuid.UUID, auth: CurrentAuth, service: Annotated[ListingService, Depends(get_listing_service)]
):
    require_permission(auth, PermissionCode.PHARMACY_READ.value)
    listing = await service.get_listing(listing_id)
    return success(_listing_out(listing))


@listing_router.post("/{listing_id}/approve", summary="Approve listing moderation")
async def approve_listing(
    listing_id: uuid.UUID,
    auth: CurrentAuth,
    body: ApproveListingRequest,
    db: DbSession,
    service: Annotated[ListingService, Depends(get_listing_service)],
):
    require_permission(auth, PermissionCode.PHARMACY_LISTING_MODERATE.value)
    listing = await service.get_listing(listing_id)
    listing = await service.moderate(listing, approved=True, comments=body.comments)
    await flush_and_refresh(db, listing)
    return success(_listing_out(listing))


@listing_router.post("/{listing_id}/reject", summary="Reject listing moderation")
async def reject_listing(
    listing_id: uuid.UUID,
    auth: CurrentAuth,
    body: RejectListingRequest,
    db: DbSession,
    service: Annotated[ListingService, Depends(get_listing_service)],
):
    require_permission(auth, PermissionCode.PHARMACY_LISTING_MODERATE.value)
    listing = await service.get_listing(listing_id)
    listing = await service.moderate(listing, approved=False, comments=body.comments)
    await flush_and_refresh(db, listing)
    return success(_listing_out(listing))
