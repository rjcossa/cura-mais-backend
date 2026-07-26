"""Medication Catalogue module integration (spec section 25.5). The real
Medication Catalogue module doesn't exist yet — this wraps the existing
`app.shared.medication_catalogue.port` mock, the same one the real
Prescriptions module already builds against
(`app.modules.prescriptions.application.pharmacy_service.PharmacyReviewService`
takes a `MedicationCataloguePort` constructor argument), so both modules
stay consistent with whatever catalogue items tests register.
"""

from __future__ import annotations

import uuid

from app.shared.medication_catalogue.port import MedicationCatalogueItem, MedicationCataloguePort


class CatalogueAdapter:
    def __init__(self, port: MedicationCataloguePort) -> None:
        self._port = port

    async def get_medication(self, catalogue_item_id: uuid.UUID) -> MedicationCatalogueItem | None:
        return await self._port.get_medication(catalogue_item_id)

    async def is_medication_active(self, catalogue_item_id: uuid.UUID) -> bool:
        return await self._port.is_medication_active(catalogue_item_id)

    async def is_medication_recalled(self, catalogue_item_id: uuid.UUID) -> bool:
        return await self._port.is_medication_recalled(catalogue_item_id)

    async def get_medication_version(self, catalogue_item_id: uuid.UUID) -> int | None:
        return await self._port.get_medication_version(catalogue_item_id)
