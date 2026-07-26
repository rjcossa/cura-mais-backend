"""Medication Catalogue module port (Prescriptions spec section 9) and a
mock adapter standing in for it.

The Medication Catalogue module (master medicine data, clinical coding,
regulatory classification) doesn't exist yet — this mirrors
`app.shared.documents.port` / `app.shared.prescriptions.port`: a narrow
interface the real module will satisfy later, with a mock behind it now so
the Prescriptions module can be built and tested end-to-end today. The
mock is pre-seeded with a handful of realistic entries and exposes
`register_medication` for tests that need custom ones.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Protocol


@dataclass(slots=True)
class ActiveIngredient:
    ingredient_code: str
    name: str
    strength_value: float
    strength_unit: str


@dataclass(slots=True)
class MedicationCatalogueItem:
    id: uuid.UUID
    catalogue_version: int
    concept_code: str
    brand_name: str
    generic_name: str
    active_ingredients: list[ActiveIngredient]
    dosage_form: str
    route_options: list[str]
    dose_unit_options: list[str]
    default_quantity_unit: str
    package_size: int | None
    package_unit: str | None
    manufacturer: str | None
    prescription_classification: str
    regulatory_schedule: str
    substitution_group: str | None
    active: bool = True
    recalled: bool = False


class MedicationCataloguePort(Protocol):
    async def get_medication(self, catalogue_item_id: uuid.UUID) -> MedicationCatalogueItem | None: ...
    async def is_medication_active(self, catalogue_item_id: uuid.UUID) -> bool: ...
    async def is_medication_recalled(self, catalogue_item_id: uuid.UUID) -> bool: ...
    async def get_medication_version(self, catalogue_item_id: uuid.UUID) -> int | None: ...


def _default_medications() -> dict[uuid.UUID, MedicationCatalogueItem]:
    amoxicillin_id = uuid.UUID("00000000-0000-0000-0000-000000000001")
    paracetamol_id = uuid.UUID("00000000-0000-0000-0000-000000000002")
    ibuprofen_id = uuid.UUID("00000000-0000-0000-0000-000000000003")
    return {
        amoxicillin_id: MedicationCatalogueItem(
            id=amoxicillin_id,
            catalogue_version=1,
            concept_code="RXNORM-AMOX-500",
            brand_name="Amoxil",
            generic_name="Amoxicillin",
            active_ingredients=[ActiveIngredient("ING-AMOX", "Amoxicillin", 500, "mg")],
            dosage_form="CAPSULE",
            route_options=["ORAL"],
            dose_unit_options=["CAPSULE"],
            default_quantity_unit="CAPSULE",
            package_size=21,
            package_unit="CAPSULE",
            manufacturer="Generic Labs",
            prescription_classification="PRESCRIPTION_ONLY",
            regulatory_schedule="UNSCHEDULED",
            substitution_group="AMOXICILLIN_500MG",
        ),
        paracetamol_id: MedicationCatalogueItem(
            id=paracetamol_id,
            catalogue_version=1,
            concept_code="RXNORM-PARA-500",
            brand_name="Panado",
            generic_name="Paracetamol",
            active_ingredients=[ActiveIngredient("ING-PARA", "Paracetamol", 500, "mg")],
            dosage_form="TABLET",
            route_options=["ORAL"],
            dose_unit_options=["TABLET"],
            default_quantity_unit="TABLET",
            package_size=20,
            package_unit="TABLET",
            manufacturer="Generic Labs",
            prescription_classification="OVER_THE_COUNTER",
            regulatory_schedule="UNSCHEDULED",
            substitution_group="PARACETAMOL_500MG",
        ),
        ibuprofen_id: MedicationCatalogueItem(
            id=ibuprofen_id,
            catalogue_version=1,
            concept_code="RXNORM-IBU-200",
            brand_name="Nurofen",
            generic_name="Ibuprofen",
            active_ingredients=[ActiveIngredient("ING-IBU", "Ibuprofen", 200, "mg")],
            dosage_form="TABLET",
            route_options=["ORAL"],
            dose_unit_options=["TABLET"],
            default_quantity_unit="TABLET",
            package_size=20,
            package_unit="TABLET",
            manufacturer="Generic Labs",
            prescription_classification="OVER_THE_COUNTER",
            regulatory_schedule="UNSCHEDULED",
            substitution_group="IBUPROFEN_200MG",
        ),
    }


@dataclass(slots=True)
class _Registry:
    items: dict[uuid.UUID, MedicationCatalogueItem] = field(default_factory=_default_medications)


class MockMedicationCatalogueAdapter:
    def __init__(self) -> None:
        self._registry = _Registry()

    def register_medication(self, item: MedicationCatalogueItem) -> None:
        self._registry.items[item.id] = item

    def mark_recalled(self, catalogue_item_id: uuid.UUID) -> MedicationCatalogueItem | None:
        item = self._registry.items.get(catalogue_item_id)
        if item is not None:
            item.recalled = True
        return item

    def lift_recall(self, catalogue_item_id: uuid.UUID) -> MedicationCatalogueItem | None:
        item = self._registry.items.get(catalogue_item_id)
        if item is not None:
            item.recalled = False
        return item

    async def get_medication(self, catalogue_item_id: uuid.UUID) -> MedicationCatalogueItem | None:
        return self._registry.items.get(catalogue_item_id)

    async def is_medication_active(self, catalogue_item_id: uuid.UUID) -> bool:
        item = self._registry.items.get(catalogue_item_id)
        return item is not None and item.active and not item.recalled

    async def is_medication_recalled(self, catalogue_item_id: uuid.UUID) -> bool:
        item = self._registry.items.get(catalogue_item_id)
        return item is not None and item.recalled

    async def get_medication_version(self, catalogue_item_id: uuid.UUID) -> int | None:
        item = self._registry.items.get(catalogue_item_id)
        return item.catalogue_version if item is not None else None


_adapter: MockMedicationCatalogueAdapter | None = None


def get_medication_catalogue_adapter() -> MockMedicationCatalogueAdapter:
    global _adapter
    if _adapter is None:
        _adapter = MockMedicationCatalogueAdapter()
    return _adapter
