"""Identity module integration (spec section 14.3). Real adapter wrapping
`IdentityQueryService`, constructed fresh per call site with the caller's
session — same idiom as
`app.modules.consultations.infrastructure.identity_adapter`.

`validate_guardian_authority` always returns `False` — no dependant/
guardian relationship is modelled anywhere in this codebase yet (same
documented gap as every other module's identical stand-in; see
`[[project-identity-missing-patient-fields]]`).
"""

from __future__ import annotations

import uuid

from app.modules.identity.application.identity_ports import IdentityQueryService


class IdentityAdapter:
    def __init__(self, query_service: IdentityQueryService) -> None:
        self._query = query_service

    async def is_user_active(self, user_id: uuid.UUID) -> bool:
        return await self._query.is_user_active(user_id)

    async def get_display_name(self, user_id: uuid.UUID, *, fallback: str = "Patient") -> str:
        user = await self._query.get_user(user_id)
        if user is None:
            return fallback
        return user.email or user.mobile_number or fallback

    async def can_user_manage_patient(self, user_id: uuid.UUID, patient_id: uuid.UUID) -> bool:
        return user_id == patient_id

    async def validate_guardian_authority(self, user_id: uuid.UUID, patient_id: uuid.UUID) -> bool:
        return False
