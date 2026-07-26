"""Identity module integration (spec section 23.1). Real adapter wrapping
`IdentityQueryService`, constructed fresh per call site with the caller's
session — same idiom as
`app.modules.appointments.infrastructure.identity_adapter`.

Two gaps mirror that same file's documented ones, since nothing about them
has changed since Appointments was built (confirmed again here by reading
`app.modules.identity.domain.models.User` directly — it still has no name
column at all, not even the date-of-birth Appointments' own docstring
flagged):

- `get_display_name` falls back through `email` -> `mobile_number` ->
  `"Patient"`/`"Provider"` since Identity stores no name for a user at all
  (confirmed: `app.modules.appointments.domain.models.AppointmentParticipant
  .display_name` is likewise never populated by `booking_service.py` for
  the same reason). `consultation_participants.display_name_snapshot` is
  `NOT NULL`, so this fallback chain always produces something rather than
  leaving creation unable to proceed.
- `validate_guardian_authority` always returns `False` — no dependant/
  guardian relationship is modelled anywhere yet, so `GUARDIAN` consent/
  participant flows are accepted-as-unsupported rather than silently
  granted. Revisit both once a real Patients module exists (see
  `[[project-identity-missing-patient-fields]]`-style handoff note for
  Appointments, and this module's own handoff doc).
"""

from __future__ import annotations

import uuid

from app.modules.identity.application.identity_ports import IdentityQueryService


class IdentityAdapter:
    def __init__(self, query_service: IdentityQueryService) -> None:
        self._query = query_service

    async def is_user_active(self, user_id: uuid.UUID) -> bool:
        return await self._query.is_user_active(user_id)

    async def get_display_name(self, user_id: uuid.UUID, *, fallback: str = "Participant") -> str:
        user = await self._query.get_user(user_id)
        if user is None:
            return fallback
        return user.email or user.mobile_number or fallback

    async def get_user_roles(self, user_id: uuid.UUID) -> list[str]:
        return await self._query.get_user_roles(user_id)

    async def can_user_manage_patient(self, user_id: uuid.UUID, patient_id: uuid.UUID) -> bool:
        return user_id == patient_id

    async def validate_guardian_authority(self, user_id: uuid.UUID, patient_id: uuid.UUID) -> bool:
        return False
