"""Real adapter into the Providers module (spec section 29.3) —
constructed fresh per call site, bound to the caller's `AsyncSession`,
the same idiom every other cross-module adapter in this codebase uses
(see `app.modules.providers.infrastructure.provider_port_adapter` for the
precedent this follows).
"""

from __future__ import annotations

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.providers.application.provider_ports import (
    LocationSummary,
    ProviderQueryService,
    ProviderSummary,
    ServiceSummary,
)
from app.modules.providers.infrastructure.repositories import (
    SqlAlchemyLocationRepository,
    SqlAlchemyProviderRepository,
    SqlAlchemyServiceRepository,
)


class ProvidersAdapter:
    def __init__(self, session: AsyncSession) -> None:
        self._query = ProviderQueryService(
            SqlAlchemyProviderRepository(session),
            SqlAlchemyServiceRepository(session),
            SqlAlchemyLocationRepository(session),
        )

    async def get_provider(self, provider_id: uuid.UUID) -> ProviderSummary | None:
        return await self._query.get_provider(provider_id)

    async def get_provider_by_user_id(self, user_id: uuid.UUID) -> ProviderSummary | None:
        return await self._query.get_provider_by_user_id(user_id)

    async def is_provider_bookable(self, provider_id: uuid.UUID) -> bool:
        return await self._query.is_provider_bookable(provider_id)

    async def get_service(self, service_id: uuid.UUID) -> ServiceSummary | None:
        return await self._query.get_service(service_id)

    async def validate_service_for_booking(
        self, *, provider_id: uuid.UUID, service_id: uuid.UUID, location_id: uuid.UUID | None, delivery_mode: str
    ) -> ServiceSummary | None:
        return await self._query.validate_service_for_booking(
            provider_id=provider_id, service_id=service_id, location_id=location_id, delivery_mode=delivery_mode
        )

    async def get_provider_locations(self, provider_id: uuid.UUID) -> list[LocationSummary]:
        return await self._query.get_provider_locations(provider_id)

    async def get_provider_timezone(self, provider_id: uuid.UUID) -> str:
        return await self._query.get_provider_timezone(provider_id)
