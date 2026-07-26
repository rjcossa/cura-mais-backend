"""Aggregates every Screening Definitions module route file into a single
router mounted by `app.main` under `settings.api_v1_prefix`.
"""

from __future__ import annotations

from fastapi import APIRouter

from app.modules.screening_definitions.api import (
    approval_routes,
    evaluation_rule_routes,
    question_routes,
    scoring_routes,
    section_routes,
    template_routes,
    version_routes,
    visibility_rule_routes,
)

screening_definitions_router = APIRouter()

screening_definitions_router.include_router(template_routes.router)
screening_definitions_router.include_router(version_routes.router)
screening_definitions_router.include_router(section_routes.router)
screening_definitions_router.include_router(question_routes.router)
screening_definitions_router.include_router(visibility_rule_routes.router)
screening_definitions_router.include_router(scoring_routes.router)
screening_definitions_router.include_router(evaluation_rule_routes.router)
screening_definitions_router.include_router(approval_routes.router)
