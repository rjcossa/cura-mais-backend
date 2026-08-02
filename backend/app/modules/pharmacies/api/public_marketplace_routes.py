"""Public medicine and pharmacy discovery (spec 13.1-13.4). Unauthenticated
— "Anyone may browse public, legally advertisable medicine offers" (spec
2.3)."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request

from app.core.envelope import ErrorEnvelope, success
from app.core.rate_limit import RateLimiter, get_rate_limiter
from app.modules.pharmacies.api.deps import get_marketplace_query_service
from app.modules.pharmacies.application.marketplace_query_service import MarketplaceQueryService, OfferProjection
from app.modules.pharmacies.application.schemas import (
    PublicBranchRef,
    PublicMedicineRef,
    PublicOfferOut,
    PublicPharmacyRef,
    PublicPriceOut,
)
from app.modules.pharmacies.domain.exceptions import PharmacyError

router = APIRouter(
    prefix="/public/marketplace", tags=["Pharmacies — Public"], responses={404: {"model": ErrorEnvelope}}
)


def _offer_out(projection: OfferProjection) -> dict:
    listing = projection.listing
    snapshot = listing.catalogue_snapshot or {}
    out = PublicOfferOut(
        listing_id=listing.id,
        catalogue_item_id=listing.medication_catalogue_item_id,
        medicine=PublicMedicineRef(
            brand_name=snapshot.get("brandName", ""),
            generic_name=snapshot.get("genericName", ""),
            dosage_form=snapshot.get("dosageForm"),
            package_size=snapshot.get("packageSize"),
        ),
        prescription_classification=listing.prescription_classification,
        prescription_required=listing.prescription_classification != "OTC",
        pharmacy=PublicPharmacyRef(
            id=listing.pharmacy_id, name=projection.pharmacy_name, verified=projection.pharmacy_verified
        ),
        branch=PublicBranchRef(id=listing.branch_id, name=projection.branch_name, city=projection.branch_city),
        price=PublicPriceOut(
            amount=projection.price_amount,
            currency=projection.price_currency,
            tax_included=bool(projection.price_tax_included),
        )
        if projection.price_amount is not None
        else None,
        availability=projection.availability,
        collection_enabled=listing.collection_enabled,
        delivery_enabled=listing.delivery_enabled,
    )
    return out.model_dump(by_alias=True, mode="json")


@router.get("/medicines", summary="Search medicine offers")
async def search_medicines(
    request: Request,
    service: Annotated[MarketplaceQueryService, Depends(get_marketplace_query_service)],
    rate_limiter: Annotated[RateLimiter, Depends(get_rate_limiter)],
    query: str | None = None,
    prescription_required: bool | None = Query(default=None, alias="prescriptionRequired"),
    pharmacy_id: uuid.UUID | None = Query(default=None, alias="pharmacyId"),
    branch_id: uuid.UUID | None = Query(default=None, alias="branchId"),
    collection: bool | None = None,
    delivery: bool | None = None,
    currency: str | None = None,
    page: int = Query(default=0, ge=0),
    size: int = Query(default=20, ge=1, le=100),
):
    client_host = request.client.host if request.client else "unknown"
    await rate_limiter.enforce("pharmacy_marketplace_search", client_host)
    offers, total = await service.search_offers(
        query=query,
        prescription_required=prescription_required,
        pharmacy_id=pharmacy_id,
        branch_id=branch_id,
        collection=collection,
        delivery=delivery,
        currency=currency,
        page=page,
        size=size,
    )
    total_pages = (total + size - 1) // size if size else 0
    return success(
        {
            "content": [_offer_out(o) for o in offers],
            "page": page,
            "size": size,
            "totalElements": total,
            "totalPages": total_pages,
        }
    )


@router.get("/listings/{listing_id}", summary="Get listing detail")
async def get_listing_detail(
    listing_id: uuid.UUID, service: Annotated[MarketplaceQueryService, Depends(get_marketplace_query_service)]
):
    projection = await service.get_listing_detail(listing_id)
    if projection is None:
        raise PharmacyError.for_code("PHARMACY_MARKETPLACE_LISTING_NOT_AVAILABLE")
    return success(_offer_out(projection))


@router.get("/medications/{catalogue_item_id}/offers", summary="Compare branch offers")
async def compare_offers(
    catalogue_item_id: uuid.UUID, service: Annotated[MarketplaceQueryService, Depends(get_marketplace_query_service)]
):
    offers = await service.compare_offers(catalogue_item_id)
    return success([_offer_out(o) for o in offers])
