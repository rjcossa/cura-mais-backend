"""Identity module integration — read-only, same wrapping approach as
`app.modules.appointments.infrastructure.identity_adapter`.

Patient date-of-birth still doesn't exist anywhere in Identity (see
`project_identity_missing_patient_fields` — Identity's `User` model has
no such column), so `get_patient_context` only ever returns an empty
`PATIENT_CONTEXT` map. Rules authored against a `PATIENT_CONTEXT` source
(e.g. an age-based condition) simply never match today — a permissive
gap, not a blocking one, matching the precedent every other module's
"missing Identity field" adapter already sets.

`can_user_acknowledge` only ever allows a user to act for themself — the
same self-only limitation Appointments' `IdentityAdapter` already
documents (no dependant/guardian modelling exists yet), even though
`screening_emergency_acknowledgements.respondent_type` already has
`GUARDIAN`/`DEPENDANT_PROXY` values reserved for when it does.
"""

from __future__ import annotations

import uuid
from typing import Any, Protocol

from app.modules.identity.application.identity_ports import IdentityQueryService


class IdentityPort(Protocol):
    async def is_user_active(self, user_id: uuid.UUID) -> bool: ...
    async def can_user_acknowledge(self, user_id: uuid.UUID, patient_id: uuid.UUID) -> bool: ...
    async def get_patient_context(self, patient_id: uuid.UUID) -> dict[str, Any]: ...


class IdentityAdapter:
    def __init__(self, query_service: IdentityQueryService) -> None:
        self._query = query_service

    async def is_user_active(self, user_id: uuid.UUID) -> bool:
        return await self._query.is_user_active(user_id)

    async def can_user_acknowledge(self, user_id: uuid.UUID, patient_id: uuid.UUID) -> bool:
        return user_id == patient_id

    async def get_patient_context(self, patient_id: uuid.UUID) -> dict[str, Any]:
        return {}
