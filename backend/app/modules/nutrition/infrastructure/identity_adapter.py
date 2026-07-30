"""Identity module integration (Nutrition spec section 19.13 "Identity"
port: `getUserStatus`). Real adapter wrapping `IdentityQueryService`,
constructed fresh per call site with the caller's session — same idiom as
`app.modules.prescriptions.infrastructure.identity_adapter.IdentityAdapter`.

`validate_guardian_authority` always returns `False` — no dependant/
guardian relationship is modelled anywhere in this codebase yet (same
documented gap as every other module's identical stand-in; see
`[[project-identity-missing-patient-fields]]`), which is also why
`dependantId` is rejected outright rather than routed through this method
in `NutritionEngagementService` — see that module's docstring.
"""

from __future__ import annotations

import uuid

from app.modules.identity.application.identity_ports import IdentityQueryService


class IdentityAdapter:
    def __init__(self, query_service: IdentityQueryService) -> None:
        self._query = query_service

    async def is_user_active(self, user_id: uuid.UUID) -> bool:
        return await self._query.is_user_active(user_id)

    async def validate_guardian_authority(self, user_id: uuid.UUID, patient_id: uuid.UUID) -> bool:
        return False
