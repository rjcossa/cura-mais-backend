"""Handling of `AppointmentRescheduled` / appointment-cancellation events
(spec sections 6.4, 6.5). Triggered by `app.shared.consultation.port
.RealConsultationAdapter.reschedule_consultation_session` /
`cancel_consultation_session`, called from Appointments' own outbox
dispatcher — same wiring rationale as `creation_service.py`.

Neither method enqueues a domain event: spec section 25's event list has
no `ConsultationRescheduled`, and cancellation before start already has
`ConsultationCancelled`; a reschedule is expressed as updated
`consultations` columns plus a status-history row, matching spec 6.4's own
description ("Update scheduled timestamps... Preserve existing audit and
status history").
"""

from __future__ import annotations

import datetime
import uuid

from app.core.config import Settings
from app.modules.consultations.domain.enums import (
    ACTIVE_ENCOUNTER_STATUSES,
    VIRTUAL_DELIVERY_MODES,
    ConsultationStatus,
    ProvisioningStatus,
    is_transition_allowed,
)
from app.modules.consultations.domain.events import ConsultationEvent
from app.modules.consultations.domain.models import (
    Consultation,
    ConsultationIncident,
    ConsultationStatusHistory,
)
from app.modules.consultations.domain.repositories import (
    AccessGrantRepository,
    CommunicationSessionRepository,
    ConsultationRepository,
    IncidentRepository,
    OutboxRepository,
    ParticipantRepository,
    StatusHistoryRepository,
)


class AppointmentEventService:
    def __init__(
        self,
        consultation_repo: ConsultationRepository,
        participant_repo: ParticipantRepository,
        access_grant_repo: AccessGrantRepository,
        communication_session_repo: CommunicationSessionRepository,
        status_history_repo: StatusHistoryRepository,
        incident_repo: IncidentRepository,
        outbox_repo: OutboxRepository,
        settings: Settings,
    ) -> None:
        self._consultations = consultation_repo
        self._participants = participant_repo
        self._access_grants = access_grant_repo
        self._sessions = communication_session_repo
        self._status_history = status_history_repo
        self._incidents = incident_repo
        self._outbox = outbox_repo
        self._settings = settings

    async def handle_rescheduled(
        self,
        appointment_id: uuid.UUID,
        *,
        delivery_mode: str,
        new_start_at: datetime.datetime,
        new_end_at: datetime.datetime,
        now: datetime.datetime,
    ) -> Consultation | None:
        found = await self._consultations.get_by_appointment_id(appointment_id)
        if found is None:
            return None
        consultation = await self._consultations.get_by_id_for_update(found.id)
        if consultation is None:
            return None

        if consultation.status in ACTIVE_ENCOUNTER_STATUSES:
            await self._incidents.add(
                ConsultationIncident(
                    consultation_id=consultation.id,
                    category="OTHER",
                    severity="HIGH",
                    summary="Appointment reschedule received for an in-progress consultation; rejected to operational "
                    "review.",
                )
            )
            return consultation

        if consultation.scheduled_start_at == new_start_at and consultation.scheduled_end_at == new_end_at:
            return consultation

        consultation.scheduled_start_at = new_start_at
        consultation.scheduled_end_at = new_end_at
        consultation.join_window_opens_at = new_start_at - datetime.timedelta(
            minutes=self._settings.consultation_join_window_before_minutes
        )
        consultation.join_window_closes_at = new_end_at + datetime.timedelta(
            minutes=self._settings.consultation_join_window_after_minutes
        )
        consultation.documentation_due_at = new_end_at + datetime.timedelta(
            hours=self._settings.consultation_documentation_due_hours
        )

        participants = await self._participants.list_for_consultation(consultation.id)
        for participant in participants:
            await self._access_grants.revoke_all_for_participant(
                participant.id, reason="CONSULTATION_RESCHEDULED", now=now
            )
            participant.join_eligible_from = consultation.join_window_opens_at
            participant.join_eligible_until = consultation.join_window_closes_at

        active_session = await self._sessions.get_active_for_consultation(consultation.id)
        if active_session is not None:
            active_session.status = "CANCELLED"
            active_session.ended_at = now
            consultation.current_communication_session_id = None
            consultation.provisioning_status = (
                ProvisioningStatus.NOT_REQUESTED.value
                if delivery_mode in VIRTUAL_DELIVERY_MODES
                else ProvisioningStatus.NOT_REQUIRED.value
            )
            if consultation.status == ConsultationStatus.READY.value:
                consultation.status = ConsultationStatus.SCHEDULED.value

        await self._status_history.add(
            ConsultationStatusHistory(
                consultation_id=consultation.id,
                status_dimension="OPERATIONAL",
                previous_status=consultation.status,
                new_status=consultation.status,
                actor_type="SYSTEM",
                source_type="APPOINTMENT_RESCHEDULED",
                source_reference=str(appointment_id),
            )
        )
        return consultation

    async def handle_cancelled(
        self, appointment_id: uuid.UUID, *, reason_code: str, now: datetime.datetime
    ) -> Consultation | None:
        found = await self._consultations.get_by_appointment_id(appointment_id)
        if found is None:
            return None
        consultation = await self._consultations.get_by_id_for_update(found.id)
        if consultation is None:
            return None

        if consultation.status in ACTIVE_ENCOUNTER_STATUSES:
            await self._incidents.add(
                ConsultationIncident(
                    consultation_id=consultation.id,
                    category="OTHER",
                    severity="CRITICAL",
                    summary="Appointment cancelled while the consultation is in progress; requires an authorised "
                    "termination decision.",
                )
            )
            return consultation

        if not is_transition_allowed(consultation.status, ConsultationStatus.CANCELLED.value):
            return consultation

        previous = consultation.status
        consultation.status = ConsultationStatus.CANCELLED.value
        consultation.cancelled_at = now
        consultation.cancellation_reason_code = reason_code

        participants = await self._participants.list_for_consultation(consultation.id)
        for participant in participants:
            await self._access_grants.revoke_all_for_participant(
                participant.id, reason="CONSULTATION_CANCELLED", now=now
            )

        active_session = await self._sessions.get_active_for_consultation(consultation.id)
        if active_session is not None:
            active_session.status = "CANCELLED"
            active_session.ended_at = now
            consultation.current_communication_session_id = None

        await self._status_history.add(
            ConsultationStatusHistory(
                consultation_id=consultation.id,
                status_dimension="OPERATIONAL",
                previous_status=previous,
                new_status=consultation.status,
                actor_type="SYSTEM",
                reason_code=reason_code,
                source_type="APPOINTMENT_CANCELLED",
                source_reference=str(appointment_id),
            )
        )
        await self._outbox.enqueue(
            ConsultationEvent.CANCELLED,
            {"consultationId": str(consultation.id), "appointmentId": str(appointment_id), "reasonCode": reason_code},
            aggregate_id=consultation.id,
            aggregate_version=consultation.version,
        )
        return consultation
