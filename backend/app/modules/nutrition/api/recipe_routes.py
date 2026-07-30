"""Recipe authoring, versioning, and moderation APIs (Nutrition spec
section 15) — the second half of Iteration 3.

Two routers, because the two audiences are genuinely different: a
nutritionist authors and publishes their own recipes under
`/nutrition/recipes`, and a back-office approver moderates
platform-visibility submissions under `/back-office/nutrition/recipes`.
Splitting them keeps the moderation queue out of the professional-facing
surface entirely, rather than relying on a permission check to hide a route
that is right next door.

Object-level authorisation lives in `application/recipe_service.py`, not
here — the permission codes below gate whether a caller's *role* may ever
call the endpoint, and the service decides whether *this* recipe is theirs.
Same two-layer split `api/engagement_routes.py` documents.

**No new permission codes.** Every professional-side route reuses spec
6.1's single `NUTRITION_RECIPE_MANAGE_SELF`, including the reads:
the spec grants no separate recipe read/publish codes, and inventing them
would make the API look more finely authorised than it is while the real
boundary — "is this recipe yours, or published platform-wide" — is the
service's object-level check either way. Moderation reuses spec 24.2's
`NUTRITION_PLAN_TEMPLATE_MODERATE`, which was declared in session 1 and
unreachable until now. Same reasoning session 3 used for reusing
`NUTRITION_ENGAGEMENT_UPDATE_SELF` to run a calculation.
"""

from __future__ import annotations

import datetime
import uuid
from typing import Annotated

from fastapi import APIRouter, Header, Query

from app.core.envelope import ErrorEnvelope, success
from app.modules.identity.api.deps import CurrentAuth
from app.modules.identity.domain.enums import PermissionCode
from app.modules.nutrition.api.deps import DbSession, RecipeServiceDep, flush_and_refresh, require_permission
from app.modules.nutrition.api.dto import recipe_out, recipe_version_out
from app.modules.nutrition.application.schemas import (
    AddRecipeIngredientRequest,
    CreateRecipeRequest,
    ModerateRecipeRequest,
    UpdateRecipeDraftRequest,
)
from app.modules.nutrition.domain.exceptions import NutritionError

router = APIRouter(prefix="/nutrition/recipes", tags=["Nutrition — Recipes"], responses={401: {"model": ErrorEnvelope}})
backoffice_router = APIRouter(
    prefix="/back-office/nutrition/recipes",
    tags=["Nutrition — Back Office"],
    responses={401: {"model": ErrorEnvelope}},
)

IfMatch = Annotated[str | None, Header(alias="If-Match")]


def _expected_version(if_match: str | None) -> int | None:
    """A present-but-malformed `If-Match` is rejected rather than ignored —
    silently dropping it would turn a caller's concurrency guard into an
    unguarded write. Same helper Orders' seller routes use.
    """
    if not if_match:
        return None
    candidate = if_match.strip()
    if candidate.startswith("W/"):
        candidate = candidate[2:]
    try:
        return int(candidate.strip('"'))
    except ValueError as exc:
        raise NutritionError.for_code(
            "NUTRITION_RESOURCE_VERSION_CONFLICT",
            message="The If-Match header must contain the recipe version's version number.",
            details={"ifMatch": if_match},
        ) from exc


def _now() -> datetime.datetime:
    return datetime.datetime.now(datetime.UTC)


@router.post("", summary="Create a recipe (with its first draft version)")
async def create_recipe(
    body: CreateRecipeRequest,
    auth: CurrentAuth,
    db: DbSession,
    service: RecipeServiceDep,
):
    require_permission(auth, PermissionCode.NUTRITION_RECIPE_MANAGE_SELF.value)
    recipe, version = await service.create_recipe(
        owner_user_id=auth.user.id,
        title=body.title,
        summary=body.summary,
        cuisine_code=body.cuisine_code,
        tags=body.tags,
        visibility_scope=body.visibility_scope,
        servings=body.servings,
        serving_size_value=body.serving_size_value,
        serving_size_unit_code=body.serving_size_unit_code,
        preparation_time_minutes=body.preparation_time_minutes,
        method_steps=body.method_steps,
        now=_now(),
    )
    await flush_and_refresh(db, recipe, version)
    return success(recipe_out(recipe, [version]).model_dump(by_alias=True, mode="json"))


@router.get("", summary="List my recipes")
async def list_my_recipes(
    auth: CurrentAuth,
    service: RecipeServiceDep,
    status: Annotated[str | None, Query()] = None,
    page: Annotated[int, Query(ge=0)] = 0,
    size: Annotated[int, Query(ge=1, le=100)] = 20,
):
    require_permission(auth, PermissionCode.NUTRITION_RECIPE_MANAGE_SELF.value)
    recipes, total = await service.list_my_recipes(owner_user_id=auth.user.id, status=status, page=page, size=size)
    return success(
        {
            "recipes": [recipe_out(recipe, []).model_dump(by_alias=True, mode="json") for recipe in recipes],
            "meta": {"page": page, "size": size, "total": total},
        }
    )


@router.get("/{recipe_id}", summary="Get a recipe and its versions")
async def get_recipe(recipe_id: uuid.UUID, auth: CurrentAuth, service: RecipeServiceDep):
    require_permission(auth, PermissionCode.NUTRITION_RECIPE_MANAGE_SELF.value)
    recipe, versions = await service.get_recipe(recipe_id, actor_user_id=auth.user.id)
    return success(recipe_out(recipe, versions).model_dump(by_alias=True, mode="json"))


@router.get("/{recipe_id}/versions/{version_id}", summary="Get one recipe version with its ingredients")
async def get_recipe_version(
    recipe_id: uuid.UUID, version_id: uuid.UUID, auth: CurrentAuth, service: RecipeServiceDep
):
    require_permission(auth, PermissionCode.NUTRITION_RECIPE_MANAGE_SELF.value)
    version, ingredients = await service.get_version_with_ingredients(
        recipe_id, version_id, actor_user_id=auth.user.id
    )
    return success(recipe_version_out(version, ingredients).model_dump(by_alias=True, mode="json"))


@router.post("/{recipe_id}/versions", summary="Start a new draft version")
async def start_new_draft(recipe_id: uuid.UUID, auth: CurrentAuth, db: DbSession, service: RecipeServiceDep):
    """Copies the current version's ingredients forward, so editing a
    published recipe is an adjustment rather than a retype. At most one open
    draft per recipe (`NUTRITION_RECIPE_DRAFT_EXISTS`).
    """
    require_permission(auth, PermissionCode.NUTRITION_RECIPE_MANAGE_SELF.value)
    draft = await service.start_new_draft(recipe_id, actor_user_id=auth.user.id, now=_now())
    await flush_and_refresh(db, draft)
    _, ingredients = await service.get_version_with_ingredients(recipe_id, draft.id, actor_user_id=auth.user.id)
    return success(recipe_version_out(draft, ingredients).model_dump(by_alias=True, mode="json"))


@router.patch("/{recipe_id}/versions/{version_id}", summary="Update a draft version")
async def update_draft(
    recipe_id: uuid.UUID,
    version_id: uuid.UUID,
    body: UpdateRecipeDraftRequest,
    auth: CurrentAuth,
    db: DbSession,
    service: RecipeServiceDep,
    if_match: IfMatch = None,
):
    """Changing `servings` recomputes per-serving nutrients, so this is not
    a metadata-only update.
    """
    require_permission(auth, PermissionCode.NUTRITION_RECIPE_MANAGE_SELF.value)
    version = await service.update_draft(
        recipe_id,
        version_id,
        actor_user_id=auth.user.id,
        expected_version=_expected_version(if_match),
        servings=body.servings,
        serving_size_value=body.serving_size_value,
        serving_size_unit_code=body.serving_size_unit_code,
        preparation_time_minutes=body.preparation_time_minutes,
        method_steps=body.method_steps,
        now=_now(),
    )
    await flush_and_refresh(db, version)
    _, ingredients = await service.get_version_with_ingredients(recipe_id, version_id, actor_user_id=auth.user.id)
    return success(recipe_version_out(version, ingredients).model_dump(by_alias=True, mode="json"))


@router.post("/{recipe_id}/versions/{version_id}/ingredients", summary="Add an ingredient to a draft version")
async def add_ingredient(
    recipe_id: uuid.UUID,
    version_id: uuid.UUID,
    body: AddRecipeIngredientRequest,
    auth: CurrentAuth,
    db: DbSession,
    service: RecipeServiceDep,
):
    """Resolves the food against the Food Catalogue immediately and stores
    the snapshot, so the recipe's nutrients don't move when the catalogue
    is later revised. An inactive/recalled food or a quantity the catalogue
    can't convert for that food is refused here rather than becoming a
    silent zero.
    """
    require_permission(auth, PermissionCode.NUTRITION_RECIPE_MANAGE_SELF.value)
    await service.add_ingredient(
        recipe_id,
        version_id,
        actor_user_id=auth.user.id,
        food_catalogue_item_id=body.food_catalogue_item_id,
        quantity=body.quantity,
        quantity_unit_code=body.quantity_unit_code,
        preparation_note=body.preparation_note,
        is_optional=body.is_optional,
        now=_now(),
    )
    await db.flush()
    version, ingredients = await service.get_version_with_ingredients(
        recipe_id, version_id, actor_user_id=auth.user.id
    )
    return success(recipe_version_out(version, ingredients).model_dump(by_alias=True, mode="json"))


@router.delete(
    "/{recipe_id}/versions/{version_id}/ingredients/{ingredient_id}",
    summary="Remove an ingredient from a draft version",
)
async def remove_ingredient(
    recipe_id: uuid.UUID,
    version_id: uuid.UUID,
    ingredient_id: uuid.UUID,
    auth: CurrentAuth,
    db: DbSession,
    service: RecipeServiceDep,
):
    require_permission(auth, PermissionCode.NUTRITION_RECIPE_MANAGE_SELF.value)
    version = await service.remove_ingredient(
        recipe_id, version_id, ingredient_id, actor_user_id=auth.user.id, now=_now()
    )
    await flush_and_refresh(db, version)
    _, ingredients = await service.get_version_with_ingredients(recipe_id, version_id, actor_user_id=auth.user.id)
    return success(recipe_version_out(version, ingredients).model_dump(by_alias=True, mode="json"))


@router.post("/{recipe_id}/versions/{version_id}/publish", summary="Publish a draft version")
async def publish_version(
    recipe_id: uuid.UUID,
    version_id: uuid.UUID,
    auth: CurrentAuth,
    db: DbSession,
    service: RecipeServiceDep,
):
    """Direct publication, for a recipe that isn't platform-visible. A
    `PLATFORM` recipe must go through moderation instead — otherwise the
    queue would be optional, which is the same as not having one.
    """
    require_permission(auth, PermissionCode.NUTRITION_RECIPE_MANAGE_SELF.value)
    version = await service.publish(recipe_id, version_id, actor_user_id=auth.user.id, now=_now())
    await flush_and_refresh(db, version)
    _, ingredients = await service.get_version_with_ingredients(recipe_id, version_id, actor_user_id=auth.user.id)
    return success(recipe_version_out(version, ingredients).model_dump(by_alias=True, mode="json"))


@router.post("/{recipe_id}/versions/{version_id}/submit", summary="Submit a draft version for moderation")
async def submit_for_moderation(
    recipe_id: uuid.UUID,
    version_id: uuid.UUID,
    auth: CurrentAuth,
    db: DbSession,
    service: RecipeServiceDep,
):
    require_permission(auth, PermissionCode.NUTRITION_RECIPE_MANAGE_SELF.value)
    version = await service.submit_for_moderation(recipe_id, version_id, actor_user_id=auth.user.id, now=_now())
    await flush_and_refresh(db, version)
    _, ingredients = await service.get_version_with_ingredients(recipe_id, version_id, actor_user_id=auth.user.id)
    return success(recipe_version_out(version, ingredients).model_dump(by_alias=True, mode="json"))


@router.post("/{recipe_id}/archive", summary="Archive a recipe")
async def archive_recipe(recipe_id: uuid.UUID, auth: CurrentAuth, db: DbSession, service: RecipeServiceDep):
    require_permission(auth, PermissionCode.NUTRITION_RECIPE_MANAGE_SELF.value)
    recipe = await service.archive_recipe(recipe_id, actor_user_id=auth.user.id, now=_now())
    await flush_and_refresh(db, recipe)
    return success(recipe_out(recipe, []).model_dump(by_alias=True, mode="json"))


# --- back office --------------------------------------------------------------


@backoffice_router.get("/pending-moderation", summary="List recipe versions awaiting moderation")
async def list_pending_moderation(
    auth: CurrentAuth,
    service: RecipeServiceDep,
    page: Annotated[int, Query(ge=0)] = 0,
    size: Annotated[int, Query(ge=1, le=100)] = 20,
):
    require_permission(auth, PermissionCode.NUTRITION_PLAN_TEMPLATE_MODERATE.value)
    versions, total = await service.list_pending_moderation(page=page, size=size)
    return success(
        {
            "versions": [recipe_version_out(version, []).model_dump(by_alias=True, mode="json") for version in versions],
            "meta": {"page": page, "size": size, "total": total},
        }
    )


@backoffice_router.post("/{recipe_id}/versions/{version_id}/moderate", summary="Approve or reject a recipe version")
async def moderate_version(
    recipe_id: uuid.UUID,
    version_id: uuid.UUID,
    body: ModerateRecipeRequest,
    auth: CurrentAuth,
    db: DbSession,
    service: RecipeServiceDep,
):
    """Approval publishes the version (superseding whatever was published
    before); rejection records a reason the author can act on. Reuses
    `NUTRITION_PLAN_TEMPLATE_MODERATE` — spec 24.2's moderation permission,
    granted to `BACK_OFFICE_APPROVER` — which until now was declared but
    unreachable.
    """
    require_permission(auth, PermissionCode.NUTRITION_PLAN_TEMPLATE_MODERATE.value)
    version = await service.moderate(
        recipe_id,
        version_id,
        moderator_user_id=auth.user.id,
        decision=body.decision,
        reason_code=body.reason_code,
        comments=body.comments,
        now=_now(),
    )
    await flush_and_refresh(db, version)
    return success(recipe_version_out(version, []).model_dump(by_alias=True, mode="json"))
