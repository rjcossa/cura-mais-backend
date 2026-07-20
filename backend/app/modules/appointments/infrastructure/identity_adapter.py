"""Identity module integration (spec section 29.4's Patient Integration
Interface, minus dependant support — see below). Read-only, same wrapping
approach as `app.modules.providers.infrastructure.identity_adapter`.

Patient/dependant modelling doesn't exist as its own module yet (spec
section 1 explicitly excludes "Patient profiles" from what Appointments
owns) — a "patient" here is simply an Identity user, the same interim
mapping `provider_id` used before the Providers module existed. Two real
gaps follow from that, both deliberately left as permissive no-ops rather
than blocking every booking:

- `get_patient_date_of_birth` always returns `None` — Identity's `User`
  model has no date-of-birth column (confirmed by reading
  `app.modules.identity.domain.models.User`). `booking_service.py` only
  runs the patient-age check when a value is actually available, so
  age-restricted services are accepted rather than universally rejected.
  Wiring this for real is a matter of pointing this method at a real
  Patients module once one exists.
- `can_user_manage_patient` only ever allows a user to act for themself —
  dependant/guardian relationships aren't modelled anywhere yet, even
  though `appointment_participants.participant_type` and the
  `DEPENDANT`/`GUARDIAN` enum values already exist for when they are.
"""

from __future__ import annotations

import uuid
from typing import Protocol

from app.modules.identity.application.identity_ports import IdentityQueryService


class IdentityPort(Protocol):
    async def is_user_active(self, user_id: uuid.UUID) -> bool: ...
    async def can_user_manage_patient(self, user_id: uuid.UUID, patient_id: uuid.UUID) -> bool: ...
    async def get_patient_date_of_birth(self, patient_id: uuid.UUID) -> None: ...


class IdentityAdapter:
    def __init__(self, query_service: IdentityQueryService) -> None:
        self._query = query_service

    async def is_user_active(self, user_id: uuid.UUID) -> bool:
        return await self._query.is_user_active(user_id)

    async def can_user_manage_patient(self, user_id: uuid.UUID, patient_id: uuid.UUID) -> bool:
        return user_id == patient_id

    async def get_patient_date_of_birth(self, patient_id: uuid.UUID) -> None:
        return None
