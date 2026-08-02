"""Prescription, referral, and emergency-escalation orchestration (spec
section 19). The Consultation module MUST NOT create prescription tables
or prescribe directly (spec 19.1) — every command here is handed off to
the relevant `app/shared/*/port.py` mock, exactly like
`app.shared.consultation.port` stood in for this module before it existed
for real.

**Nutritionist prescribing restriction** (spec 19.1, handoff §2): both
DOCTOR and NUTRITIONIST hold `CONSULTATION_PRESCRIPTION_REQUEST` (RBAC
can't distinguish them), so the actual restriction is this explicit
business-rule check against the provider's `provider_type`. Kept as this
module's own local copy of "which provider types may prescribe" rather
than importing `app.modules.providers.domain.enums.PRESCRIBING_PROVIDER_TYPES`
directly — same cross-module domain-independence boundary
`domain.enums.DeliveryMode`'s docstring already establishes for this
module (read through the `ProvidersAdapter`, not the other module's
domain layer).

Referral/prescription results are opportunistically mirrored onto
`ConsultationOutcome.prescription_id`/`referral_id` when an outcome row
already exists (spec 4.12 lists these as outcome fields) — best-effort
only, since these commands may legitimately be issued before `complete()`
has created that row yet.
"""

from __future__ import annotations

import datetime
import uuid

from app.modules.consultations.domain.events import ConsultationEvent
from app.modules.consultations.domain.exceptions import ConsultationError
from app.modules.consultations.domain.models import Consultation, ConsultationIncident
from app.modules.consultations.domain.repositories import (
    ConsultationRepository,
    IncidentRepository,
    NoteRepository,
    OutboxRepository,
    OutcomeRepository,
)
from app.modules.consultations.infrastructure.crypto import CONTENT_KEY_REFERENCE, ContentCipher
from app.modules.consultations.infrastructure.providers_adapter import ProvidersAdapter
from app.shared.prescriptions.port import PrescriptionDraftResult, PrescriptionPort
from app.shared.referrals.port import ReferralDraftResult, ReferralPort

_PRESCRIBING_PROVIDER_TYPES = frozenset({"DOCTOR"})


class OutcomeOrchestrationService:
    def __init__(
        self,
        consultation_repo: ConsultationRepository,
        outcome_repo: OutcomeRepository,
        note_repo: NoteRepository,
        incident_repo: IncidentRepository,
        outbox_repo: OutboxRepository,
        providers: ProvidersAdapter,
        prescriptions: PrescriptionPort,
        referrals: ReferralPort,
        cipher: ContentCipher,
    ) -> None:
        self._consultations = consultation_repo
        self._outcomes = outcome_repo
        self._notes = note_repo
        self._incidents = incident_repo
        self._outbox = outbox_repo
        self._providers = providers
        self._prescriptions = prescriptions
        self._referrals = referrals
        self._cipher = cipher

    async def _load_for_provider(self, consultation_id: uuid.UUID, provider_id: uuid.UUID) -> Consultation:
        consultation = await self._consultations.get_by_id(consultation_id)
        if consultation is None:
            raise ConsultationError.for_code("CONSULTATION_NOT_FOUND")
        if consultation.provider_id != provider_id:
            raise ConsultationError.for_code("CONSULTATION_PROVIDER_NOT_AUTHORISED")
        return consultation

    async def _mirror_onto_outcome(self, consultation_id: uuid.UUID, **fields) -> None:
        outcome = await self._outcomes.get_for_consultation_for_update(consultation_id)
        if outcome is None:
            return
        for field_name, value in fields.items():
            setattr(outcome, field_name, value)

    async def request_prescription(
        self,
        consultation_id: uuid.UUID,
        *,
        provider_id: uuid.UUID,
        medication_lines: list[dict],
        clinical_justification: str | None,
        idempotency_reference: str,
    ) -> PrescriptionDraftResult:
        consultation = await self._load_for_provider(consultation_id, provider_id)

        provider = await self._providers.get_provider(provider_id)
        if provider is None or provider.provider_type not in _PRESCRIBING_PROVIDER_TYPES:
            raise ConsultationError.for_code(
                "CONSULTATION_PROVIDER_NOT_AUTHORISED", "This provider type is not authorised to request prescriptions."
            )

        try:
            result = await self._prescriptions.create_prescription_draft_from_consultation(
                consultation_id=consultation_id,
                patient_id=consultation.patient_id,
                provider_id=provider_id,
                medication_lines=medication_lines,
                clinical_justification=clinical_justification,
                idempotency_reference=idempotency_reference,
            )
        except Exception as exc:  # noqa: BLE001 - a port failure maps to a single clean error code
            raise ConsultationError.for_code("CONSULTATION_PRESCRIPTION_REQUEST_FAILED") from exc

        await self._mirror_onto_outcome(
            consultation_id, prescription_requested=True, prescription_id=result.prescription_id
        )
        await self._outbox.enqueue(
            ConsultationEvent.PRESCRIPTION_REQUESTED,
            {"consultationId": str(consultation_id), "prescriptionId": str(result.prescription_id)},
            aggregate_id=consultation_id,
            aggregate_version=consultation.version,
        )
        return result

    async def request_referral(
        self,
        consultation_id: uuid.UUID,
        *,
        provider_id: uuid.UUID,
        target_speciality: str | None,
        urgency: str,
        reason: str,
        idempotency_reference: str,
    ) -> ReferralDraftResult:
        consultation = await self._load_for_provider(consultation_id, provider_id)

        note = await self._notes.get_for_author(consultation_id, provider_id)
        signed_summary_reference = note.latest_signed_version_id if note is not None else None

        try:
            result = await self._referrals.create_referral_from_consultation(
                consultation_id=consultation_id,
                patient_id=consultation.patient_id,
                provider_id=provider_id,
                target_speciality=target_speciality,
                urgency=urgency,
                reason=reason,
                signed_summary_reference=signed_summary_reference,
                idempotency_reference=idempotency_reference,
            )
        except Exception as exc:  # noqa: BLE001 - a port failure maps to a single clean error code
            raise ConsultationError.for_code("CONSULTATION_REFERRAL_REQUEST_FAILED") from exc

        await self._mirror_onto_outcome(consultation_id, referral_requested=True, referral_id=result.referral_id)
        await self._outbox.enqueue(
            ConsultationEvent.REFERRAL_REQUESTED,
            {"consultationId": str(consultation_id), "referralId": str(result.referral_id)},
            aggregate_id=consultation_id,
            aggregate_version=consultation.version,
        )
        return result

    async def escalate_emergency(
        self,
        consultation_id: uuid.UUID,
        *,
        provider_id: uuid.UUID,
        actor_user_id: uuid.UUID,
        reason_code: str,
        severity: str,
        comments: str | None,
        now: datetime.datetime,
    ) -> ConsultationIncident:
        consultation = await self._consultations.get_by_id_for_update(consultation_id)
        if consultation is None:
            raise ConsultationError.for_code("CONSULTATION_NOT_FOUND")
        if consultation.provider_id != provider_id:
            raise ConsultationError.for_code("CONSULTATION_PROVIDER_NOT_AUTHORISED")

        details_ciphertext = self._cipher.encrypt(comments) if comments else None
        incident = ConsultationIncident(
            consultation_id=consultation_id,
            category="EMERGENCY_ESCALATION",
            severity=severity,
            summary=f"Emergency escalation declared: {reason_code}",
            details_ciphertext=details_ciphertext,
            details_key_reference=CONTENT_KEY_REFERENCE if details_ciphertext else None,
            raised_by_user_id=actor_user_id,
        )
        await self._incidents.add(incident)

        consultation.emergency_escalation = True
        await self._mirror_onto_outcome(consultation_id, emergency_escalation=True)

        await self._outbox.enqueue(
            ConsultationEvent.EMERGENCY_ESCALATION_DECLARED,
            {"consultationId": str(consultation_id), "incidentId": str(incident.id), "reasonCode": reason_code},
            aggregate_id=consultation_id,
            aggregate_version=consultation.version,
        )
        return incident
