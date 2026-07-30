"""Providers module integration (Nutrition spec section 19.13 "Providers"
port: `getProvider`/`isNutritionistActiveAndVerified`). Real adapter
wrapping `ProviderQueryService`, constructed fresh per call site with the
caller's session — same idiom as
`app.modules.prescriptions.infrastructure.providers_adapter.ProvidersAdapter`,
which this file mirrors closely (that module's own docstring notes every
consuming module keeps its own local copy of this adapter rather than
sharing one).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from app.modules.providers.application.provider_ports import ProviderQueryService

# Mirrors `app.modules.prescriptions.domain.enums.PRESCRIBING_PROVIDER_TYPES`'s
# local-copy pattern: only `NUTRITIONIST` may author engagements/plans here
# (spec 2.1) — a `DOCTOR` does not get this capability in this module,
# just as a `NUTRITIONIST` doesn't get `PRESCRIBING_PROVIDER_TYPES` there.
NUTRITION_PROVIDER_TYPES = frozenset({"NUTRITIONIST"})


@dataclass(slots=True)
class NutritionistSummary:
    id: uuid.UUID
    user_id: uuid.UUID
    display_name: str | None
    active: bool
    verified: bool
    authorised: bool


class ProvidersAdapter:
    def __init__(self, query_service: ProviderQueryService) -> None:
        self._query = query_service

    async def get_by_user_id(self, user_id: uuid.UUID) -> NutritionistSummary | None:
        summary = await self._query.get_provider_by_user_id(user_id)
        if summary is None:
            return None
        return self._to_summary(summary)

    async def get(self, provider_id: uuid.UUID) -> NutritionistSummary | None:
        summary = await self._query.get_provider(provider_id)
        if summary is None:
            return None
        return self._to_summary(summary)

    async def is_nutritionist_active_and_verified(self, provider_id: uuid.UUID) -> bool:
        summary = await self.get(provider_id)
        return summary is not None and summary.authorised

    def _to_summary(self, summary) -> NutritionistSummary:
        active = summary.profile_status == "ACTIVE"
        verified = summary.verification_status in {"VERIFIED", "CONDITIONALLY_VERIFIED"}
        authorised = active and verified and summary.provider_type in NUTRITION_PROVIDER_TYPES
        return NutritionistSummary(
            id=summary.id,
            user_id=summary.user_id,
            display_name=summary.display_name,
            active=active,
            verified=verified,
            authorised=authorised,
        )
