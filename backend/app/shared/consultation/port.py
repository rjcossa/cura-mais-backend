"""Consultation module port (Appointments spec section 23) — now backed by
the real Consultation module (`app.modules.consultations`).

This mirrored `app.shared.documents.port`'s mock-first shape until the real
module existed; `get_consultation_adapter` used to hand back an in-memory
`MockConsultationAdapter` with no arguments. It now takes the caller's
`AsyncSession` and returns a real, DB-backed adapter — same "constructed
fresh per call site, bound to the caller's session" idiom every other
cross-module adapter in this codebase uses (see
`app.modules.appointments.infrastructure.providers_adapter` for the
precedent), rather than a lazily-cached global singleton (see
`[[feedback-adapter-construction-pattern]]`: a global adapter here would
leak real Consultation-module state across every test/request sharing this
process). `appointments/application/outbox_dispatcher.py`'s two call sites
were updated to pass `session` accordingly.

The *reverse* direction this docstring used to describe — Consultation
publishing `ConsultationStarted`/`ConsultationCompleted`, which Appointments
reacts to — is likewise real now: see
`app.modules.consultations.infrastructure.appointments_adapter
.AppointmentsAdapter`, which calls
`app.modules.appointments.application.consultation_event_service
.ConsultationEventService` directly (a real module-to-real module call,
no port needed in that direction since Appointments already exists).
"""

from __future__ import annotations

import datetime
import uuid
from dataclasses import dataclass
from typing import Protocol

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.modules.consultations.application.appointment_event_service import AppointmentEventService
from app.modules.consultations.application.creation_service import CreationService
from app.modules.consultations.infrastructure.appointments_adapter import AppointmentsAdapter
from app.modules.consultations.infrastructure.identity_adapter import IdentityAdapter
from app.modules.consultations.infrastructure.providers_adapter import ProvidersAdapter
from app.modules.consultations.infrastructure.repositories import (
    SqlAlchemyAccessGrantRepository,
    SqlAlchemyCommunicationSessionRepository,
    SqlAlchemyConsultationRepository,
    SqlAlchemyIncidentRepository,
    SqlAlchemyOutboxRepository,
    SqlAlchemyParticipantRepository,
    SqlAlchemyStatusHistoryRepository,
)
from app.modules.identity.application.identity_ports import IdentityQueryService
from app.modules.identity.infrastructure.repositories import (
    SqlAlchemyRoleRepository,
    SqlAlchemyUserRepository,
)
from app.modules.providers.application.provider_ports import ProviderQueryService
from app.modules.providers.infrastructure.repositories import (
    SqlAlchemyLocationRepository,
    SqlAlchemyProviderRepository,
    SqlAlchemyServiceRepository,
)


@dataclass(slots=True)
class ConsultationSessionResult:
    session_id: uuid.UUID
    join_available_at: datetime.datetime
    provisioning_status: str  # PROVISIONING | READY | FAILED


class ConsultationPort(Protocol):
    async def request_consultation_session(
        self, *, appointment_id: uuid.UUID, delivery_mode: str, scheduled_start_at: datetime.datetime
    ) -> ConsultationSessionResult: ...

    async def reschedule_consultation_session(
        self,
        session_id: uuid.UUID,
        *,
        delivery_mode: str,
        scheduled_start_at: datetime.datetime,
        scheduled_end_at: datetime.datetime,
    ) -> None: ...

    async def cancel_consultation_session(self, session_id: uuid.UUID) -> None: ...

    async def get_consultation_session_status(self, session_id: uuid.UUID) -> str | None: ...


class RealConsultationAdapter:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        settings = get_settings()

        self._consultations = SqlAlchemyConsultationRepository(session)
        participants = SqlAlchemyParticipantRepository(session)
        status_history = SqlAlchemyStatusHistoryRepository(session)
        outbox = SqlAlchemyOutboxRepository(session)
        incidents = SqlAlchemyIncidentRepository(session)
        access_grants = SqlAlchemyAccessGrantRepository(session)
        communication_sessions = SqlAlchemyCommunicationSessionRepository(session)

        appointments = AppointmentsAdapter(session)
        providers = ProvidersAdapter(
            ProviderQueryService(
                SqlAlchemyProviderRepository(session),
                SqlAlchemyServiceRepository(session),
                SqlAlchemyLocationRepository(session),
            )
        )
        identity = IdentityAdapter(
            IdentityQueryService(SqlAlchemyUserRepository(session), SqlAlchemyRoleRepository(session))
        )

        self._creation = CreationService(
            self._consultations, participants, status_history, outbox, appointments, providers, identity, settings
        )
        self._appointment_events = AppointmentEventService(
            self._consultations,
            participants,
            access_grants,
            communication_sessions,
            status_history,
            incidents,
            outbox,
            settings,
        )

    async def request_consultation_session(
        self, *, appointment_id: uuid.UUID, delivery_mode: str, scheduled_start_at: datetime.datetime
    ) -> ConsultationSessionResult:
        consultation = await self._creation.create_from_confirmed_appointment(
            appointment_id, now=datetime.datetime.now(datetime.UTC)
        )
        return ConsultationSessionResult(
            session_id=consultation.id,
            join_available_at=consultation.join_window_opens_at,
            provisioning_status=consultation.provisioning_status,
        )

    async def reschedule_consultation_session(
        self,
        session_id: uuid.UUID,
        *,
        delivery_mode: str,
        scheduled_start_at: datetime.datetime,
        scheduled_end_at: datetime.datetime,
    ) -> None:
        consultation = await self._consultations.get_by_id(session_id)
        if consultation is None:
            return
        await self._appointment_events.handle_rescheduled(
            consultation.appointment_id,
            delivery_mode=delivery_mode,
            new_start_at=scheduled_start_at,
            new_end_at=scheduled_end_at,
            now=datetime.datetime.now(datetime.UTC),
        )

    async def cancel_consultation_session(self, session_id: uuid.UUID) -> None:
        consultation = await self._consultations.get_by_id(session_id)
        if consultation is None:
            return
        await self._appointment_events.handle_cancelled(
            consultation.appointment_id, reason_code="APPOINTMENT_CANCELLED", now=datetime.datetime.now(datetime.UTC)
        )

    async def get_consultation_session_status(self, session_id: uuid.UUID) -> str | None:
        consultation = await self._consultations.get_by_id(session_id)
        return consultation.status if consultation is not None else None


def get_consultation_adapter(session: AsyncSession) -> ConsultationPort:
    return RealConsultationAdapter(session)
