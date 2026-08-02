"""Consultation consent capture and withdrawal (spec section 10.1-10.2).

Consent capture is append-only (spec 26.4): each decision is a new
`consultation_consents` row, never an update of a prior one. Withdrawal is
the one narrow exception the spec's own DDL carves out — it sets
`withdrawn_at`/`withdrawal_reason` on the specific granted row being
withdrawn, preserving (not erasing) the original evidence, exactly as
spec 10.1 requires ("MUST NOT silently destroy the record of already
lawful processing").
"""

from __future__ import annotations

import datetime
import uuid

from app.modules.consultations.domain.enums import (
    ACTIVE_ENCOUNTER_STATUSES,
    BASE_MANDATORY_CONSENT_TYPES,
    VIRTUAL_DELIVERY_MODES,
    ConsentState,
)
from app.modules.consultations.domain.events import ConsultationEvent
from app.modules.consultations.domain.exceptions import ConsultationError
from app.modules.consultations.domain.models import Consultation, ConsultationConsent, ConsultationIncident
from app.modules.consultations.domain.repositories import (
    ConsentRepository,
    ConsultationRepository,
    IncidentRepository,
    OutboxRepository,
    ParticipantRepository,
)
from app.modules.consultations.infrastructure.identity_adapter import IdentityAdapter

_TERMINAL_STATUSES = frozenset({"CANCELLED", "FAILED"})


class ConsentService:
    def __init__(
        self,
        consultation_repo: ConsultationRepository,
        participant_repo: ParticipantRepository,
        consent_repo: ConsentRepository,
        incident_repo: IncidentRepository,
        outbox_repo: OutboxRepository,
        identity: IdentityAdapter,
    ) -> None:
        self._consultations = consultation_repo
        self._participants = participant_repo
        self._consents = consent_repo
        self._incidents = incident_repo
        self._outbox = outbox_repo
        self._identity = identity

    async def list_for_consultation(self, consultation_id: uuid.UUID) -> list[ConsultationConsent]:
        return await self._consents.list_for_consultation(consultation_id)

    async def capture(
        self,
        consultation_id: uuid.UUID,
        *,
        actor_user_id: uuid.UUID,
        consent_type: str,
        policy_code: str,
        policy_version: str,
        decision: str,
        capture_method: str,
        subject_patient_id: uuid.UUID | None,
        ip_address: str | None,
        user_agent: str | None,
        now: datetime.datetime,
    ) -> ConsultationConsent:
        consultation = await self._consultations.get_by_id_for_update(consultation_id)
        if consultation is None:
            raise ConsultationError.for_code("CONSULTATION_NOT_FOUND")
        if consultation.status in _TERMINAL_STATUSES:
            raise ConsultationError.for_code("CONSULTATION_STATE_INVALID")

        participant = await self._participants.get_for_user(consultation_id, actor_user_id)
        if participant is None:
            raise ConsultationError.for_code("CONSULTATION_PARTICIPANT_NOT_AUTHORISED")

        if subject_patient_id is not None and subject_patient_id != actor_user_id:
            authorised = await self._identity.validate_guardian_authority(actor_user_id, subject_patient_id)
            if not authorised:
                raise ConsultationError.for_code("CONSULTATION_GUARDIAN_AUTHORITY_INVALID")

        consent = ConsultationConsent(
            consultation_id=consultation_id,
            participant_id=participant.id,
            consent_type=consent_type,
            policy_code=policy_code,
            policy_version=policy_version,
            decision=decision,
            capture_method=capture_method,
            subject_patient_id=subject_patient_id,
            granted_by_user_id=actor_user_id,
            ip_address=ip_address,
            user_agent=user_agent,
            decided_at=now,
        )
        await self._consents.add(consent)

        await self._recompute_consent_state(consultation)

        await self._outbox.enqueue(
            ConsultationEvent.CONSENT_GRANTED if decision == "GRANTED" else ConsultationEvent.CONSENT_DECLINED,
            {"consultationId": str(consultation_id), "consentType": consent_type, "participantId": str(participant.id)},
            aggregate_id=consultation_id,
            aggregate_version=consultation.version,
        )
        return consent

    async def withdraw(
        self,
        consultation_id: uuid.UUID,
        consent_id: uuid.UUID,
        *,
        actor_user_id: uuid.UUID,
        reason: str,
        now: datetime.datetime,
    ) -> ConsultationConsent:
        consultation = await self._consultations.get_by_id_for_update(consultation_id)
        if consultation is None:
            raise ConsultationError.for_code("CONSULTATION_NOT_FOUND")

        participant = await self._participants.get_for_user(consultation_id, actor_user_id)
        if participant is None:
            raise ConsultationError.for_code("CONSULTATION_PARTICIPANT_NOT_AUTHORISED")

        consents = await self._consents.list_for_consultation(consultation_id)
        consent = next((c for c in consents if c.id == consent_id), None)
        if consent is None:
            raise ConsultationError.for_code("CONSULTATION_NOT_FOUND", "The consent record was not found.")
        if consent.participant_id != participant.id:
            raise ConsultationError.for_code("CONSULTATION_PARTICIPANT_NOT_AUTHORISED")
        if consent.withdrawn_at is not None:
            return consent

        consent.withdrawn_at = now
        consent.withdrawal_reason = reason

        await self._recompute_consent_state(consultation)

        if consultation.status in ACTIVE_ENCOUNTER_STATUSES:
            await self._incidents.add(
                ConsultationIncident(
                    consultation_id=consultation_id,
                    category="CONSENT_CONCERN",
                    severity="HIGH",
                    summary=f"Consent ({consent.consent_type}) was withdrawn during an active encounter.",
                )
            )

        await self._outbox.enqueue(
            ConsultationEvent.CONSENT_WITHDRAWN,
            {
                "consultationId": str(consultation_id),
                "consentType": consent.consent_type,
                "participantId": str(participant.id),
            },
            aggregate_id=consultation_id,
            aggregate_version=consultation.version,
        )
        return consent

    async def _recompute_consent_state(self, consultation: Consultation) -> None:
        mandatory = set(BASE_MANDATORY_CONSENT_TYPES)
        if consultation.delivery_mode not in VIRTUAL_DELIVERY_MODES:
            mandatory.discard("TELECONSULTATION")

        care_subject = await self._participants.get_care_subject(consultation.id)
        if care_subject is None:
            return

        any_declined = False
        any_withdrawn = False
        all_satisfied = True
        for consent_type in mandatory:
            latest = await self._consents.get_latest(consultation.id, care_subject.id, consent_type)
            if latest is None:
                all_satisfied = False
            elif latest.withdrawn_at is not None:
                all_satisfied = False
                any_withdrawn = True
            elif latest.decision == "DECLINED":
                all_satisfied = False
                any_declined = True

        if any_declined:
            consultation.consent_state = ConsentState.DECLINED.value
        elif any_withdrawn:
            consultation.consent_state = ConsentState.WITHDRAWN.value
        elif all_satisfied:
            consultation.consent_state = ConsentState.SATISFIED.value
        else:
            consultation.consent_state = ConsentState.PENDING.value
