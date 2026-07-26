"""Prescriptions module port (Consultation spec sections 19.1, 23.7) and a
mock adapter standing in for it.

The Prescriptions module (medication validation, prescribing-authority
enforcement, dispensing lifecycle) doesn't exist yet — this mirrors
`app.shared.documents.port` and `app.shared.consultation.port`: a narrow
interface the real module will satisfy later, with a mock behind it now so
the Consultation module's outcome-orchestration flow can be built and
tested end-to-end today. The Consultation module itself deliberately never
validates medication details or prescribing authority beyond "is this
provider type generally allowed to prescribe" — that whole domain belongs
to the real Prescriptions module once it exists (spec 19.1: "The
Consultation module MUST NOT create prescription tables or prescribe
directly").
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Protocol


@dataclass(slots=True)
class PrescriptionDraftResult:
    prescription_id: uuid.UUID
    status: str


class PrescriptionPort(Protocol):
    async def create_prescription_draft_from_consultation(
        self,
        *,
        consultation_id: uuid.UUID,
        patient_id: uuid.UUID,
        provider_id: uuid.UUID,
        medication_lines: list[dict],
        clinical_justification: str | None,
        idempotency_reference: str,
    ) -> PrescriptionDraftResult: ...

    async def get_prescription_status(self, prescription_id: uuid.UUID) -> str | None: ...

    async def cancel_prescription_draft(self, prescription_id: uuid.UUID, *, reason: str) -> None: ...


class MockPrescriptionAdapter:
    """In-memory stand-in — a real implementation would call the
    Prescriptions module's own command service.
    """

    def __init__(self) -> None:
        self._by_reference: dict[str, uuid.UUID] = {}
        self._status: dict[uuid.UUID, str] = {}

    async def create_prescription_draft_from_consultation(
        self,
        *,
        consultation_id: uuid.UUID,
        patient_id: uuid.UUID,
        provider_id: uuid.UUID,
        medication_lines: list[dict],
        clinical_justification: str | None,
        idempotency_reference: str,
    ) -> PrescriptionDraftResult:
        existing = self._by_reference.get(idempotency_reference)
        if existing is not None:
            return PrescriptionDraftResult(prescription_id=existing, status=self._status[existing])
        prescription_id = uuid.uuid4()
        self._by_reference[idempotency_reference] = prescription_id
        self._status[prescription_id] = "DRAFT"
        return PrescriptionDraftResult(prescription_id=prescription_id, status="DRAFT")

    async def get_prescription_status(self, prescription_id: uuid.UUID) -> str | None:
        return self._status.get(prescription_id)

    async def cancel_prescription_draft(self, prescription_id: uuid.UUID, *, reason: str) -> None:
        if prescription_id in self._status:
            self._status[prescription_id] = "CANCELLED"


_adapter: MockPrescriptionAdapter | None = None


def get_prescription_adapter() -> MockPrescriptionAdapter:
    global _adapter
    if _adapter is None:
        _adapter = MockPrescriptionAdapter()
    return _adapter
