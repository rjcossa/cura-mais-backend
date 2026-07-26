"""Aggregates every Screening Runtime route file into a single router
mounted by `app.main` under `settings.api_v1_prefix`.
"""

from __future__ import annotations

from fastapi import APIRouter

from app.modules.screening_runtime.api import (
    answer_routes,
    assignment_routes,
    progress_routes,
    session_routes,
    submission_routes,
    upload_routes,
)

screening_runtime_router = APIRouter()

screening_runtime_router.include_router(assignment_routes.internal_router)
screening_runtime_router.include_router(assignment_routes.router)
screening_runtime_router.include_router(session_routes.router)
screening_runtime_router.include_router(answer_routes.router)
screening_runtime_router.include_router(upload_routes.router)
screening_runtime_router.include_router(progress_routes.router)
screening_runtime_router.include_router(submission_routes.router)
