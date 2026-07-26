"""Aggregates every Screening evaluation module route file into a single
router mounted by `app.main` under `settings.api_v1_prefix`.
"""

from __future__ import annotations

from fastapi import APIRouter

from app.modules.screening.api import (
    backoffice_routes,
    emergency_ack_routes,
    provider_review_routes,
    reference_routes,
    result_routes,
)

screening_router = APIRouter()

screening_router.include_router(result_routes.router)
screening_router.include_router(emergency_ack_routes.router)
screening_router.include_router(provider_review_routes.router)
screening_router.include_router(backoffice_routes.router)
screening_router.include_router(reference_routes.router)
