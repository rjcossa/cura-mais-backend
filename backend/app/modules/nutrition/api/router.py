"""Aggregates every Nutrition module route file into a single router
mounted by `app.main` under `settings.api_v1_prefix`.
"""

from __future__ import annotations

from fastapi import APIRouter

from app.modules.nutrition.api import (
    assessment_routes,
    backoffice_routes,
    calculation_routes,
    engagement_routes,
    goal_routes,
    measurement_routes,
    patient_routes,
    plan_routes,
    recipe_routes,
)

nutrition_router = APIRouter()

nutrition_router.include_router(engagement_routes.router)
nutrition_router.include_router(assessment_routes.router)
nutrition_router.include_router(goal_routes.router)
nutrition_router.include_router(measurement_routes.router)
# Calculations span two prefixes (spec 13.7 is engagement-scoped, 13.8 is
# calculation-id-scoped), so that module exports two routers rather than one.
nutrition_router.include_router(calculation_routes.engagement_router)
nutrition_router.include_router(calculation_routes.calculation_router)
nutrition_router.include_router(patient_routes.router)
# Plans span two prefixes too: engagement-scoped creation/listing, and
# plan-scoped everything else (see plan_routes.py's docstring).
nutrition_router.include_router(plan_routes.engagement_router)
nutrition_router.include_router(plan_routes.plan_router)
# Recipes also span two prefixes: professional authoring under
# `/nutrition/recipes` and the moderation queue under
# `/back-office/nutrition/recipes`.
nutrition_router.include_router(recipe_routes.router)
nutrition_router.include_router(recipe_routes.backoffice_router)
nutrition_router.include_router(backoffice_routes.router)
