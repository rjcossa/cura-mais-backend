"""FastAPI dependency wiring for the Nutrition module. Same rationale as
every other module's `api/deps.py`: each factory builds a fresh set of
repositories/adapters bound to the current request's `AsyncSession`.
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.exceptions import PermissionDeniedError
from app.modules.identity.api.deps import CurrentAuth
from app.modules.identity.application.identity_ports import IdentityQueryService
from app.modules.identity.infrastructure.repositories import (
    SqlAlchemyRoleRepository,
    SqlAlchemyUserRepository,
)
from app.modules.nutrition.application.assessment_service import NutritionAssessmentService
from app.modules.nutrition.application.calculation_service import NutritionCalculationService
from app.modules.nutrition.application.engagement_service import NutritionEngagementService
from app.modules.nutrition.application.goal_service import NutritionGoalService
from app.modules.nutrition.application.measurement_service import NutritionMeasurementService
from app.modules.nutrition.application.plan_service import NutritionPlanService
from app.modules.nutrition.application.recipe_service import NutritionRecipeService
from app.modules.nutrition.infrastructure.identity_adapter import IdentityAdapter
from app.modules.nutrition.infrastructure.providers_adapter import ProvidersAdapter
from app.modules.nutrition.infrastructure.repositories import (
    SqlAlchemyNutritionAssessmentFactRepository,
    SqlAlchemyNutritionAssessmentRepository,
    SqlAlchemyNutritionAuditRepository,
    SqlAlchemyNutritionCalculationRepository,
    SqlAlchemyNutritionEngagementMemberRepository,
    SqlAlchemyNutritionEngagementRepository,
    SqlAlchemyNutritionGoalRepository,
    SqlAlchemyNutritionMeasurementRepository,
    SqlAlchemyNutritionPlanRepository,
    SqlAlchemyNutritionPlanStructureRepository,
    SqlAlchemyNutritionPlanTargetRepository,
    SqlAlchemyNutritionPlanValidationRepository,
    SqlAlchemyNutritionPlanVersionRepository,
    SqlAlchemyNutritionRecipeIngredientRepository,
    SqlAlchemyNutritionRecipeRepository,
    SqlAlchemyNutritionRecipeVersionRepository,
    SqlAlchemyNutritionStatusHistoryRepository,
    SqlAlchemyOutboxRepository,
)
from app.modules.nutrition.infrastructure.screening_adapter import ScreeningAdapter
from app.modules.providers.application.provider_ports import ProviderQueryService
from app.modules.providers.infrastructure.repositories import (
    SqlAlchemyLocationRepository,
    SqlAlchemyProviderRepository,
    SqlAlchemyServiceRepository,
)
from app.shared.food_catalogue.port import get_food_catalogue_adapter

DbSession = Annotated[AsyncSession, Depends(get_db)]


async def flush_and_refresh(db: AsyncSession, *objects) -> None:
    """Call after a route mutates an already-persistent entity (not a
    fresh `add()`) and is about to serialize it in the response — required
    under async SQLAlchemy so `version`/`updated_at`/server-side defaults
    are current before the response is built.
    """
    await db.flush()
    for obj in objects:
        await db.refresh(obj)


def _repos(db: AsyncSession) -> dict:
    return {
        "engagements": SqlAlchemyNutritionEngagementRepository(db),
        "members": SqlAlchemyNutritionEngagementMemberRepository(db),
        "history": SqlAlchemyNutritionStatusHistoryRepository(db),
        "assessments": SqlAlchemyNutritionAssessmentRepository(db),
        "facts": SqlAlchemyNutritionAssessmentFactRepository(db),
        "goals": SqlAlchemyNutritionGoalRepository(db),
        "measurements": SqlAlchemyNutritionMeasurementRepository(db),
        "calculations": SqlAlchemyNutritionCalculationRepository(db),
        "audit": SqlAlchemyNutritionAuditRepository(db),
        "outbox": SqlAlchemyOutboxRepository(db),
    }


def _providers_adapter(db: AsyncSession) -> ProvidersAdapter:
    return ProvidersAdapter(
        ProviderQueryService(
            SqlAlchemyProviderRepository(db), SqlAlchemyServiceRepository(db), SqlAlchemyLocationRepository(db)
        )
    )


def _identity_adapter(db: AsyncSession) -> IdentityAdapter:
    return IdentityAdapter(IdentityQueryService(SqlAlchemyUserRepository(db), SqlAlchemyRoleRepository(db)))


def _screening_adapter(db: AsyncSession) -> ScreeningAdapter:
    return ScreeningAdapter(db)


def get_engagement_service(db: DbSession) -> NutritionEngagementService:
    r = _repos(db)
    return NutritionEngagementService(
        r["engagements"],
        r["members"],
        r["history"],
        r["audit"],
        r["outbox"],
        _providers_adapter(db),
        _identity_adapter(db),
    )


def get_assessment_service(db: DbSession) -> NutritionAssessmentService:
    r = _repos(db)
    return NutritionAssessmentService(
        r["assessments"],
        r["facts"],
        r["engagements"],
        r["members"],
        r["history"],
        r["audit"],
        r["outbox"],
        _screening_adapter(db),
    )


def get_goal_service(db: DbSession) -> NutritionGoalService:
    r = _repos(db)
    return NutritionGoalService(r["goals"], r["engagements"], r["members"], r["history"], r["audit"], r["outbox"])


def get_measurement_service(db: DbSession) -> NutritionMeasurementService:
    r = _repos(db)
    return NutritionMeasurementService(r["measurements"], r["engagements"], r["members"], r["audit"], r["outbox"])


def get_calculation_service(db: DbSession) -> NutritionCalculationService:
    r = _repos(db)
    return NutritionCalculationService(
        r["engagements"], r["members"], r["measurements"], r["calculations"], r["audit"], r["outbox"]
    )


def get_recipe_service(db: DbSession) -> NutritionRecipeService:
    return NutritionRecipeService(
        SqlAlchemyNutritionRecipeRepository(db),
        SqlAlchemyNutritionRecipeVersionRepository(db),
        SqlAlchemyNutritionRecipeIngredientRepository(db),
        SqlAlchemyOutboxRepository(db),
        _providers_adapter(db),
        get_food_catalogue_adapter(),
    )


def get_plan_service(db: DbSession) -> NutritionPlanService:
    r = _repos(db)
    return NutritionPlanService(
        SqlAlchemyNutritionPlanRepository(db),
        SqlAlchemyNutritionPlanVersionRepository(db),
        SqlAlchemyNutritionPlanStructureRepository(db),
        SqlAlchemyNutritionPlanTargetRepository(db),
        SqlAlchemyNutritionPlanValidationRepository(db),
        r["engagements"],
        r["members"],
        SqlAlchemyNutritionRecipeVersionRepository(db),
        r["calculations"],
        r["assessments"],
        r["facts"],
        r["history"],
        r["audit"],
        r["outbox"],
        get_food_catalogue_adapter(),
    )


RecipeServiceDep = Annotated[NutritionRecipeService, Depends(get_recipe_service)]
PlanServiceDep = Annotated[NutritionPlanService, Depends(get_plan_service)]


def require_permission(auth: CurrentAuth, code: str) -> None:
    if code not in auth.claims.permissions:
        raise PermissionDeniedError()


async def require_provider_id(auth: CurrentAuth, db: DbSession) -> uuid.UUID:
    provider = await _providers_adapter(db).get_by_user_id(auth.user.id)
    if provider is None:
        raise PermissionDeniedError("No provider profile exists for this account.")
    return provider.id


CurrentProviderId = Annotated[uuid.UUID, Depends(require_provider_id)]


__all__ = [
    "CurrentProviderId",
    "DbSession",
    "PlanServiceDep",
    "RecipeServiceDep",
    "flush_and_refresh",
    "get_assessment_service",
    "get_calculation_service",
    "get_engagement_service",
    "get_goal_service",
    "get_measurement_service",
    "get_plan_service",
    "get_recipe_service",
    "require_permission",
    "require_provider_id",
]
