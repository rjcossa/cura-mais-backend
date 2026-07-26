"""Patient medication-safety context source (spec section 14.7).

Unlike Medication Catalogue/Clinical Safety/Signing/Pharmacy, this is not
promoted to a shared `app.shared.*` port: nothing outside the Prescriptions
module needs "this patient's known allergy ingredient codes for a safety
evaluation" today, so keeping it module-local avoids speculative
infrastructure. Also distinct from `app.shared.medical_records.port`,
which is the Consultations module's *artifact handoff* port (signed
note/diagnosis -> longitudinal record) — an unrelated concern.

No real Medical Records module exists anywhere in this codebase yet
(spec 21.3's "fail closed when required safety context is unavailable"
therefore can't be genuinely exercised against real data) — this mock
defaults every patient to an available, empty context (no known
allergies) and exposes `register_allergies`/`mark_context_unavailable` so
tests can exercise the hard-stop and `CLINICAL_CONTEXT_INCOMPLETE`
pathways deterministically.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass


@dataclass(slots=True)
class PatientSafetyContext:
    allergy_ingredient_codes: list[str]
    available: bool
    as_of: str | None = None


class MockPatientSafetyContextAdapter:
    def __init__(self) -> None:
        self._allergies: dict[uuid.UUID, list[str]] = {}
        self._unavailable: set[uuid.UUID] = set()

    def register_allergies(self, patient_id: uuid.UUID, ingredient_codes: list[str]) -> None:
        self._allergies[patient_id] = ingredient_codes

    def mark_context_unavailable(self, patient_id: uuid.UUID) -> None:
        self._unavailable.add(patient_id)

    async def get_safety_context(self, patient_id: uuid.UUID) -> PatientSafetyContext:
        return PatientSafetyContext(
            allergy_ingredient_codes=self._allergies.get(patient_id, []),
            available=patient_id not in self._unavailable,
        )


_adapter: MockPatientSafetyContextAdapter | None = None


def get_safety_context_adapter() -> MockPatientSafetyContextAdapter:
    global _adapter
    if _adapter is None:
        _adapter = MockPatientSafetyContextAdapter()
    return _adapter
