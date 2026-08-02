"""Consultation creation from a confirmed appointment (spec section 6).

Triggered by `app.shared.consultation.port.RealConsultationAdapter
.request_consultation_session`, which is itself invoked by Appointments'
own outbox dispatcher when it delivers an `AppointmentConfirmed` event —
see that adapter's module docstring for why this is where "consuming
AppointmentConfirmed" actually happens in this codebase's idiom.
"""

from __future__ import annotations

import datetime
import uuid

from app.core.config import Settings
from app.modules.consultations.domain.enums import (
    DEFAULT_CAPABILITIES_BY_DELIVERY_MODE,
    VIRTUAL_DELIVERY_MODES,
    ConsentState,
    ConsultationStatus,
    DocumentationStatus,
    ProvisioningStatus,
)
from app.modules.consultations.domain.events import ConsultationEvent
from app.modules.consultations.domain.exceptions import ConsultationError
from app.modules.consultations.domain.models import (
    Consultation,
    ConsultationParticipant,
    ConsultationStatusHistory,
)
from app.modules.consultations.domain.repositories import (
    ConsultationRepository,
    OutboxRepository,
    ParticipantRepository,
    StatusHistoryRepository,
)
from app.modules.consultations.infrastructure.appointments_adapter import AppointmentsAdapter
from app.modules.consultations.infrastructure.identity_adapter import IdentityAdapter
from app.modules.consultations.infrastructure.providers_adapter import ProvidersAdapter

_ELIGIBLE_APPOINTMENT_STATUSES = frozenset({"CONFIRMED", "CHECK_IN_OPEN", "CHECKED_IN", "IN_PROGRESS", "COMPLETED"})


class CreationService:
    def __init__(
        self,
        consultation_repo: ConsultationRepository,
        participant_repo: ParticipantRepository,
        status_history_repo: StatusHistoryRepository,
        outbox_repo: OutboxRepository,
        appointments: AppointmentsAdapter,
        providers: ProvidersAdapter,
        identity: IdentityAdapter,
        settings: Settings,
    ) -> None:
        self._consultations = consultation_repo
        self._participants = participant_repo
        self._status_history = status_history_repo
        self._outbox = outbox_repo
        self._appointments = appointments
        self._providers = providers
        self._identity = identity
        self._settings = settings

    async def create_from_confirmed_appointment(
        self, appointment_id: uuid.UUID, *, now: datetime.datetime
    ) -> Consultation:
        existing = await self._consultations.get_by_appointment_id(appointment_id)
        if existing is not None:
            return existing

        appointment = await self._appointments.get_appointment(appointment_id)
        if appointment is None or appointment.status not in _ELIGIBLE_APPOINTMENT_STATUSES:
            raise ConsultationError.for_code("CONSULTATION_APPOINTMENT_INVALID")

        provider_summary = await self._providers.get_provider(appointment.provider_id)
        if provider_summary is None or not provider_summary.bookable:
            raise ConsultationError.for_code("CONSULTATION_PROVIDER_INVALID")

        patient_participant = await self._appointments.get_patient_participant(appointment_id)
        if patient_participant is None or patient_participant.patient_id is None:
            raise ConsultationError.for_code("CONSULTATION_PATIENT_INVALID")

        patient_display_name = await self._identity.get_display_name(patient_participant.patient_id, fallback="Patient")
        provider_display_name = provider_summary.display_name or "Provider"

        delivery_mode = appointment.delivery_mode
        virtual = delivery_mode in VIRTUAL_DELIVERY_MODES

        join_opens = appointment.start_at - datetime.timedelta(
            minutes=self._settings.consultation_join_window_before_minutes
        )
        join_closes = appointment.end_at + datetime.timedelta(
            minutes=self._settings.consultation_join_window_after_minutes
        )
        documentation_due = appointment.end_at + datetime.timedelta(
            hours=self._settings.consultation_documentation_due_hours
        )

        consultation = Consultation(
            consultation_number=await self._generate_number(now),
            appointment_id=appointment.id,
            provider_id=appointment.provider_id,
            patient_id=patient_participant.patient_id,
            dependant_id=patient_participant.dependant_id,
            service_id=appointment.service_id,
            location_id=appointment.location_id,
            institution_id=appointment.institution_id,
            delivery_mode=delivery_mode,
            status=ConsultationStatus.SCHEDULED.value,
            provisioning_status=(
                ProvisioningStatus.NOT_REQUESTED.value if virtual else ProvisioningStatus.NOT_REQUIRED.value
            ),
            documentation_status=DocumentationStatus.NOT_STARTED.value,
            consent_state=ConsentState.PENDING.value,
            scheduled_start_at=appointment.start_at,
            scheduled_end_at=appointment.end_at,
            join_window_opens_at=join_opens,
            join_window_closes_at=join_closes,
            documentation_due_at=documentation_due,
            appointment_snapshot={
                "appointmentNumber": appointment.appointment_number,
                "startAt": appointment.start_at.isoformat(),
                "endAt": appointment.end_at.isoformat(),
                "deliveryMode": delivery_mode,
                "locationSnapshot": appointment.location_snapshot,
            },
            provider_snapshot=appointment.provider_snapshot
            or {"id": str(appointment.provider_id), "displayName": provider_display_name},
            patient_snapshot={"id": str(patient_participant.patient_id), "displayName": patient_display_name},
            service_snapshot=appointment.service_snapshot or {"id": str(appointment.service_id)},
            screening_response_id=appointment.screening_response_id,
        )
        await self._consultations.add(consultation)

        capabilities = DEFAULT_CAPABILITIES_BY_DELIVERY_MODE.get(delivery_mode, [])

        await self._participants.add(
            ConsultationParticipant(
                consultation_id=consultation.id,
                participant_type="PRIMARY_PROVIDER",
                subject_reference_id=appointment.provider_id,
                identity_user_id=provider_summary.user_id,
                provider_id=appointment.provider_id,
                display_name_snapshot=provider_display_name,
                invitation_status="NOT_REQUIRED",
                attendance_status="EXPECTED",
                allowed_capabilities=capabilities,
                join_eligible_from=join_opens,
                join_eligible_until=join_closes,
            )
        )
        await self._participants.add(
            ConsultationParticipant(
                consultation_id=consultation.id,
                participant_type="DEPENDANT" if patient_participant.dependant_id else "PATIENT",
                subject_reference_id=patient_participant.dependant_id or patient_participant.patient_id,
                identity_user_id=patient_participant.user_id,
                patient_id=patient_participant.patient_id,
                display_name_snapshot=patient_display_name,
                invitation_status="NOT_REQUIRED",
                attendance_status="EXPECTED",
                allowed_capabilities=capabilities,
                join_eligible_from=join_opens,
                join_eligible_until=join_closes,
            )
        )

        await self._status_history.add(
            ConsultationStatusHistory(
                consultation_id=consultation.id,
                status_dimension="OPERATIONAL",
                previous_status=None,
                new_status=ConsultationStatus.SCHEDULED.value,
                actor_type="SYSTEM",
                source_type="APPOINTMENT_CONFIRMED",
                source_reference=str(appointment_id),
            )
        )

        await self._outbox.enqueue(
            ConsultationEvent.CREATED,
            {
                "consultationId": str(consultation.id),
                "consultationNumber": consultation.consultation_number,
                "appointmentId": str(appointment_id),
                "providerId": str(appointment.provider_id),
                "patientId": str(patient_participant.patient_id),
                "deliveryMode": delivery_mode,
            },
            aggregate_id=consultation.id,
            aggregate_version=consultation.version,
        )
        if virtual:
            await self._outbox.enqueue(
                ConsultationEvent.PROVISIONING_REQUESTED,
                {"consultationId": str(consultation.id)},
                aggregate_id=consultation.id,
                aggregate_version=consultation.version,
            )

        return consultation

    async def _generate_number(self, now: datetime.datetime) -> str:
        year = now.year
        count = await self._consultations.count_for_year(year)
        return f"CON-{year}-{count + 1:06d}"
