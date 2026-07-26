"""Provider/service context integration (spec section 6: "the template is
applicable to the provider/service context"). Narrow read-only wrapper
around the real Providers module, constructed fresh per call site — same
idiom as `app.modules.appointments.infrastructure.providers_adapter`,
which this mirrors closely (this module only ever *reads* provider/
service existence to validate an assignment's context, never books or
manages a schedule).
"""

from __future__ import annotations

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.providers.application.provider_ports import (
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

    async def get_service(self, service_id: uuid.UUID) -> ServiceSummary | None:
        return await self._query.get_service(service_id)
