"""Mock external-calendar adapter (spec section 25) — third-party SaaS
(Google/Microsoft/Apple/hospital systems), not another backend module, so
this lives in the Appointments module's own infrastructure rather than
`app/shared/` (which is reserved for backend modules that don't exist yet
— see `app/shared/documents/port.py`'s docstring). Mirrors the shape of
`app/core/notifications.py`'s mock SMS/email adapters instead: a narrow
interface a real Google/Microsoft/Apple integration would satisfy later.
"""

from __future__ import annotations

import datetime
import uuid
from dataclasses import dataclass
from typing import Protocol


@dataclass(slots=True)
class ExternalCalendarEventResult:
    external_event_id: str


class CalendarProviderPort(Protocol):
    async def create_event(
        self,
        *,
        calendar_provider: str,
        account_reference: str | None,
        title: str,
        start_at: datetime.datetime,
        end_at: datetime.datetime,
    ) -> ExternalCalendarEventResult: ...

    async def update_event(
        self, *, external_event_id: str, start_at: datetime.datetime, end_at: datetime.datetime
    ) -> None: ...

    async def cancel_event(self, *, external_event_id: str) -> None: ...


class MockCalendarAdapter:
    """In-memory stand-in. A real provider integration would need OAuth
    account linking and a genuine API call per method; this just records
    what would have been sent, so sync-status bookkeeping in
    `external_calendar_service.py` can be exercised end-to-end. Per spec
    25.2, only minimal, non-clinical event content is ever passed in here
    — enforced by the caller (`external_calendar_service.py`), not this
    adapter.
    """

    def __init__(self) -> None:
        self.events: dict[str, dict] = {}

    async def create_event(
        self,
        *,
        calendar_provider: str,
        account_reference: str | None,
        title: str,
        start_at: datetime.datetime,
        end_at: datetime.datetime,
    ) -> ExternalCalendarEventResult:
        external_event_id = f"mock-evt-{uuid.uuid4()}"
        self.events[external_event_id] = {
            "calendar_provider": calendar_provider,
            "title": title,
            "start_at": start_at,
            "end_at": end_at,
        }
        return ExternalCalendarEventResult(external_event_id=external_event_id)

    async def update_event(
        self, *, external_event_id: str, start_at: datetime.datetime, end_at: datetime.datetime
    ) -> None:
        event = self.events.get(external_event_id)
        if event is not None:
            event["start_at"] = start_at
            event["end_at"] = end_at

    async def cancel_event(self, *, external_event_id: str) -> None:
        self.events.pop(external_event_id, None)


_adapter: MockCalendarAdapter | None = None


def get_calendar_adapter() -> CalendarProviderPort:
    global _adapter
    if _adapter is None:
        _adapter = MockCalendarAdapter()
    return _adapter
