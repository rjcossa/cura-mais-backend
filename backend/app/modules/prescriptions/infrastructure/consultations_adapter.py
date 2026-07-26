"""Consultations module integration (spec sections 8.3, 14.6, 21.4). Real
adapter constructed fresh per call site with the caller's session, calling
the Consultations module's own repository directly (a real module-to-real
module call, no port needed — same precedent
`app.modules.consultations.infrastructure.appointments_adapter` already
set for calling directly into Appointments).

`ENCOUNTER_ELIGIBLE_STATUSES` is this module's own local copy of "which
consultation states permit prescribing" — not an import of
`app.modules.consultations.domain.enums.ConsultationStatus`, same
cross-module domain-independence boundary every other module in this
codebase keeps (see `app.modules.consultations.domain.enums.DeliveryMode`'s
own docstring for the precedent). A prescription is normally requested
while the encounter is still live or has just finished; VOIDED/failed/
cancelled encounters are never eligible.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.consultations.infrastructure.repositories import SqlAlchemyConsultationRepository

ENCOUNTER_ELIGIBLE_STATUSES: frozenset[str] = frozenset({"IN_PROGRESS", "PAUSED", "COMPLETED"})


@dataclass(slots=True)
class EncounterSummary:
    consultation_id: uuid.UUID
    patient_id: uuid.UUID
    provider_id: uuid.UUID
    status: str
    eligible_for_prescribing: bool


class ConsultationsAdapter:
    def __init__(self, session: AsyncSession) -> None:
        self._consultations = SqlAlchemyConsultationRepository(session)

    async def get_encounter(self, consultation_id: uuid.UUID) -> EncounterSummary | None:
        consultation = await self._consultations.get_by_id(consultation_id)
        if consultation is None:
            return None
        return EncounterSummary(
            consultation_id=consultation.id,
            patient_id=consultation.patient_id,
            provider_id=consultation.provider_id,
            status=consultation.status,
            eligible_for_prescribing=consultation.status in ENCOUNTER_ELIGIBLE_STATUSES,
        )

    async def validate_prescribing_relationship(
        self, *, provider_id: uuid.UUID, patient_id: uuid.UUID, consultation_id: uuid.UUID
    ) -> EncounterSummary | None:
        """Returns the encounter only if it belongs to both the given
        provider and patient; `None` otherwise (caller maps to
        `PRESCRIPTION_CONSULTATION_NOT_FOUND`/`PRESCRIPTION_PATIENT_MISMATCH`
        as appropriate)."""
        encounter = await self.get_encounter(consultation_id)
        if encounter is None or encounter.provider_id != provider_id or encounter.patient_id != patient_id:
            return None
        return encounter
