"""Patient/Guardian integration (spec section 16). Read-only, same
wrapping approach and the same real gaps as
`app.modules.appointments.infrastructure.identity_adapter.IdentityAdapter`
— see that module's docstring for the full rationale. Restated briefly
here because this adapter also needs the *dependant* side of section 16,
which Appointments' own adapter never had to model:

- A "patient" is simply an Identity user (no Patients module exists yet).
- `get_patient_date_of_birth` / `get_patient_gender_for_clinical_rules`
  always return `None` — Identity's `User` has neither column. Any
  visibility rule or answer-range check that depends on age/gender simply
  can't fire; it isn't blocked, it's inapplicable (same posture
  Appointments' age-restriction check already takes).
- `can_user_respond_for_dependant` always returns `False` — dependant/
  guardian relationships aren't modelled anywhere yet, even though this
  module's own `RespondentType.GUARDIAN`/`AUTHORISED_CAREGIVER` and
  `screening_assignments.dependant_id` already exist for when they are.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from app.modules.identity.application.identity_ports import IdentityQueryService


@dataclass(slots=True)
class PatientSummary:
    id: uuid.UUID
    active: bool


class PatientsAdapter:
    def __init__(self, query_service: IdentityQueryService) -> None:
        self._query = query_service

    async def get_patient(self, patient_id: uuid.UUID) -> PatientSummary | None:
        user = await self._query.get_user(patient_id)
        if user is None:
            return None
        return PatientSummary(id=user.id, active=await self._query.is_user_active(patient_id))

    async def is_patient_active(self, patient_id: uuid.UUID) -> bool:
        return await self._query.is_user_active(patient_id)

    async def can_user_respond_for_patient(self, user_id: uuid.UUID, patient_id: uuid.UUID) -> bool:
        return user_id == patient_id

    async def can_user_respond_for_dependant(self, user_id: uuid.UUID, dependant_id: uuid.UUID) -> bool:
        return False

    async def get_patient_date_of_birth(self, patient_id: uuid.UUID) -> None:
        return None

    async def get_patient_gender_for_clinical_rules(self, patient_id: uuid.UUID) -> None:
        return None
