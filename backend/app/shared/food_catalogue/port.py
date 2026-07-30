"""Food and Nutrient Catalogue module port (Nutrition spec sections 15,
19.13, 23.9) and a mock adapter standing in for it.

The Food and Nutrient Catalogue module (master food data, nutrient
composition per reference quantity, allergen declarations, household-measure
conversions) doesn't exist yet — this mirrors
`app.shared.medication_catalogue.port` exactly: a narrow interface the real
module will satisfy later, with a mock behind it now so the Nutrition
module's recipe layer can be built and tested end-to-end today. The mock is
pre-seeded with a handful of realistic foods and exposes `register_food` for
tests that need custom ones.

Two shape decisions worth knowing, both driven by what recipe aggregation
actually needs rather than by what a full catalogue would eventually hold:

- **Nutrients are per a declared reference quantity, not per item.** A food
  carries `reference_quantity`/`reference_unit_code` (100 g for most
  things) and a `nutrients` map in that basis. Aggregation scales; it never
  assumes 100 g. Storing "per item" would make a recipe's arithmetic depend
  on a portion size the catalogue doesn't own.
- **`convert_quantity` is on the port, not in Nutrition** (spec 19.13).
  Household measures ("1 cup of rice") are food-specific — a cup of flour
  and a cup of rice are different masses — so only the catalogue can answer
  it. Nutrition's own `domain/units.py` deliberately stays out of this: it
  converts *body measurements* (kg/cm), which is a different problem with a
  fixed conversion table (see that module's docstring).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Protocol

# The nutrient vocabulary this build aggregates over. Deliberately short:
# these are the nutrients the recipe/plan layer actually reasons about
# (energy plus the three macronutrients that reconcile to it, plus fibre
# and sodium, which drive most dietary restrictions). A real catalogue
# would carry dozens more; adding one is a matter of the mock returning it,
# since aggregation sums whatever keys it is given.
ENERGY_KCAL = "ENERGY_KCAL"
PROTEIN_G = "PROTEIN_G"
CARBOHYDRATE_G = "CARBOHYDRATE_G"
FAT_G = "FAT_G"
FIBRE_G = "FIBRE_G"
SODIUM_MG = "SODIUM_MG"

NUTRIENT_UNITS: dict[str, str] = {
    ENERGY_KCAL: "kcal",
    PROTEIN_G: "g",
    CARBOHYDRATE_G: "g",
    FAT_G: "g",
    FIBRE_G: "g",
    SODIUM_MG: "mg",
}


@dataclass(slots=True)
class FoodCatalogueItem:
    id: uuid.UUID
    catalogue_version: int
    food_code: str
    name: str
    food_group: str
    reference_quantity: Decimal
    reference_unit_code: str
    nutrients: dict[str, Decimal]
    allergens: list[str]
    # Household and pack measures, expressed in the food's own reference
    # unit. `{"CUP": Decimal("158")}` on rice means one cup weighs 158 g.
    measure_conversions: dict[str, Decimal] = field(default_factory=dict)
    active: bool = True
    recalled: bool = False


class FoodCataloguePort(Protocol):
    async def get_food(self, food_item_id: uuid.UUID) -> FoodCatalogueItem | None: ...
    async def is_food_active(self, food_item_id: uuid.UUID) -> bool: ...
    async def is_food_recalled(self, food_item_id: uuid.UUID) -> bool: ...
    async def get_food_version(self, food_item_id: uuid.UUID) -> int | None: ...
    async def convert_quantity(
        self, food_item_id: uuid.UUID, *, quantity: Decimal, from_unit_code: str, to_unit_code: str
    ) -> Decimal | None: ...


# Mass units the mock understands independently of any particular food.
# Volume is deliberately absent: converting millilitres to grams needs a
# density the catalogue would have to carry per food, and inventing one
# here would put a guess behind a confident-looking number.
_MASS_IN_GRAMS: dict[str, Decimal] = {
    "G": Decimal("1"),
    "GRAM": Decimal("1"),
    "KG": Decimal("1000"),
    "MG": Decimal("0.001"),
}


def _default_foods() -> dict[uuid.UUID, FoodCatalogueItem]:
    rice_id = uuid.UUID("00000000-0000-0000-0000-0000000000f1")
    chicken_id = uuid.UUID("00000000-0000-0000-0000-0000000000f2")
    oil_id = uuid.UUID("00000000-0000-0000-0000-0000000000f3")
    peanut_id = uuid.UUID("00000000-0000-0000-0000-0000000000f4")
    return {
        rice_id: FoodCatalogueItem(
            id=rice_id,
            catalogue_version=1,
            food_code="FDC-RICE-WHITE-COOKED",
            name="White rice, cooked",
            food_group="CEREALS_AND_GRAINS",
            reference_quantity=Decimal("100"),
            reference_unit_code="G",
            nutrients={
                ENERGY_KCAL: Decimal("130"),
                PROTEIN_G: Decimal("2.7"),
                CARBOHYDRATE_G: Decimal("28.2"),
                FAT_G: Decimal("0.3"),
                FIBRE_G: Decimal("0.4"),
                SODIUM_MG: Decimal("1"),
            },
            allergens=[],
            measure_conversions={"CUP": Decimal("158")},
        ),
        chicken_id: FoodCatalogueItem(
            id=chicken_id,
            catalogue_version=1,
            food_code="FDC-CHICKEN-BREAST-COOKED",
            name="Chicken breast, cooked, skinless",
            food_group="MEAT_AND_POULTRY",
            reference_quantity=Decimal("100"),
            reference_unit_code="G",
            nutrients={
                ENERGY_KCAL: Decimal("165"),
                PROTEIN_G: Decimal("31"),
                CARBOHYDRATE_G: Decimal("0"),
                FAT_G: Decimal("3.6"),
                FIBRE_G: Decimal("0"),
                SODIUM_MG: Decimal("74"),
            },
            allergens=[],
            measure_conversions={"BREAST": Decimal("174")},
        ),
        oil_id: FoodCatalogueItem(
            id=oil_id,
            catalogue_version=1,
            food_code="FDC-OIL-SUNFLOWER",
            name="Sunflower oil",
            food_group="FATS_AND_OILS",
            reference_quantity=Decimal("100"),
            reference_unit_code="G",
            nutrients={
                ENERGY_KCAL: Decimal("884"),
                PROTEIN_G: Decimal("0"),
                CARBOHYDRATE_G: Decimal("0"),
                FAT_G: Decimal("100"),
                FIBRE_G: Decimal("0"),
                SODIUM_MG: Decimal("0"),
            },
            allergens=[],
            measure_conversions={"TABLESPOON": Decimal("13.6")},
        ),
        peanut_id: FoodCatalogueItem(
            id=peanut_id,
            catalogue_version=1,
            food_code="FDC-PEANUT-ROASTED",
            name="Peanuts, roasted",
            food_group="NUTS_AND_SEEDS",
            reference_quantity=Decimal("100"),
            reference_unit_code="G",
            nutrients={
                ENERGY_KCAL: Decimal("587"),
                PROTEIN_G: Decimal("24.4"),
                CARBOHYDRATE_G: Decimal("21.5"),
                FAT_G: Decimal("49.7"),
                FIBRE_G: Decimal("8"),
                SODIUM_MG: Decimal("6"),
            },
            # The seeded allergen-bearing food, so a test can prove an
            # allergen actually propagates from an ingredient to the recipe.
            allergens=["PEANUT"],
            measure_conversions={"HANDFUL": Decimal("28")},
        ),
    }


@dataclass(slots=True)
class _Registry:
    items: dict[uuid.UUID, FoodCatalogueItem] = field(default_factory=_default_foods)


class MockFoodCatalogueAdapter:
    def __init__(self) -> None:
        self._registry = _Registry()

    def register_food(self, item: FoodCatalogueItem) -> None:
        self._registry.items[item.id] = item

    def mark_recalled(self, food_item_id: uuid.UUID) -> FoodCatalogueItem | None:
        item = self._registry.items.get(food_item_id)
        if item is not None:
            item.recalled = True
        return item

    def lift_recall(self, food_item_id: uuid.UUID) -> FoodCatalogueItem | None:
        item = self._registry.items.get(food_item_id)
        if item is not None:
            item.recalled = False
        return item

    async def get_food(self, food_item_id: uuid.UUID) -> FoodCatalogueItem | None:
        return self._registry.items.get(food_item_id)

    async def is_food_active(self, food_item_id: uuid.UUID) -> bool:
        item = self._registry.items.get(food_item_id)
        return item is not None and item.active and not item.recalled

    async def is_food_recalled(self, food_item_id: uuid.UUID) -> bool:
        item = self._registry.items.get(food_item_id)
        return item is not None and item.recalled

    async def get_food_version(self, food_item_id: uuid.UUID) -> int | None:
        item = self._registry.items.get(food_item_id)
        return item.catalogue_version if item is not None else None

    async def convert_quantity(
        self, food_item_id: uuid.UUID, *, quantity: Decimal, from_unit_code: str, to_unit_code: str
    ) -> Decimal | None:
        """Spec 19.13. Returns `None` — never a guess — when the conversion
        isn't known for this food, so the caller can refuse rather than
        publish a recipe whose nutrients rest on an invented density.
        """
        item = self._registry.items.get(food_item_id)
        if item is None:
            return None

        source = from_unit_code.upper()
        target = to_unit_code.upper()
        if source == target:
            return quantity

        grams = self._to_grams(item, quantity, source)
        if grams is None:
            return None
        if target in _MASS_IN_GRAMS:
            return grams / _MASS_IN_GRAMS[target]
        per_measure = item.measure_conversions.get(target)
        if per_measure is None or per_measure <= 0:
            return None
        return grams / per_measure

    def _to_grams(self, item: FoodCatalogueItem, quantity: Decimal, unit_code: str) -> Decimal | None:
        if unit_code in _MASS_IN_GRAMS:
            return quantity * _MASS_IN_GRAMS[unit_code]
        per_measure = item.measure_conversions.get(unit_code)
        if per_measure is None:
            return None
        return quantity * per_measure


_adapter: MockFoodCatalogueAdapter | None = None


def get_food_catalogue_adapter() -> MockFoodCatalogueAdapter:
    global _adapter
    if _adapter is None:
        _adapter = MockFoodCatalogueAdapter()
    return _adapter
