"""Aggregates every Pharmacies module route file into a single router
mounted by `app.main` under `settings.api_v1_prefix`.
"""

from __future__ import annotations

from fastapi import APIRouter

from app.modules.pharmacies.api import back_office_routes, listing_routes, pharmacy_routes, public_marketplace_routes

pharmacies_router = APIRouter()

pharmacies_router.include_router(pharmacy_routes.router)
pharmacies_router.include_router(listing_routes.router)
pharmacies_router.include_router(public_marketplace_routes.router)
pharmacies_router.include_router(back_office_routes.pharmacy_router)
pharmacies_router.include_router(back_office_routes.listing_router)
