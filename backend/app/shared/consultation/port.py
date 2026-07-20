"""Consultation module port (Appointments spec section 23) and a mock
adapter standing in for it.

Real video/audio/chat session provisioning doesn't exist yet — this
mirrors `app.shared.documents.port`: a narrow interface the real
Consultation module will satisfy later. The *reverse* direction (the
Consultation module publishing `ConsultationStarted`/`ConsultationCompleted`,
which Appointments reacts to by moving to `IN_PROGRESS`/`COMPLETED`) has
no real publisher yet either — see
`app.modules.appointments.application.consultation_event_service.ConsultationEventService`
and its back-office "simulate consultation event" endpoint, the same
stand-in pattern `app.shared.payments.port` uses for `PaymentCompleted`.
"""

from __future__ import annotations

import datetime
import uuid
from dataclasses import dataclass
from typing import Protocol


@dataclass(slots=True)
class ConsultationSessionResult:
    session_id: uuid.UUID
    join_available_at: datetime.datetime
    provisioning_status: str  # PROVISIONING | READY | FAILED


class ConsultationPort(Protocol):
    async def request_consultation_session(
        self, *, appointment_id: uuid.UUID, delivery_mode: str, scheduled_start_at: datetime.datetime
    ) -> ConsultationSessionResult: ...

    async def cancel_consultation_session(self, session_id: uuid.UUID) -> None: ...

    async def get_consultation_session_status(self, session_id: uuid.UUID) -> str | None: ...


class MockConsultationAdapter:
    """In-memory stand-in — a real implementation would call out to a
    video/chat provider; this just hands back an immediately-ready session.
    """

    def __init__(self) -> None:
        self._sessions: dict[uuid.UUID, str] = {}

    async def request_consultation_session(
        self, *, appointment_id: uuid.UUID, delivery_mode: str, scheduled_start_at: datetime.datetime
    ) -> ConsultationSessionResult:
        session_id = uuid.uuid4()
        self._sessions[session_id] = "READY"
        return ConsultationSessionResult(
            session_id=session_id, join_available_at=scheduled_start_at, provisioning_status="READY"
        )

    async def cancel_consultation_session(self, session_id: uuid.UUID) -> None:
        self._sessions[session_id] = "CANCELLED"

    async def get_consultation_session_status(self, session_id: uuid.UUID) -> str | None:
        return self._sessions.get(session_id)


_adapter: MockConsultationAdapter | None = None


def get_consultation_adapter() -> ConsultationPort:
    global _adapter
    if _adapter is None:
        _adapter = MockConsultationAdapter()
    return _adapter
