"""Recipe authoring, versioning, nutrient aggregation, and moderation
(Nutrition spec section 15, 19.6's `calculateRecipeNutrition`, 23.9) —
the second half of Iteration 3.

The whole design turns on one rule: **only a `DRAFT` version is mutable.**
Ingredients, servings, and method can change there and nowhere else, and
every such change immediately recomputes the version's `nutrient_summary`
from the Food Catalogue. That is what makes the numbers on a `PUBLISHED`
version trustworthy — they are not a cache that might be stale, they are
the values computed from exactly the ingredient rows the version froze
with, at the catalogue versions it froze with.

Editing a published recipe means starting a *new* draft
(`start_new_draft`), which copies the published version's ingredients
forward. Publishing that draft supersedes the previous version rather than
replacing it, so a recipe already handed to a patient keeps saying what it
said. A partial unique index (`ux_nutrition_recipe_open_draft`) allows at
most one open draft per recipe, so two parallel "start a new draft" calls
can't each produce one and have the second publish silently discard the
first's work.

Three further decisions worth knowing before changing this:

- **The catalogue is consulted at write time, snapshotted, and never
  re-read.** `food_snapshot`, `food_catalogue_version`, and
  `canonical_quantity_g` are captured when an ingredient is added or the
  version is recomputed. A published recipe therefore does not silently
  change its nutrients when the catalogue is revised — the same reason
  `nutrition_calculation_records` keeps `input_snapshot`.
- **An unconvertible quantity is stored, not rejected outright.** The
  ingredient is added with `canonical_quantity_g = NULL` only when the
  catalogue genuinely can't convert it, which this build refuses up front
  (`NUTRITION_FOOD_UNIT_NOT_CONVERTIBLE`) — so in practice the NULL path is
  reachable only for a version whose food was recalled or whose measure was
  withdrawn *after* the ingredient was added. Aggregation then returns
  `NOT_CALCULABLE` naming the ingredient, and `publish` refuses. Never a
  silent zero (spec 21.6).
- **Moderation applies only to `PLATFORM` visibility.** A `PRIVATE` recipe
  publishes straight from `DRAFT`: there is nobody but its author to
  protect, and forcing a back-office queue in front of a nutritionist's own
  private notes would be ceremony, not safety. A recipe asking to be seen
  platform-wide goes `DRAFT -> PENDING_MODERATION -> PUBLISHED|REJECTED`.
"""

from __future__ import annotations

import datetime
import uuid
from decimal import Decimal

from app.modules.nutrition.domain.enums import (
    MUTABLE_RECIPE_VERSION_STATUSES,
    RecipeModerationDecision,
    RecipeStatus,
    RecipeVersionStatus,
    RecipeVisibilityScope,
)
from app.modules.nutrition.domain.events import NutritionEvent
from app.modules.nutrition.domain.exceptions import NutritionError
from app.modules.nutrition.domain.models import (
    NutritionRecipeIngredient,
    NutritionRecipeTemplate,
    NutritionRecipeVersion,
)
from app.modules.nutrition.domain.recipe_nutrients import (
    IngredientQuantity,
    aggregate,
)
from app.shared.food_catalogue.port import FoodCataloguePort

_CANONICAL_UNIT = "G"


class NutritionRecipeService:
    def __init__(
        self,
        recipes,
        recipe_versions,
        recipe_ingredients,
        outbox,
        providers,
        catalogue: FoodCataloguePort,
    ) -> None:
        self._recipes = recipes
        self._versions = recipe_versions
        self._ingredients = recipe_ingredients
        self._outbox = outbox
        self._providers = providers
        self._catalogue = catalogue

    # --- template + draft lifecycle -----------------------------------------

    async def create_recipe(
        self,
        *,
        owner_user_id: uuid.UUID,
        title: str,
        summary: str | None,
        cuisine_code: str | None,
        tags: list[str],
        visibility_scope: str,
        servings: Decimal,
        serving_size_value: Decimal | None,
        serving_size_unit_code: str | None,
        preparation_time_minutes: int | None,
        method_steps: list,
        now: datetime.datetime,
    ) -> tuple[NutritionRecipeTemplate, NutritionRecipeVersion]:
        """Creates the template and its version 1 `DRAFT` in one call.

        A template with no version would be an unusable shell — there is no
        API that could do anything with it — so the two are never separated.
        """
        provider = await self._require_authorised_nutritionist(owner_user_id)

        recipe = NutritionRecipeTemplate(
            recipe_number=await self._recipes.next_number(now=now),
            owner_provider_id=provider.id,
            owner_user_id=owner_user_id,
            title=title,
            summary=summary,
            cuisine_code=cuisine_code,
            tags=list(tags),
            status=RecipeStatus.ACTIVE.value,
            visibility_scope=visibility_scope,
            created_by=owner_user_id,
        )
        await self._recipes.add(recipe)

        version = NutritionRecipeVersion(
            recipe_id=recipe.id,
            version_number=1,
            status=RecipeVersionStatus.DRAFT.value,
            servings=servings,
            serving_size_value=serving_size_value,
            serving_size_unit_code=serving_size_unit_code,
            preparation_time_minutes=preparation_time_minutes,
            method_steps=list(method_steps),
            created_by=owner_user_id,
        )
        await self._versions.add(version)
        recipe.current_version_id = version.id

        await self._outbox.enqueue(
            NutritionEvent.RECIPE_CREATED,
            {"recipeId": str(recipe.id), "recipeVersionId": str(version.id), "versionNumber": 1},
            aggregate_id=recipe.id,
            aggregate_type="NutritionRecipe",
        )
        return recipe, version

    async def start_new_draft(
        self, recipe_id: uuid.UUID, *, actor_user_id: uuid.UUID, now: datetime.datetime
    ) -> NutritionRecipeVersion:
        """Opens the next draft, copying the current version's ingredients
        forward so editing a published recipe means adjusting it, not
        retyping it.

        The copy is of the *stored snapshots*, not a fresh catalogue lookup:
        starting a draft shouldn't silently restate the recipe under a newer
        catalogue. `recompute` (which every subsequent edit triggers) is
        what deliberately refreshes it.
        """
        recipe = await self._require_owned_recipe(recipe_id, actor_user_id=actor_user_id, for_update=True)
        if await self._versions.get_open_draft(recipe.id) is not None:
            raise NutritionError.for_code("NUTRITION_RECIPE_DRAFT_EXISTS")

        source = await self._versions.get_by_id(recipe.current_version_id) if recipe.current_version_id else None
        draft = NutritionRecipeVersion(
            recipe_id=recipe.id,
            version_number=await self._versions.next_version_number(recipe.id),
            status=RecipeVersionStatus.DRAFT.value,
            servings=source.servings if source else Decimal("1"),
            serving_size_value=source.serving_size_value if source else None,
            serving_size_unit_code=source.serving_size_unit_code if source else None,
            preparation_time_minutes=source.preparation_time_minutes if source else None,
            method_steps=list(source.method_steps) if source else [],
            created_by=actor_user_id,
        )
        await self._versions.add(draft)

        if source is not None:
            await self._ingredients.add_many(
                [
                    NutritionRecipeIngredient(
                        recipe_version_id=draft.id,
                        sequence_number=ingredient.sequence_number,
                        food_catalogue_item_id=ingredient.food_catalogue_item_id,
                        food_catalogue_version=ingredient.food_catalogue_version,
                        food_snapshot=ingredient.food_snapshot,
                        quantity=ingredient.quantity,
                        quantity_unit_code=ingredient.quantity_unit_code,
                        canonical_quantity_g=ingredient.canonical_quantity_g,
                        preparation_note=ingredient.preparation_note,
                        is_optional=ingredient.is_optional,
                        nutrient_contribution=ingredient.nutrient_contribution,
                        allergens=list(ingredient.allergens),
                    )
                    for ingredient in await self._ingredients.list_for_version(source.id)
                ]
            )
            await self._recompute(draft)

        recipe.current_version_id = draft.id
        await self._outbox.enqueue(
            NutritionEvent.RECIPE_DRAFTED,
            {"recipeId": str(recipe.id), "recipeVersionId": str(draft.id), "versionNumber": draft.version_number},
            aggregate_id=recipe.id,
            aggregate_type="NutritionRecipe",
        )
        return draft

    async def update_draft(
        self,
        recipe_id: uuid.UUID,
        version_id: uuid.UUID,
        *,
        actor_user_id: uuid.UUID,
        expected_version: int | None,
        servings: Decimal | None,
        serving_size_value: Decimal | None,
        serving_size_unit_code: str | None,
        preparation_time_minutes: int | None,
        method_steps: list | None,
        now: datetime.datetime,
    ) -> NutritionRecipeVersion:
        _, draft = await self._require_draft(recipe_id, version_id, actor_user_id=actor_user_id)
        if expected_version is not None and draft.version != expected_version:
            raise NutritionError.for_code("NUTRITION_RESOURCE_VERSION_CONFLICT")

        if servings is not None:
            draft.servings = servings
        if serving_size_value is not None:
            draft.serving_size_value = serving_size_value
        if serving_size_unit_code is not None:
            draft.serving_size_unit_code = serving_size_unit_code
        if preparation_time_minutes is not None:
            draft.preparation_time_minutes = preparation_time_minutes
        if method_steps is not None:
            draft.method_steps = list(method_steps)

        # Servings feeds per-serving values directly, so any edit has to
        # recompute — not just an ingredient change.
        await self._recompute(draft)
        return draft

    # --- ingredients ---------------------------------------------------------

    async def add_ingredient(
        self,
        recipe_id: uuid.UUID,
        version_id: uuid.UUID,
        *,
        actor_user_id: uuid.UUID,
        food_catalogue_item_id: uuid.UUID,
        quantity: Decimal,
        quantity_unit_code: str,
        preparation_note: str | None,
        is_optional: bool,
        now: datetime.datetime,
    ) -> NutritionRecipeIngredient:
        """Resolves the food against the catalogue *now* and stores the
        result, rather than storing a reference to be resolved later.

        An inactive or recalled food is refused up front
        (`NUTRITION_FOOD_NOT_AVAILABLE`), and so is a quantity the catalogue
        can't convert to grams for this food
        (`NUTRITION_FOOD_UNIT_NOT_CONVERTIBLE`) — a "1 cup of chicken breast"
        line would otherwise sit in a recipe contributing nothing, which is
        exactly the silent-zero failure spec 21.6 forbids.
        """
        _, draft = await self._require_draft(recipe_id, version_id, actor_user_id=actor_user_id)

        existing = await self._ingredients.list_for_version(draft.id)
        if any(ingredient.food_catalogue_item_id == food_catalogue_item_id for ingredient in existing):
            raise NutritionError.for_code("NUTRITION_RECIPE_INGREDIENT_DUPLICATE")

        food = await self._catalogue.get_food(food_catalogue_item_id)
        if food is None:
            raise NutritionError.for_code("NUTRITION_FOOD_NOT_FOUND")
        if not await self._catalogue.is_food_active(food_catalogue_item_id):
            raise NutritionError.for_code(
                "NUTRITION_FOOD_NOT_AVAILABLE",
                details={"foodItemId": str(food_catalogue_item_id), "recalled": food.recalled},
            )

        grams = await self._catalogue.convert_quantity(
            food_catalogue_item_id,
            quantity=quantity,
            from_unit_code=quantity_unit_code,
            to_unit_code=_CANONICAL_UNIT,
        )
        if grams is None:
            raise NutritionError.for_code(
                "NUTRITION_FOOD_UNIT_NOT_CONVERTIBLE",
                details={
                    "foodItemId": str(food_catalogue_item_id),
                    "unitCode": quantity_unit_code,
                    "knownMeasures": sorted(food.measure_conversions),
                },
            )

        ingredient = NutritionRecipeIngredient(
            recipe_version_id=draft.id,
            sequence_number=await self._ingredients.next_sequence_number(draft.id),
            food_catalogue_item_id=food.id,
            food_catalogue_version=food.catalogue_version,
            food_snapshot={
                "foodCode": food.food_code,
                "name": food.name,
                "foodGroup": food.food_group,
                "referenceQuantity": str(food.reference_quantity),
                "referenceUnitCode": food.reference_unit_code,
                "nutrientsPerReference": {code: str(value) for code, value in sorted(food.nutrients.items())},
                "allergens": sorted(food.allergens),
            },
            quantity=quantity,
            quantity_unit_code=quantity_unit_code.upper(),
            canonical_quantity_g=grams,
            preparation_note=preparation_note,
            is_optional=is_optional,
            allergens=sorted(food.allergens),
        )
        await self._ingredients.add(ingredient)
        await self._recompute(draft)
        return ingredient

    async def remove_ingredient(
        self,
        recipe_id: uuid.UUID,
        version_id: uuid.UUID,
        ingredient_id: uuid.UUID,
        *,
        actor_user_id: uuid.UUID,
        now: datetime.datetime,
    ) -> NutritionRecipeVersion:
        _, draft = await self._require_draft(recipe_id, version_id, actor_user_id=actor_user_id)
        ingredient = await self._ingredients.get_by_id(ingredient_id)
        if ingredient is None or ingredient.recipe_version_id != draft.id:
            raise NutritionError.for_code("NUTRITION_RECIPE_INGREDIENT_NOT_FOUND")
        await self._ingredients.remove(ingredient)
        await self._recompute(draft)
        return draft

    # --- publication and moderation -----------------------------------------

    async def submit_for_moderation(
        self, recipe_id: uuid.UUID, version_id: uuid.UUID, *, actor_user_id: uuid.UUID, now: datetime.datetime
    ) -> NutritionRecipeVersion:
        """`DRAFT -> PENDING_MODERATION`, for `PLATFORM` visibility only."""
        recipe, draft = await self._require_draft(recipe_id, version_id, actor_user_id=actor_user_id)
        if recipe.visibility_scope != RecipeVisibilityScope.PLATFORM.value:
            raise NutritionError.for_code(
                "NUTRITION_RECIPE_MODERATION_NOT_REQUIRED",
                details={"visibilityScope": recipe.visibility_scope, "hint": "Publish it directly instead."},
            )
        self._require_calculable(draft)

        draft.status = RecipeVersionStatus.PENDING_MODERATION.value
        draft.submitted_at = now
        draft.submitted_by = actor_user_id
        await self._outbox.enqueue(
            NutritionEvent.RECIPE_SUBMITTED_FOR_MODERATION,
            {"recipeId": str(recipe.id), "recipeVersionId": str(draft.id)},
            aggregate_id=recipe.id,
            aggregate_type="NutritionRecipe",
        )
        return draft

    async def moderate(
        self,
        recipe_id: uuid.UUID,
        version_id: uuid.UUID,
        *,
        moderator_user_id: uuid.UUID,
        decision: str,
        reason_code: str | None,
        comments: str | None,
        now: datetime.datetime,
    ) -> NutritionRecipeVersion:
        """Back-office approval or rejection of a platform-visible recipe.

        Not owner-scoped, unlike everything above — a moderator is by
        definition not the author. The permission check
        (`NUTRITION_PLAN_TEMPLATE_MODERATE`) is the gate here, and it is
        granted only to `BACK_OFFICE_APPROVER`.
        """
        recipe = await self._recipes.get_by_id_for_update(recipe_id)
        if recipe is None:
            raise NutritionError.for_code("NUTRITION_RECIPE_NOT_FOUND")
        version = await self._versions.get_by_id_for_update(version_id)
        if version is None or version.recipe_id != recipe.id:
            raise NutritionError.for_code("NUTRITION_RECIPE_VERSION_NOT_FOUND")
        if version.status != RecipeVersionStatus.PENDING_MODERATION.value:
            raise NutritionError.for_code(
                "NUTRITION_RECIPE_STATE_INVALID",
                details={"status": version.status, "allowedFrom": [RecipeVersionStatus.PENDING_MODERATION.value]},
            )

        version.moderated_at = now
        version.moderated_by = moderator_user_id
        version.moderation_reason_code = reason_code
        version.moderation_comments = comments

        if decision == RecipeModerationDecision.REJECT.value:
            if not reason_code:
                raise NutritionError.for_code(
                    "NUTRITION_RECIPE_STATE_INVALID", message="A rejection requires a reason code."
                )
            version.status = RecipeVersionStatus.REJECTED.value
            await self._outbox.enqueue(
                NutritionEvent.RECIPE_MODERATION_REJECTED,
                {"recipeId": str(recipe.id), "recipeVersionId": str(version.id), "reasonCode": reason_code},
                aggregate_id=recipe.id,
                aggregate_type="NutritionRecipe",
            )
            return version

        self._require_calculable(version)
        await self._publish(recipe, version, actor_user_id=moderator_user_id, now=now)
        return version

    async def publish(
        self, recipe_id: uuid.UUID, version_id: uuid.UUID, *, actor_user_id: uuid.UUID, now: datetime.datetime
    ) -> NutritionRecipeVersion:
        """Direct publication, for a recipe that isn't platform-visible.

        A `PLATFORM` recipe is refused here and sent through
        `submit_for_moderation` instead — otherwise the moderation queue
        would be optional, which is the same as not having one.
        """
        recipe, draft = await self._require_draft(recipe_id, version_id, actor_user_id=actor_user_id)
        if recipe.visibility_scope == RecipeVisibilityScope.PLATFORM.value:
            raise NutritionError.for_code(
                "NUTRITION_RECIPE_STATE_INVALID",
                message="A platform-visible recipe must be submitted for moderation before publication.",
                details={"visibilityScope": recipe.visibility_scope},
            )
        self._require_calculable(draft)
        await self._publish(recipe, draft, actor_user_id=actor_user_id, now=now)
        return draft

    async def archive_recipe(
        self, recipe_id: uuid.UUID, *, actor_user_id: uuid.UUID, now: datetime.datetime
    ) -> NutritionRecipeTemplate:
        recipe = await self._require_owned_recipe(recipe_id, actor_user_id=actor_user_id, for_update=True)
        if recipe.status == RecipeStatus.ARCHIVED.value:
            return recipe
        recipe.status = RecipeStatus.ARCHIVED.value
        recipe.archived_at = now
        await self._outbox.enqueue(
            NutritionEvent.RECIPE_ARCHIVED,
            {"recipeId": str(recipe.id)},
            aggregate_id=recipe.id,
            aggregate_type="NutritionRecipe",
        )
        return recipe

    # --- reads ---------------------------------------------------------------

    async def get_recipe(
        self, recipe_id: uuid.UUID, *, actor_user_id: uuid.UUID
    ) -> tuple[NutritionRecipeTemplate, list[NutritionRecipeVersion]]:
        """Readable by the owner always, and by anyone once a version is
        published platform-wide.

        A private recipe belonging to somebody else raises
        `NUTRITION_RECIPE_NOT_FOUND` (404), not 403 — the same
        404-before-403 rule `application/access.py` applies to engagements,
        for the same anti-enumeration reason (spec 26).
        """
        recipe = await self._recipes.get_by_id(recipe_id)
        if recipe is None:
            raise NutritionError.for_code("NUTRITION_RECIPE_NOT_FOUND")
        readable = recipe.owner_user_id == actor_user_id or (
            recipe.visibility_scope == RecipeVisibilityScope.PLATFORM.value
            and recipe.published_version_id is not None
        )
        if not readable:
            raise NutritionError.for_code("NUTRITION_RECIPE_NOT_FOUND")
        return recipe, await self._versions.list_for_recipe(recipe.id)

    async def get_version_with_ingredients(
        self, recipe_id: uuid.UUID, version_id: uuid.UUID, *, actor_user_id: uuid.UUID
    ) -> tuple[NutritionRecipeVersion, list[NutritionRecipeIngredient]]:
        recipe, _ = await self.get_recipe(recipe_id, actor_user_id=actor_user_id)
        version = await self._versions.get_by_id(version_id)
        if version is None or version.recipe_id != recipe.id:
            raise NutritionError.for_code("NUTRITION_RECIPE_VERSION_NOT_FOUND")
        return version, await self._ingredients.list_for_version(version.id)

    async def list_my_recipes(
        self, *, owner_user_id: uuid.UUID, status: str | None, page: int, size: int
    ) -> tuple[list[NutritionRecipeTemplate], int]:
        provider = await self._require_authorised_nutritionist(owner_user_id)
        return await self._recipes.search(
            owner_provider_id=provider.id, status=status, page=page, size=size
        )

    async def list_pending_moderation(self, *, page: int, size: int) -> tuple[list[NutritionRecipeVersion], int]:
        return await self._versions.list_pending_moderation(page=page, size=size)

    # --- internals -----------------------------------------------------------

    async def _publish(
        self,
        recipe: NutritionRecipeTemplate,
        version: NutritionRecipeVersion,
        *,
        actor_user_id: uuid.UUID,
        now: datetime.datetime,
    ) -> None:
        previous_id = recipe.published_version_id
        if previous_id is not None and previous_id != version.id:
            previous = await self._versions.get_by_id_for_update(previous_id)
            if previous is not None and previous.status == RecipeVersionStatus.PUBLISHED.value:
                # Superseded, not archived or deleted: a recipe already
                # handed to a patient has to keep saying what it said.
                previous.status = RecipeVersionStatus.SUPERSEDED.value
                previous.superseded_by_version_id = version.id

        version.status = RecipeVersionStatus.PUBLISHED.value
        version.published_at = now
        recipe.published_version_id = version.id
        recipe.current_version_id = version.id

        await self._outbox.enqueue(
            NutritionEvent.RECIPE_VERSION_PUBLISHED,
            {
                "recipeId": str(recipe.id),
                "recipeVersionId": str(version.id),
                "versionNumber": version.version_number,
                "supersededVersionId": str(previous_id) if previous_id and previous_id != version.id else None,
            },
            aggregate_id=recipe.id,
            aggregate_type="NutritionRecipe",
        )

    async def _recompute(self, version: NutritionRecipeVersion) -> None:
        """Re-runs aggregation over this draft's current ingredient rows and
        writes the result back onto the version and each ingredient.

        Reads the *stored* snapshots rather than the catalogue: the
        catalogue was already consulted when each ingredient was added, and
        re-reading here would make an unrelated edit (say, servings) quietly
        restate every nutrient under a newer catalogue.
        """
        ingredients = await self._ingredients.list_for_version(version.id)
        outcome = aggregate(
            [self._to_quantity(ingredient) for ingredient in ingredients],
            servings=Decimal(str(version.servings)),
        )

        version.nutrient_summary = outcome.summary_snapshot()
        version.computation_snapshot = outcome.computation_snapshot()
        version.allergen_summary = outcome.allergens

        contributions = {row["ingredientId"]: row["contribution"] for row in outcome.per_ingredient}
        for ingredient in ingredients:
            ingredient.nutrient_contribution = contributions.get(str(ingredient.id), {})

    @staticmethod
    def _to_quantity(ingredient: NutritionRecipeIngredient) -> IngredientQuantity:
        snapshot = ingredient.food_snapshot or {}
        raw_nutrients = snapshot.get("nutrientsPerReference")
        reference = snapshot.get("referenceQuantity")
        return IngredientQuantity(
            ingredient_id=str(ingredient.id),
            food_item_id=str(ingredient.food_catalogue_item_id),
            food_name=snapshot.get("name", ""),
            food_catalogue_version=ingredient.food_catalogue_version,
            quantity=Decimal(str(ingredient.quantity)),
            quantity_unit_code=ingredient.quantity_unit_code,
            grams=Decimal(str(ingredient.canonical_quantity_g)) if ingredient.canonical_quantity_g is not None else None,
            reference_quantity=Decimal(str(reference)) if reference else None,
            nutrients_per_reference=(
                {code: Decimal(str(value)) for code, value in raw_nutrients.items()} if raw_nutrients else None
            ),
            allergens=tuple(ingredient.allergens or ()),
            optional=ingredient.is_optional,
        )

    @staticmethod
    def _require_calculable(version: NutritionRecipeVersion) -> None:
        summary = version.nutrient_summary or {}
        if summary.get("status") != "COMPLETED":
            raise NutritionError.for_code(
                "NUTRITION_RECIPE_NOT_CALCULABLE",
                details={
                    "status": summary.get("status"),
                    "unresolvedIngredients": summary.get("unresolvedIngredients", []),
                },
            )

    async def _require_authorised_nutritionist(self, user_id: uuid.UUID):
        """Recipes are authored by verified nutritionists only (spec 2.1) —
        the same `ProvidersAdapter` gate engagement creation uses, so a
        suspended or unverified provider can't quietly keep publishing.
        """
        provider = await self._providers.get_by_user_id(user_id)
        if provider is None or not provider.authorised:
            raise NutritionError.for_code("NUTRITION_PROVIDER_NOT_AUTHORISED")
        return provider

    async def _require_owned_recipe(
        self, recipe_id: uuid.UUID, *, actor_user_id: uuid.UUID, for_update: bool = False
    ) -> NutritionRecipeTemplate:
        recipe = (
            await self._recipes.get_by_id_for_update(recipe_id)
            if for_update
            else await self._recipes.get_by_id(recipe_id)
        )
        if recipe is None:
            raise NutritionError.for_code("NUTRITION_RECIPE_NOT_FOUND")
        if recipe.owner_user_id != actor_user_id:
            # 404 rather than 403 for a recipe the caller can't even see,
            # 403 for one they can (a published platform recipe) but don't
            # own — telling an author "that isn't yours" is useful; telling
            # a stranger a private recipe exists is not.
            if recipe.visibility_scope == RecipeVisibilityScope.PLATFORM.value and recipe.published_version_id:
                raise NutritionError.for_code("NUTRITION_RECIPE_NOT_OWNED")
            raise NutritionError.for_code("NUTRITION_RECIPE_NOT_FOUND")
        return recipe

    async def _require_draft(
        self, recipe_id: uuid.UUID, version_id: uuid.UUID, *, actor_user_id: uuid.UUID
    ) -> tuple[NutritionRecipeTemplate, NutritionRecipeVersion]:
        recipe = await self._require_owned_recipe(recipe_id, actor_user_id=actor_user_id)
        version = await self._versions.get_by_id_for_update(version_id)
        if version is None or version.recipe_id != recipe.id:
            raise NutritionError.for_code("NUTRITION_RECIPE_VERSION_NOT_FOUND")
        if version.status not in MUTABLE_RECIPE_VERSION_STATUSES:
            raise NutritionError.for_code(
                "NUTRITION_RECIPE_IMMUTABLE",
                details={"status": version.status, "hint": "Start a new draft to change a published recipe."},
            )
        return recipe, version
