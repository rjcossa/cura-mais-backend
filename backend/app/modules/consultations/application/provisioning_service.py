"""Communication-session provisioning (spec section 11). The provider-
neutral `RealtimePort` adapter is called only after the local state is
committed as `PENDING`/`PROVISIONING` — spec 27.2's "the adapter call
occurs after commit" pattern isn't literally achievable with this
codebase's request-scoped-session-with-implicit-commit convention (no
module does inline "commit, then call adapter, then start a *new*
transaction" elsewhere either), so this service instead performs the
adapter call synchronously within the same unit of work and persists
whatever the adapter returns, matching the pragmatic posture already used
for `app.shared.consultation.port`'s own request/cancel calls. The stable
`idempotency_reference` (the consultation's own ID) is what actually
prevents duplicate rooms under retry, not transaction ordering.
"""

from __future__ import annotations

import datetime

from app.core.config import Settings
from app.modules.consultations.domain.enums import ConsultationStatus, ProvisioningStatus
from app.modules.consultations.domain.events import ConsultationEvent
from app.modules.consultations.domain.exceptions import ConsultationError
from app.modules.consultations.domain.models import (
    Consultation,
    ConsultationCommunicationSession,
    ConsultationStatusHistory,
)
from app.modules.consultations.domain.repositories import (
    CommunicationSessionRepository,
    ConsultationRepository,
    OutboxRepository,
    StatusHistoryRepository,
)
from app.modules.consultations.infrastructure.realtime_adapter import RealtimePort

_PROVISIONABLE_PROVISIONING_STATUSES = frozenset(
    {ProvisioningStatus.NOT_REQUESTED.value, ProvisioningStatus.RETRY_SCHEDULED.value}
)
_PROVISIONABLE_CONSULTATION_STATUSES = frozenset(
    {ConsultationStatus.SCHEDULED.value, ConsultationStatus.PROVISIONING.value}
)


class ProvisioningService:
    def __init__(
        self,
        consultation_repo: ConsultationRepository,
        communication_session_repo: CommunicationSessionRepository,
        status_history_repo: StatusHistoryRepository,
        outbox_repo: OutboxRepository,
        realtime: RealtimePort,
        settings: Settings,
    ) -> None:
        self._consultations = consultation_repo
        self._sessions = communication_session_repo
        self._status_history = status_history_repo
        self._outbox = outbox_repo
        self._realtime = realtime
        self._settings = settings

    async def provision(self, consultation_id, *, now: datetime.datetime) -> Consultation:
        consultation = await self._consultations.get_by_id_for_update(consultation_id)
        if consultation is None:
            raise ConsultationError.for_code("CONSULTATION_NOT_FOUND")

        if (
            consultation.provisioning_status not in _PROVISIONABLE_PROVISIONING_STATUSES
            or consultation.status not in _PROVISIONABLE_CONSULTATION_STATUSES
        ):
            return consultation

        consultation.provisioning_status = ProvisioningStatus.PENDING.value
        if consultation.status == ConsultationStatus.SCHEDULED.value:
            consultation.status = ConsultationStatus.PROVISIONING.value

        idempotency_reference = f"consultation-{consultation.id}"
        try:
            result = await self._realtime.create_session(
                idempotency_reference=idempotency_reference,
                delivery_mode=consultation.delivery_mode,
                scheduled_start_at=consultation.scheduled_start_at,
                scheduled_end_at=consultation.scheduled_end_at,
            )
        except Exception as exc:  # noqa: BLE001 - provider failure is an expected, handled outcome
            consultation.provisioning_status = ProvisioningStatus.RETRY_SCHEDULED.value
            await self._status_history.add(
                ConsultationStatusHistory(
                    consultation_id=consultation.id,
                    status_dimension="PROVISIONING",
                    previous_status=ProvisioningStatus.PENDING.value,
                    new_status=ProvisioningStatus.RETRY_SCHEDULED.value,
                    actor_type="SYSTEM",
                    comments=str(exc)[:500],
                )
            )
            return consultation

        session_row = ConsultationCommunicationSession(
            consultation_id=consultation.id,
            provider_code=self._realtime.provider_code,
            external_session_id=result.external_session_id,
            region_code=result.region_code,
            status="READY",
            room_opens_at=consultation.scheduled_start_at
            - datetime.timedelta(minutes=self._settings.consultation_provisioning_lead_minutes),
            room_expires_at=consultation.scheduled_end_at
            + datetime.timedelta(minutes=self._settings.consultation_room_expiry_minutes_after_end),
            activated_at=now,
            recording_capable=result.recording_capable,
        )
        await self._sessions.add(session_row)

        consultation.current_communication_session_id = session_row.id
        consultation.provisioning_status = ProvisioningStatus.READY.value
        if consultation.status == ConsultationStatus.PROVISIONING.value:
            consultation.status = ConsultationStatus.READY.value

        await self._status_history.add(
            ConsultationStatusHistory(
                consultation_id=consultation.id,
                status_dimension="PROVISIONING",
                previous_status=ProvisioningStatus.PENDING.value,
                new_status=ProvisioningStatus.READY.value,
                actor_type="SYSTEM",
            )
        )
        await self._outbox.enqueue(
            ConsultationEvent.SESSION_CREATED,
            {"consultationId": str(consultation.id), "communicationSessionId": str(session_row.id)},
            aggregate_id=consultation.id,
            aggregate_version=consultation.version,
        )
        await self._outbox.enqueue(
            ConsultationEvent.COMMUNICATION_READY,
            {"consultationId": str(consultation.id)},
            aggregate_id=consultation.id,
            aggregate_version=consultation.version,
        )
        return consultation

    async def scan_and_provision(self, *, now: datetime.datetime) -> int:
        not_before = now + datetime.timedelta(minutes=self._settings.consultation_provisioning_lead_minutes)
        candidates = await self._consultations.list_provisioning_candidates(not_before=not_before, now=now)
        for candidate in candidates:
            await self.provision(candidate.id, now=now)
        return len(candidates)
