"""Read-only prescription retrieval (spec sections 11.2-11.3, 11.15,
12.1-12.2, 24.1-24.2)."""

from __future__ import annotations

import uuid

from app.modules.prescriptions.domain.exceptions import PrescriptionError
from app.modules.prescriptions.domain.models import Prescription, PrescriptionItem
from app.modules.prescriptions.domain.repositories import PrescriptionItemRepository, PrescriptionRepository


class PrescriptionQueryService:
    def __init__(self, prescription_repo: PrescriptionRepository, item_repo: PrescriptionItemRepository) -> None:
        self._prescriptions = prescription_repo
        self._items = item_repo

    async def require(self, prescription_id: uuid.UUID) -> Prescription:
        prescription = await self._prescriptions.get_by_id(prescription_id)
        if prescription is None:
            raise PrescriptionError.for_code("PRESCRIPTION_NOT_FOUND")
        return prescription

    async def require_by_number(self, prescription_number: str) -> Prescription:
        prescription = await self._prescriptions.get_by_number(prescription_number)
        if prescription is None:
            raise PrescriptionError.for_code("PRESCRIPTION_NOT_FOUND")
        return prescription

    async def get_items(self, prescription_id: uuid.UUID) -> list[PrescriptionItem]:
        return await self._items.list_for_prescription(prescription_id)

    async def list_for_provider(
        self, provider_id: uuid.UUID, *, status: list[str] | None = None, page: int = 0, size: int = 20
    ) -> tuple[list[Prescription], int]:
        return await self._prescriptions.list_for_provider(provider_id, status=status, page=page, size=size)

    async def list_for_patient(
        self, patient_id: uuid.UUID, *, status: list[str] | None = None, page: int = 0, size: int = 20
    ) -> tuple[list[Prescription], int]:
        return await self._prescriptions.list_for_patient(patient_id, status=status, page=page, size=size)

    async def get_lineage(self, prescription_id: uuid.UUID) -> list[Prescription]:
        prescription = await self.require(prescription_id)
        return await self._prescriptions.list_lineage(prescription.root_prescription_id)

    async def search(
        self,
        *,
        prescription_number: str | None = None,
        patient_id: uuid.UUID | None = None,
        prescriber_provider_id: uuid.UUID | None = None,
        status: str | None = None,
        fulfilment_status: str | None = None,
        page: int = 0,
        size: int = 20,
    ) -> tuple[list[Prescription], int]:
        return await self._prescriptions.search(
            prescription_number=prescription_number,
            patient_id=patient_id,
            prescriber_provider_id=prescriber_provider_id,
            status=status,
            fulfilment_status=fulfilment_status,
            page=page,
            size=size,
        )
