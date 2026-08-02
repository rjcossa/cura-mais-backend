"""Listing, price, inventory, and bulk-import self-service (spec
12.3-12.17), all branch-scoped under `/pharmacies/me/branches/{branchId}/...`.
"""

from __future__ import annotations

import datetime
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Query, Request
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
    get_import_service,
    get_inventory_service,
    get_listing_service,
    get_pharmacy_profile_service,
    get_pricing_service,
    require_permission,
)
from app.modules.pharmacies.application.import_service import ImportService
from app.modules.pharmacies.application.inventory_service import InventoryService
from app.modules.pharmacies.application.listing_service import ListingService
from app.modules.pharmacies.application.pharmacy_profile_service import PharmacyProfileService
from app.modules.pharmacies.application.pricing_service import PricingService
from app.modules.pharmacies.application.schemas import (
    AdjustInventoryRequest,
    ConfirmImportRequest,
    CreateImportUploadRequest,
    CreateListingRequest,
    ImportJobOut,
    InventoryBalanceOut,
    InventoryBatchOut,
    InventoryMovementOut,
    ListingOut,
    ListingPriceOut,
    QuarantineBatchRequest,
    ReceiveInventoryRequest,
    SetListingPriceRequest,
    UpdateListingRequest,
)
from app.modules.pharmacies.domain.exceptions import PharmacyError

router = APIRouter(
    prefix="/pharmacies/me/branches/{branch_id}",
    tags=["Pharmacies — Self-Service"],
    responses={401: {"model": ErrorEnvelope}},
)


def _listing_out(listing) -> dict:
    return ListingOut.model_validate(listing, from_attributes=True).model_dump(by_alias=True, mode="json")


def _price_out(price) -> dict:
    return ListingPriceOut.model_validate(price, from_attributes=True).model_dump(by_alias=True, mode="json")


def _balance_out(balance) -> dict:
    return InventoryBalanceOut.model_validate(balance, from_attributes=True).model_dump(by_alias=True, mode="json")


def _batch_out(batch) -> dict:
    return InventoryBatchOut.model_validate(batch, from_attributes=True).model_dump(by_alias=True, mode="json")


def _movement_out(movement) -> dict:
    return InventoryMovementOut.model_validate(movement, from_attributes=True).model_dump(by_alias=True, mode="json")


def _import_out(job) -> dict:
    return ImportJobOut.model_validate(job, from_attributes=True).model_dump(by_alias=True, mode="json")


# --- 12.3 / 12.4 — listings ---------------------------------------------------------


@router.get("/listings", summary="List branch listings")
async def list_listings(
    branch_id: uuid.UUID,
    auth: CurrentAuth,
    pharmacy_id: CurrentPharmacyId,
    db: DbSession,
    service: Annotated[ListingService, Depends(get_listing_service)],
    status: str | None = None,
    page: int = Query(default=0, ge=0),
    size: int = Query(default=50, ge=1, le=200),
):
    require_permission(auth, PermissionCode.PHARMACY_LISTING_READ_SELF.value)
    await get_branch_scoped(branch_id, pharmacy_id, db)
    listings, total = await service.list_for_branch(branch_id, status=status, page=page, size=size)
    return success(
        {"content": [_listing_out(listing) for listing in listings], "page": page, "size": size, "totalElements": total}
    )


@router.post("/listings", summary="Create listing")
async def create_listing(
    request: Request,
    branch_id: uuid.UUID,
    auth: CurrentAuth,
    pharmacy_id: CurrentPharmacyId,
    body: CreateListingRequest,
    db: DbSession,
    profile_service: Annotated[PharmacyProfileService, Depends(get_pharmacy_profile_service)],
    service: Annotated[ListingService, Depends(get_listing_service)],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
):
    require_permission(auth, PermissionCode.PHARMACY_LISTING_CREATE_SELF.value)
    raw_body = await request.body()
    if idempotency_key:
        cached = await get_idempotent_response(db, "pharmacies.listings.create", idempotency_key, raw_body)
        if cached is not None:
            return JSONResponse(status_code=cached.status, content=cached.body)

    pharmacy = await profile_service.get_pharmacy(pharmacy_id)
    branch = await get_branch_scoped(branch_id, pharmacy_id, db)
    listing = await service.create_listing(branch, pharmacy, created_by=auth.user.id, **body.model_dump())
    await flush_and_refresh(db, listing)
    body_out = success(_listing_out(listing))

    if idempotency_key:
        await save_idempotent_response(db, "pharmacies.listings.create", idempotency_key, raw_body, 200, body_out)
    return body_out


@router.patch("/listings/{listing_id}", summary="Update listing")
async def update_listing(
    branch_id: uuid.UUID,
    listing_id: uuid.UUID,
    auth: CurrentAuth,
    pharmacy_id: CurrentPharmacyId,
    body: UpdateListingRequest,
    db: DbSession,
    service: Annotated[ListingService, Depends(get_listing_service)],
):
    require_permission(auth, PermissionCode.PHARMACY_LISTING_UPDATE_SELF.value)
    await get_branch_scoped(branch_id, pharmacy_id, db)
    listing = await service.get_listing(listing_id)
    if listing.branch_id != branch_id:
        raise PharmacyError.for_code("PHARMACY_LISTING_NOT_FOUND")
    listing = await service.update_listing(
        listing,
        updates=body.model_dump(exclude={"version"}, exclude_unset=True),
        expected_version=body.version,
        updated_by=auth.user.id,
    )
    await flush_and_refresh(db, listing)
    return success(_listing_out(listing))


# --- 12.5 — prices -------------------------------------------------------------------


@router.post("/listings/{listing_id}/prices", summary="Set listing price")
async def set_listing_price(
    branch_id: uuid.UUID,
    listing_id: uuid.UUID,
    auth: CurrentAuth,
    pharmacy_id: CurrentPharmacyId,
    body: SetListingPriceRequest,
    db: DbSession,
    listing_service: Annotated[ListingService, Depends(get_listing_service)],
    service: Annotated[PricingService, Depends(get_pricing_service)],
):
    require_permission(auth, PermissionCode.PHARMACY_PRICE_MANAGE_SELF.value)
    await get_branch_scoped(branch_id, pharmacy_id, db)
    listing = await listing_service.get_listing(listing_id)
    if listing.branch_id != branch_id:
        raise PharmacyError.for_code("PHARMACY_LISTING_NOT_FOUND")
    price = await service.set_price(listing, created_by=auth.user.id, **body.model_dump())
    await flush_and_refresh(db, price, listing)
    return success(_price_out(price))


# --- 12.6 / 12.7 — activation --------------------------------------------------------


@router.post("/listings/{listing_id}/activate", summary="Activate listing")
async def activate_listing(
    branch_id: uuid.UUID,
    listing_id: uuid.UUID,
    auth: CurrentAuth,
    pharmacy_id: CurrentPharmacyId,
    db: DbSession,
    profile_service: Annotated[PharmacyProfileService, Depends(get_pharmacy_profile_service)],
    listing_service: Annotated[ListingService, Depends(get_listing_service)],
    pricing_service: Annotated[PricingService, Depends(get_pricing_service)],
):
    require_permission(auth, PermissionCode.PHARMACY_LISTING_ACTIVATE_SELF.value)
    pharmacy = await profile_service.get_pharmacy(pharmacy_id)
    branch = await get_branch_scoped(branch_id, pharmacy_id, db)
    listing = await listing_service.get_listing(listing_id)
    if listing.branch_id != branch_id:
        raise PharmacyError.for_code("PHARMACY_LISTING_NOT_FOUND")
    history = await pricing_service.list_history(listing.id)
    has_price = any(p.is_current for p in history)
    listing = await listing_service.activate_listing(
        listing, branch, pharmacy, has_price, now=datetime.datetime.now(datetime.UTC)
    )
    await flush_and_refresh(db, listing)
    return success(_listing_out(listing))


@router.post("/listings/{listing_id}/deactivate", summary="Deactivate listing")
async def deactivate_listing(
    branch_id: uuid.UUID,
    listing_id: uuid.UUID,
    auth: CurrentAuth,
    pharmacy_id: CurrentPharmacyId,
    db: DbSession,
    service: Annotated[ListingService, Depends(get_listing_service)],
):
    require_permission(auth, PermissionCode.PHARMACY_LISTING_ARCHIVE_SELF.value)
    await get_branch_scoped(branch_id, pharmacy_id, db)
    listing = await service.get_listing(listing_id)
    if listing.branch_id != branch_id:
        raise PharmacyError.for_code("PHARMACY_LISTING_NOT_FOUND")
    listing = await service.deactivate_listing(listing, now=datetime.datetime.now(datetime.UTC))
    await flush_and_refresh(db, listing)
    # Open carts/reservations/orders affected (spec 12.7): none yet — see
    # handoff doc for cart/order build status.
    return success({**_listing_out(listing), "affectedCarts": [], "affectedOrders": []})


# --- 12.8-12.13 — inventory -----------------------------------------------------------


@router.post("/inventory/receipts", summary="Receive inventory")
async def receive_inventory(
    branch_id: uuid.UUID,
    auth: CurrentAuth,
    pharmacy_id: CurrentPharmacyId,
    body: ReceiveInventoryRequest,
    db: DbSession,
    profile_service: Annotated[PharmacyProfileService, Depends(get_pharmacy_profile_service)],
    listing_service: Annotated[ListingService, Depends(get_listing_service)],
    service: Annotated[InventoryService, Depends(get_inventory_service)],
):
    require_permission(auth, PermissionCode.PHARMACY_INVENTORY_RECEIVE_SELF.value)
    pharmacy = await profile_service.get_pharmacy(pharmacy_id)
    branch = await get_branch_scoped(branch_id, pharmacy_id, db)
    listing = await listing_service.get_listing(body.listing_id)
    if listing.branch_id != branch_id:
        raise PharmacyError.for_code("PHARMACY_LISTING_NOT_FOUND")
    balance, batch = await service.receive_stock(
        listing, pharmacy, branch, performed_by=auth.user.id, **body.model_dump(exclude={"listing_id"})
    )
    await flush_and_refresh(db, balance, batch)
    return success({"balance": _balance_out(balance), "batch": _batch_out(batch)})


@router.post("/inventory/adjustments", summary="Adjust inventory")
async def adjust_inventory(
    request: Request,
    branch_id: uuid.UUID,
    auth: CurrentAuth,
    pharmacy_id: CurrentPharmacyId,
    body: AdjustInventoryRequest,
    db: DbSession,
    profile_service: Annotated[PharmacyProfileService, Depends(get_pharmacy_profile_service)],
    listing_service: Annotated[ListingService, Depends(get_listing_service)],
    service: Annotated[InventoryService, Depends(get_inventory_service)],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
):
    require_permission(auth, PermissionCode.PHARMACY_INVENTORY_ADJUST_SELF.value)
    raw_body = await request.body()
    if idempotency_key:
        cached = await get_idempotent_response(db, "pharmacies.inventory.adjust", idempotency_key, raw_body)
        if cached is not None:
            return JSONResponse(status_code=cached.status, content=cached.body)

    pharmacy = await profile_service.get_pharmacy(pharmacy_id)
    branch = await get_branch_scoped(branch_id, pharmacy_id, db)
    listing = await listing_service.get_listing(body.listing_id)
    if listing.branch_id != branch_id:
        raise PharmacyError.for_code("PHARMACY_LISTING_NOT_FOUND")
    balance = await service.adjust_stock(
        listing, pharmacy, branch, performed_by=auth.user.id, **body.model_dump(exclude={"listing_id"})
    )
    await flush_and_refresh(db, balance)
    body_out = success(_balance_out(balance))

    if idempotency_key:
        await save_idempotent_response(db, "pharmacies.inventory.adjust", idempotency_key, raw_body, 200, body_out)
    return body_out


@router.get("/inventory", summary="Get inventory")
async def get_inventory(
    branch_id: uuid.UUID,
    auth: CurrentAuth,
    pharmacy_id: CurrentPharmacyId,
    db: DbSession,
    service: Annotated[InventoryService, Depends(get_inventory_service)],
    low_stock: bool = Query(default=False, alias="lowStock"),
    page: int = Query(default=0, ge=0),
    size: int = Query(default=50, ge=1, le=200),
):
    require_permission(auth, PermissionCode.PHARMACY_INVENTORY_READ_SELF.value)
    await get_branch_scoped(branch_id, pharmacy_id, db)
    balances, total = await service.list_for_branch(branch_id, low_stock=low_stock, page=page, size=size)
    return success({"content": [_balance_out(b) for b in balances], "page": page, "size": size, "totalElements": total})


@router.get("/inventory/{listing_id}/movements", summary="Inventory history")
async def inventory_movements(
    branch_id: uuid.UUID,
    listing_id: uuid.UUID,
    auth: CurrentAuth,
    pharmacy_id: CurrentPharmacyId,
    db: DbSession,
    service: Annotated[InventoryService, Depends(get_inventory_service)],
    page: int = Query(default=0, ge=0),
    size: int = Query(default=50, ge=1, le=200),
):
    require_permission(auth, PermissionCode.PHARMACY_INVENTORY_READ_SELF.value)
    await get_branch_scoped(branch_id, pharmacy_id, db)
    movements, total = await service.list_movements(listing_id, page=page, size=size)
    return success(
        {"content": [_movement_out(m) for m in movements], "page": page, "size": size, "totalElements": total}
    )


@router.post("/inventory/batches/{batch_id}/quarantine", summary="Quarantine batch")
async def quarantine_batch(
    branch_id: uuid.UUID,
    batch_id: uuid.UUID,
    auth: CurrentAuth,
    pharmacy_id: CurrentPharmacyId,
    body: QuarantineBatchRequest,
    db: DbSession,
    profile_service: Annotated[PharmacyProfileService, Depends(get_pharmacy_profile_service)],
    service: Annotated[InventoryService, Depends(get_inventory_service)],
):
    require_permission(auth, PermissionCode.PHARMACY_INVENTORY_QUARANTINE_SELF.value)
    pharmacy = await profile_service.get_pharmacy(pharmacy_id)
    branch = await get_branch_scoped(branch_id, pharmacy_id, db)
    batch = await service.get_batch(batch_id)
    if batch.branch_id != branch_id:
        raise PharmacyError.for_code("PHARMACY_INVENTORY_BATCH_NOT_FOUND")
    batch = await service.quarantine_batch(batch, pharmacy, branch, performed_by=auth.user.id, **body.model_dump())
    await flush_and_refresh(db, batch)
    return success(_batch_out(batch))


# --- 12.14-12.17 — bulk import ---------------------------------------------------------


@router.post("/catalogue-imports/upload-request", summary="Create import upload request")
async def create_import_upload_request(
    request: Request,
    branch_id: uuid.UUID,
    auth: CurrentAuth,
    pharmacy_id: CurrentPharmacyId,
    body: CreateImportUploadRequest,
    db: DbSession,
    profile_service: Annotated[PharmacyProfileService, Depends(get_pharmacy_profile_service)],
    service: Annotated[ImportService, Depends(get_import_service)],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
):
    require_permission(auth, PermissionCode.PHARMACY_IMPORT_MANAGE_SELF.value)
    raw_body = await request.body()
    if idempotency_key:
        cached = await get_idempotent_response(db, "pharmacies.imports.create", idempotency_key, raw_body)
        if cached is not None:
            return JSONResponse(status_code=cached.status, content=cached.body)

    pharmacy = await profile_service.get_pharmacy(pharmacy_id)
    branch = await get_branch_scoped(branch_id, pharmacy_id, db)
    job, upload = await service.create_upload_request(pharmacy, branch, submitted_by=auth.user.id, **body.model_dump())
    await flush_and_refresh(db, job)
    body_out = success(
        {
            "importJobId": str(job.id),
            "documentId": str(upload.document_id),
            "uploadUrl": upload.upload_url,
            "expiresAt": upload.expires_at.isoformat(),
        }
    )

    if idempotency_key:
        await save_idempotent_response(db, "pharmacies.imports.create", idempotency_key, raw_body, 200, body_out)
    return body_out


@router.post("/catalogue-imports/{import_job_id}/confirm", summary="Confirm import")
async def confirm_import(
    branch_id: uuid.UUID,
    import_job_id: uuid.UUID,
    auth: CurrentAuth,
    pharmacy_id: CurrentPharmacyId,
    body: ConfirmImportRequest,
    db: DbSession,
    service: Annotated[ImportService, Depends(get_import_service)],
):
    require_permission(auth, PermissionCode.PHARMACY_IMPORT_MANAGE_SELF.value)
    await get_branch_scoped(branch_id, pharmacy_id, db)
    job = await service.get_job(import_job_id)
    if job.branch_id != branch_id:
        raise PharmacyError.for_code("PHARMACY_IMPORT_JOB_NOT_FOUND")
    job = await service.confirm(job, checksum=body.checksum)
    await flush_and_refresh(db, job)
    return success(_import_out(job))


@router.get("/catalogue-imports/{import_job_id}", summary="Get import status")
async def get_import_status(
    branch_id: uuid.UUID,
    import_job_id: uuid.UUID,
    auth: CurrentAuth,
    pharmacy_id: CurrentPharmacyId,
    db: DbSession,
    service: Annotated[ImportService, Depends(get_import_service)],
):
    require_permission(auth, PermissionCode.PHARMACY_IMPORT_MANAGE_SELF.value)
    await get_branch_scoped(branch_id, pharmacy_id, db)
    job = await service.get_job(import_job_id)
    if job.branch_id != branch_id:
        raise PharmacyError.for_code("PHARMACY_IMPORT_JOB_NOT_FOUND")
    return success(_import_out(job))


@router.post("/catalogue-imports/{import_job_id}/commit", summary="Commit validated import")
async def commit_import(
    branch_id: uuid.UUID,
    import_job_id: uuid.UUID,
    auth: CurrentAuth,
    pharmacy_id: CurrentPharmacyId,
    db: DbSession,
    service: Annotated[ImportService, Depends(get_import_service)],
):
    require_permission(auth, PermissionCode.PHARMACY_IMPORT_MANAGE_SELF.value)
    await get_branch_scoped(branch_id, pharmacy_id, db)
    job = await service.get_job(import_job_id)
    if job.branch_id != branch_id:
        raise PharmacyError.for_code("PHARMACY_IMPORT_JOB_NOT_FOUND")
    job = await service.commit(job)
    await flush_and_refresh(db, job)
    return success(_import_out(job))
