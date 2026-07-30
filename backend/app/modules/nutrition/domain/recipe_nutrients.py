"""Recipe nutrient aggregation (Nutrition spec 15, 19.6's
`calculateRecipeNutrition`).

Pure, session-free, and clock-free for the same reason
`domain/calculations.py` is: aggregation has to be reproducible from a
stored snapshot, and it is unit-testable without a database only if it
reads nothing but its arguments. Everything a computation needs arrives as
`IngredientQuantity` values already resolved to grams by the caller (which
is where the Food Catalogue port lives), and everything it produces comes
back in a `RecipeNutrientOutcome`.

**Why this is not a `Formula` in `domain/calculations.py`.** Every formula
there produces one scalar with one unit, which is what
`nutrition_calculation_records.raw_result_value`/`final_result_value` can
hold. A recipe's nutrients are a *vector* — energy plus each macronutrient
plus fibre and sodium — and squeezing that into one scalar column would
mean either picking a headline value and losing the rest, or writing six
records that have to be kept consistent with each other. It is also not
engagement-scoped: `nutrition_calculation_records.engagement_id` is NOT
NULL, and a recipe is a reusable artifact that belongs to a nutritionist,
not to one patient's engagement. So a recipe version carries its own
`nutrient_summary` and `computation_snapshot` instead, with the same
discipline the calculation records apply — versioned policy, stored inputs,
recomputation on any change. (This reverses the guess an earlier handoff
made about wiring `RECIPE_NUTRIENTS` into `_DEFAULT_FORMULA`; a *plan*'s
nutrients, which are engagement-scoped and can reasonably headline on
energy, remain a good fit for that table when Iteration 4 builds them.)

Two rules carried over from the calculation engine, because they matter
just as much here:

1. **A missing input is `NOT_CALCULABLE`, never zero.** A food the
   catalogue can't price, or a quantity in a unit it can't convert, makes
   the whole recipe not calculable and names the offending ingredients — a
   recipe silently reporting 0 kcal for an ingredient it failed to look up
   is worse than one that refuses.
2. **Per-serving values come from dividing, once, at the end.** Rounding
   each ingredient to serving scale first would let rounding error
   accumulate across a long ingredient list.
"""

from __future__ import annotations

import dataclasses
from decimal import ROUND_HALF_UP, Decimal

from app.shared.food_catalogue.port import (
    CARBOHYDRATE_G,
    ENERGY_KCAL,
    FAT_G,
    NUTRIENT_UNITS,
    PROTEIN_G,
)

# Bumped when the nutrient vocabulary, rounding, or reconciliation
# tolerance below changes. Stored on every recipe version so a historical
# summary can be read under the policy it was computed with.
RECIPE_NUTRIENT_POLICY_VERSION = "2026.1"

RECIPE_NUTRIENT_FORMULA_CODE = "RECIPE_NUTRIENT_AGGREGATION"
RECIPE_NUTRIENT_FORMULA_VERSION = "2026.1"

# Nutrient precision, in decimal places. Energy is whole kilocalories —
# a recipe reported to 0.1 kcal implies a precision no food composition
# table has.
_PRECISION: dict[str, int] = {
    ENERGY_KCAL: 0,
    PROTEIN_G: 1,
    CARBOHYDRATE_G: 1,
    FAT_G: 1,
    "FIBRE_G": 1,
    "SODIUM_MG": 0,
}
_DEFAULT_PRECISION = 2

_KCAL_PER_G = {PROTEIN_G: Decimal("4"), CARBOHYDRATE_G: Decimal("4"), FAT_G: Decimal("9")}

# How far the macronutrient energy sum may sit from the declared energy
# before it is worth flagging. Composition tables genuinely disagree with
# their own Atwater arithmetic by a few percent (rounding, unavailable
# carbohydrate, organic acids), so a tight tolerance would flag every real
# recipe; 10% catches a transcription error without crying wolf.
MACRO_ENERGY_TOLERANCE_FRACTION = Decimal("0.10")


class RecipeNutrientStatus:
    COMPLETED = "COMPLETED"
    NOT_CALCULABLE = "NOT_CALCULABLE"


@dataclasses.dataclass(slots=True)
class IngredientQuantity:
    """One ingredient, already resolved against the Food Catalogue.

    `grams` is `None` when the catalogue could not convert the recorded
    quantity into its reference basis — the caller passes that through
    rather than substituting a zero, so aggregation can name it.
    """

    ingredient_id: str
    food_item_id: str
    food_name: str
    food_catalogue_version: int
    quantity: Decimal
    quantity_unit_code: str
    grams: Decimal | None
    reference_quantity: Decimal | None
    nutrients_per_reference: dict[str, Decimal] | None
    allergens: tuple[str, ...] = ()
    optional: bool = False


@dataclasses.dataclass(slots=True)
class RecipeNutrientOutcome:
    status: str
    servings: Decimal
    totals: dict[str, Decimal] = dataclasses.field(default_factory=dict)
    per_serving: dict[str, Decimal] = dataclasses.field(default_factory=dict)
    per_ingredient: list[dict] = dataclasses.field(default_factory=list)
    allergens: list[str] = dataclasses.field(default_factory=list)
    warnings: list[dict] = dataclasses.field(default_factory=list)
    unresolved_ingredients: list[str] = dataclasses.field(default_factory=list)

    @property
    def calculable(self) -> bool:
        return self.status == RecipeNutrientStatus.COMPLETED

    def summary_snapshot(self) -> dict:
        """What lands in `nutrition_recipe_versions.nutrient_summary`."""
        return {
            "status": self.status,
            "policyVersion": RECIPE_NUTRIENT_POLICY_VERSION,
            "formulaCode": RECIPE_NUTRIENT_FORMULA_CODE,
            "formulaVersion": RECIPE_NUTRIENT_FORMULA_VERSION,
            "servings": str(self.servings),
            "units": {code: NUTRIENT_UNITS.get(code, "") for code in sorted(self.totals)},
            "total": {code: str(value) for code, value in sorted(self.totals.items())},
            "perServing": {code: str(value) for code, value in sorted(self.per_serving.items())},
            "warnings": self.warnings,
            "unresolvedIngredients": self.unresolved_ingredients,
            # Same label spec 21.6 requires of every calculated value: this
            # is derived from a composition table, not a laboratory assay of
            # the dish somebody actually cooked.
            "derived": True,
            "diagnostic": False,
        }

    def computation_snapshot(self) -> dict:
        """What lands in `nutrition_recipe_versions.computation_snapshot` —
        enough to re-derive the summary without re-reading the catalogue,
        which is what keeps a published version's numbers stable when the
        catalogue is later revised.
        """
        return {
            "policyVersion": RECIPE_NUTRIENT_POLICY_VERSION,
            "formulaCode": RECIPE_NUTRIENT_FORMULA_CODE,
            "formulaVersion": RECIPE_NUTRIENT_FORMULA_VERSION,
            "ingredients": self.per_ingredient,
            "allergens": self.allergens,
        }


def _quantize(value: Decimal, nutrient_code: str) -> Decimal:
    precision = _PRECISION.get(nutrient_code, _DEFAULT_PRECISION)
    return value.quantize(Decimal(1).scaleb(-precision), rounding=ROUND_HALF_UP)


def aggregate(ingredients: list[IngredientQuantity], *, servings: Decimal) -> RecipeNutrientOutcome:
    """Sums every ingredient's contribution, then divides by servings.

    Never raises for ordinary bad data: an unconvertible quantity or an
    unpriceable food comes back as a `NOT_CALCULABLE` outcome naming the
    ingredients at fault, because that has to be *stored* on the recipe
    version rather than lost to a 500. The only hard error is a
    non-positive `servings`, which is a caller bug (the column has a CHECK
    constraint forbidding it).
    """
    if servings <= 0:
        raise ValueError("servings must be greater than zero")

    unresolved = [
        ingredient.ingredient_id
        for ingredient in ingredients
        if ingredient.grams is None or ingredient.nutrients_per_reference is None or not ingredient.reference_quantity
    ]

    if not ingredients:
        return RecipeNutrientOutcome(
            status=RecipeNutrientStatus.NOT_CALCULABLE,
            servings=servings,
            warnings=[
                {
                    "code": "NUTRITION_RECIPE_NO_INGREDIENTS",
                    "message": "A recipe version with no ingredients has no nutrients to report.",
                }
            ],
        )

    if unresolved:
        return RecipeNutrientOutcome(
            status=RecipeNutrientStatus.NOT_CALCULABLE,
            servings=servings,
            unresolved_ingredients=unresolved,
            warnings=[
                {
                    "code": "NUTRITION_RECIPE_INGREDIENT_NOT_RESOLVED",
                    "message": (
                        "One or more ingredients could not be resolved to a catalogue quantity, so the "
                        "recipe's nutrients are not calculable. Contributions are never assumed to be zero."
                    ),
                    "ingredientIds": unresolved,
                }
            ],
        )

    totals: dict[str, Decimal] = {}
    per_ingredient: list[dict] = []
    allergens: set[str] = set()

    for ingredient in ingredients:
        # `grams / reference_quantity` — not `/ 100` — because the basis is
        # the catalogue's to declare, not this module's to assume.
        scale = ingredient.grams / ingredient.reference_quantity
        contribution: dict[str, Decimal] = {}
        for code, per_reference in ingredient.nutrients_per_reference.items():
            amount = per_reference * scale
            contribution[code] = amount
            totals[code] = totals.get(code, Decimal("0")) + amount

        allergens.update(ingredient.allergens)
        per_ingredient.append(
            {
                "ingredientId": ingredient.ingredient_id,
                "foodItemId": ingredient.food_item_id,
                "foodName": ingredient.food_name,
                "foodCatalogueVersion": ingredient.food_catalogue_version,
                "quantity": str(ingredient.quantity),
                "quantityUnitCode": ingredient.quantity_unit_code,
                "canonicalGrams": str(ingredient.grams),
                "optional": ingredient.optional,
                "allergens": sorted(ingredient.allergens),
                "contribution": {code: str(_quantize(value, code)) for code, value in sorted(contribution.items())},
            }
        )

    rounded_totals = {code: _quantize(value, code) for code, value in totals.items()}
    # Divided from the unrounded totals, then rounded once — see the module
    # docstring on why per-serving is not derived from rounded totals.
    per_serving = {code: _quantize(value / servings, code) for code, value in totals.items()}

    warnings: list[dict] = []
    reconciliation = _reconcile_macro_energy(totals)
    if reconciliation is not None:
        warnings.append(reconciliation)

    return RecipeNutrientOutcome(
        status=RecipeNutrientStatus.COMPLETED,
        servings=servings,
        totals=rounded_totals,
        per_serving=per_serving,
        per_ingredient=per_ingredient,
        allergens=sorted(allergens),
        warnings=warnings,
    )


def _reconcile_macro_energy(totals: dict[str, Decimal]) -> dict | None:
    """Spec 21.6's macro-energy reconciliation, applied to a recipe.

    Unlike the target chain — where `FAT_TARGET` is computed as the
    remainder so the residual is zero by construction — a recipe's energy
    and macronutrients are three independent lookups per ingredient, so they
    genuinely can disagree. Reported as a warning rather than an error: the
    disagreement is usually the composition table's, not the nutritionist's,
    and refusing to save the recipe over it would be blaming the wrong
    party.
    """
    energy = totals.get(ENERGY_KCAL)
    if energy is None or energy <= 0:
        return None
    if not all(code in totals for code in _KCAL_PER_G):
        return None

    derived = sum((totals[code] * factor for code, factor in _KCAL_PER_G.items()), Decimal("0"))
    residual = derived - energy
    if abs(residual) <= energy * MACRO_ENERGY_TOLERANCE_FRACTION:
        return None
    return {
        "code": "NUTRITION_RECIPE_MACRO_ENERGY_MISMATCH",
        "message": (
            "The macronutrient energy sum differs from the declared energy by more than the "
            "configured tolerance. Check the ingredient quantities and the catalogue entries."
        ),
        "declaredEnergyKcal": str(_quantize(energy, ENERGY_KCAL)),
        "derivedEnergyKcal": str(_quantize(derived, ENERGY_KCAL)),
        "residualKcal": str(_quantize(residual, ENERGY_KCAL)),
        "tolerance": str(MACRO_ENERGY_TOLERANCE_FRACTION),
    }
