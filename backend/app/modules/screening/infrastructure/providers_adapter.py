"""Real adapter into the Providers module — constructed fresh per call
site, bound to the caller's `AsyncSession`, the same idiom every other
cross-module adapter in this codebase uses (see
`app.modules.appointments.infrastructure.providers_adapter` for the
precedent this follows). Only used to resolve "which provider is this
authenticated user" for the provider-review routes
(`api/provider_review_routes.py`) — evaluation/review rows already carry
`provider_id` directly from the triggering event, so no other
Providers-module lookup is needed here.
"""

from __future__ import annotations

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.providers.application.provider_ports import ProviderQueryService, ProviderSummary
from app.modules.providers.infrastructure.repositories import (
    SqlAlchemyLocationRepository,
    SqlAlchemyProviderRepository,
    SqlAlchemyServiceRepository,
)


class ScreeningProvidersAdapter:
    def __init__(self, session: AsyncSession) -> None:
        self._query = ProviderQueryService(
            SqlAlchemyProviderRepository(session),
            SqlAlchemyServiceRepository(session),
            SqlAlchemyLocationRepository(session),
        )

    async def get_provider_by_user_id(self, user_id: uuid.UUID) -> ProviderSummary | None:
        return await self._query.get_provider_by_user_id(user_id)
