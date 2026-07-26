"""Identity module integration. Read-only, same wrapping approach as
`app.modules.appointments.infrastructure.identity_adapter`.
"""

from __future__ import annotations

import uuid
from typing import Protocol

from app.modules.identity.application.identity_ports import IdentityQueryService


class IdentityPort(Protocol):
    async def is_user_active(self, user_id: uuid.UUID) -> bool: ...


class IdentityAdapter:
    def __init__(self, query_service: IdentityQueryService) -> None:
        self._query = query_service

    async def is_user_active(self, user_id: uuid.UUID) -> bool:
        return await self._query.is_user_active(user_id)
