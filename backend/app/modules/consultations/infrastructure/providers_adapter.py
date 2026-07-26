"""Providers module integration (spec section 23.4). Real adapter wrapping
`ProviderQueryService`, constructed fresh per call site — same idiom as
`app.modules.appointments.infrastructure.providers_adapter`.

`is_provider_authorised_for_consultation` collapses to "is this provider
bookable at all" (`ProviderQueryService.is_provider_bookable`) — no per-
service prescribing/consultation-type authority table exists beyond that;
nutritionist-vs-doctor prescribing authority is instead enforced as an
explicit business rule in `application/outcome_orchestration_service.py`
(see that module's docstring), not sourced from Providers here.
"""

from __future__ import annotations

import uuid

from app.modules.providers.application.provider_ports import ProviderQueryService, ProviderSummary


class ProvidersAdapter:
    def __init__(self, query_service: ProviderQueryService) -> None:
        self._query = query_service

    async def get_provider(self, provider_id: uuid.UUID) -> ProviderSummary | None:
        return await self._query.get_provider(provider_id)

    async def get_provider_by_user_id(self, user_id: uuid.UUID) -> ProviderSummary | None:
        return await self._query.get_provider_by_user_id(user_id)

    async def is_provider_authorised_for_consultation(self, provider_id: uuid.UUID) -> bool:
        return await self._query.is_provider_bookable(provider_id)
