"""Consultation retrieval and patient/provider/back-office projections
(spec sections 9, 21). A `404`/`CONSULTATION_NOT_FOUND` is used to conceal
existence from a caller with no relationship to the consultation (spec
29.4), the same "404 SHOULD conceal a resource when revealing existence
would be a privacy risk" rule Providers/Appointments already apply.
"""

from __future__ import annotations

import datetime
import uuid

from app.modules.consultations.domain.enums import (
    VIRTUAL_DELIVERY_MODES,
    ConsentState,
    ConsultationStatus,
    ProvisioningStatus,
)
from app.modules.consultations.domain.exceptions import ConsultationError
from app.modules.consultations.domain.models import (
    Consultation,
    ConsultationIncident,
    ConsultationStatusHistory,
)
from app.modules.consultations.domain.repositories import (
    ConsentRepository,
    ConsultationRepository,
    IncidentRepository,
    ParticipantRepository,
    StatusHistoryRepository,
)


class ConsultationQueryService:
    def __init__(
        self,
        consultation_repo: ConsultationRepository,
        participant_repo: ParticipantRepository,
        consent_repo: ConsentRepository,
        status_history_repo: StatusHistoryRepository,
        incident_repo: IncidentRepository,
    ) -> None:
        self._consultations = consultation_repo
        self._participants = participant_repo
        self._consents = consent_repo
        self._status_history = status_history_repo
        self._incidents = incident_repo

    async def require(self, consultation_id: uuid.UUID) -> Consultation:
        consultation = await self._consultations.get_by_id(consultation_id)
        if consultation is None:
            raise ConsultationError.for_code("CONSULTATION_NOT_FOUND")
        return consultation

    async def require_by_appointment(self, appointment_id: uuid.UUID) -> Consultation:
        consultation = await self._consultations.get_by_appointment_id(appointment_id)
        if consultation is None:
            raise ConsultationError.for_code("CONSULTATION_NOT_FOUND")
        return consultation

    async def get_for_patient(self, consultation_id: uuid.UUID, patient_id: uuid.UUID) -> Consultation:
        consultation = await self.require(consultation_id)
        if consultation.patient_id != patient_id:
            raise ConsultationError.for_code("CONSULTATION_NOT_FOUND")
        return consultation

    async def get_for_provider(self, consultation_id: uuid.UUID, provider_id: uuid.UUID) -> Consultation:
        consultation = await self.require(consultation_id)
        if consultation.provider_id != provider_id:
            raise ConsultationError.for_code("CONSULTATION_NOT_FOUND")
        return consultation

    async def get_by_appointment_for_patient(self, appointment_id: uuid.UUID, patient_id: uuid.UUID) -> Consultation:
        consultation = await self._consultations.get_by_appointment_id(appointment_id)
        if consultation is None or consultation.patient_id != patient_id:
            raise ConsultationError.for_code("CONSULTATION_NOT_FOUND")
        return consultation

    async def get_by_appointment_for_provider(self, appointment_id: uuid.UUID, provider_id: uuid.UUID) -> Consultation:
        consultation = await self._consultations.get_by_appointment_id(appointment_id)
        if consultation is None or consultation.provider_id != provider_id:
            raise ConsultationError.for_code("CONSULTATION_NOT_FOUND")
        return consultation

    async def list_for_patient(self, patient_id: uuid.UUID, **filters) -> tuple[list[Consultation], int]:
        return await self._consultations.list_for_patient(patient_id, **filters)

    async def list_for_provider(self, provider_id: uuid.UUID, **filters) -> tuple[list[Consultation], int]:
        return await self._consultations.list_for_provider(provider_id, **filters)

    async def search(self, **filters) -> tuple[list[Consultation], int]:
        """Spec 21.1 — back-office operational search. Returns bare
        `Consultation` rows only (operational metadata); the route layer
        is responsible for never projecting clinical content from these
        (spec 21.1: "Clinical notes, diagnoses, messages, recordings, and
        attachments are not returned").
        """
        return await self._consultations.search(**filters)

    async def get_operational_detail(
        self, consultation_id: uuid.UUID
    ) -> tuple[Consultation, list[ConsultationStatusHistory], list[ConsultationIncident]]:
        """Spec 21.2 — operational detail. Deliberately excludes clinical
        content (notes, diagnoses, messages) — those require a separate,
        purpose-bound elevated clinical-access permission this endpoint
        does not grant.
        """
        consultation = await self.require(consultation_id)
        status_history = await self._status_history.list_for_consultation(consultation_id)
        incidents = await self._incidents.list_for_consultation(consultation_id)
        return consultation, status_history, incidents

    async def compute_required_actions(self, consultation: Consultation) -> list[str]:
        actions: list[str] = []
        if consultation.consent_state in {ConsentState.PENDING.value, ConsentState.EXPIRED.value}:
            actions.append("ACCEPT_TELECONSULTATION_CONSENT")
        if consultation.consent_state == ConsentState.DECLINED.value:
            actions.append("CONSENT_DECLINED")
        if (
            consultation.delivery_mode in VIRTUAL_DELIVERY_MODES
            and consultation.provisioning_status not in {ProvisioningStatus.READY.value, ProvisioningStatus.NOT_REQUIRED.value}
        ):
            actions.append("AWAIT_COMMUNICATION_SESSION")
        return actions

    def compute_join_eligible(self, consultation: Consultation, *, now: datetime.datetime) -> bool:
        if consultation.consent_state != ConsentState.SATISFIED.value:
            return False
        if not (consultation.join_window_opens_at <= now <= consultation.join_window_closes_at):
            return False
        if consultation.status not in {
            ConsultationStatus.READY.value,
            ConsultationStatus.WAITING_ROOM.value,
            ConsultationStatus.IN_PROGRESS.value,
        }:
            return False
        if (
            consultation.delivery_mode in VIRTUAL_DELIVERY_MODES
            and consultation.provisioning_status != ProvisioningStatus.READY.value
        ):
            return False
        return True
