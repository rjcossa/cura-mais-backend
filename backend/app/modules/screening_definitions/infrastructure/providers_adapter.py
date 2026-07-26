"""Real adapter into the Providers module (agent-1 spec sections 7.1,
16.3, 16.4) — constructed fresh per call site, bound to the caller's
`AsyncSession`, the same idiom every other cross-module adapter in this
codebase uses (see `app.modules.appointments.infrastructure.providers_adapter`
for the precedent this follows).
"""

from __future__ import annotations

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.providers.application.provider_ports import (
    ProviderQueryService,
    ProviderSummary,
    ServiceSummary,
    SpecialitySummary,
)
from app.modules.providers.infrastructure.repositories import (
    SqlAlchemyLocationRepository,
    SqlAlchemyProviderRepository,
    SqlAlchemyServiceRepository,
    SqlAlchemySpecialityRepository,
)


class ProvidersAdapter:
    def __init__(self, session: AsyncSession) -> None:
        self._query = ProviderQueryService(
            SqlAlchemyProviderRepository(session),
            SqlAlchemyServiceRepository(session),
            SqlAlchemyLocationRepository(session),
            SqlAlchemySpecialityRepository(session),
        )

    async def get_provider(self, provider_id: uuid.UUID) -> ProviderSummary | None:
        return await self._query.get_provider(provider_id)

    async def get_provider_by_user_id(self, user_id: uuid.UUID) -> ProviderSummary | None:
        return await self._query.get_provider_by_user_id(user_id)

    async def get_service(self, service_id: uuid.UUID) -> ServiceSummary | None:
        return await self._query.get_service(service_id)

    async def get_speciality(self, speciality_id: uuid.UUID) -> SpecialitySummary | None:
        return await self._query.get_speciality(speciality_id)

    async def list_specialities(self, speciality_ids: list[uuid.UUID]) -> list[SpecialitySummary]:
        return await self._query.list_specialities(speciality_ids)
