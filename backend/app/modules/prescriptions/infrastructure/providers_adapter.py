"""Providers module integration (spec sections 14.5, 8.4). Real adapter
wrapping `ProviderQueryService`, constructed fresh per call site — same
idiom as `app.modules.consultations.infrastructure.providers_adapter`.

Providers has no professional-registration/licence-expiry model beyond
`profile_status`/`verification_status` (confirmed by reading
`ProviderSummary`), so "prescriber authority" here collapses to: active +
verified provider profile, and provider type in the local
`PRESCRIBING_PROVIDER_TYPES` constant (spec 8.4's registration-active and
scope checks, minus the licence-expiry check this codebase has no data
source for — the same category of gap
`app.modules.consultations.application.outcome_orchestration_service`
already documents for its own nutritionist-prescribing restriction).
"""

from __future__ import annotations

import uuid

from app.modules.prescriptions.domain.enums import PRESCRIBING_PROVIDER_TYPES
from app.modules.providers.application.provider_ports import ProviderQueryService, ProviderSummary


class ProvidersAdapter:
    def __init__(self, query_service: ProviderQueryService) -> None:
        self._query = query_service

    async def get_provider(self, provider_id: uuid.UUID) -> ProviderSummary | None:
        return await self._query.get_provider(provider_id)

    async def get_provider_by_user_id(self, user_id: uuid.UUID) -> ProviderSummary | None:
        return await self._query.get_provider_by_user_id(user_id)

    async def is_provider_active(self, provider_id: uuid.UUID) -> bool:
        summary = await self._query.get_provider(provider_id)
        return summary is not None and summary.profile_status == "ACTIVE"

    async def can_prescribe(self, provider_id: uuid.UUID) -> bool:
        summary = await self._query.get_provider(provider_id)
        if summary is None:
            return False
        return (
            summary.profile_status == "ACTIVE"
            and summary.verification_status in {"VERIFIED", "CONDITIONALLY_VERIFIED"}
            and summary.provider_type in PRESCRIBING_PROVIDER_TYPES
        )
