"""Patient-visible consultation summary (spec section 16.6). Built from the
latest *signed* encounter-note version's patient-facing fields plus
patient-visible diagnoses and the recorded outcome — never the provider-
private fields (`privateProviderNotes`, `examinationOrObservations`,
internal `chiefComplaint`/`assessment` reasoning stay out).
"""

from __future__ import annotations

import json
import uuid

from app.modules.consultations.domain.exceptions import ConsultationError
from app.modules.consultations.domain.repositories import (
    ConsultationRepository,
    DiagnosisRepository,
    NoteRepository,
    NoteVersionRepository,
    OutcomeRepository,
)
from app.modules.consultations.infrastructure.crypto import ContentCipher


class SummaryService:
    def __init__(
        self,
        consultation_repo: ConsultationRepository,
        note_repo: NoteRepository,
        note_version_repo: NoteVersionRepository,
        diagnosis_repo: DiagnosisRepository,
        outcome_repo: OutcomeRepository,
        cipher: ContentCipher,
    ) -> None:
        self._consultations = consultation_repo
        self._notes = note_repo
        self._versions = note_version_repo
        self._diagnoses = diagnosis_repo
        self._outcomes = outcome_repo
        self._cipher = cipher

    async def get_for_patient(self, consultation_id: uuid.UUID, patient_id: uuid.UUID) -> dict:
        consultation = await self._consultations.get_by_id(consultation_id)
        if consultation is None or consultation.patient_id != patient_id:
            raise ConsultationError.for_code("CONSULTATION_NOT_FOUND")

        note = await self._notes.get_for_author(consultation_id, consultation.provider_id, note_type="ENCOUNTER_NOTE")
        if note is None or note.latest_signed_version_id is None:
            raise ConsultationError.for_code("CONSULTATION_SUMMARY_NOT_AVAILABLE")

        version = await self._versions.get_by_id(note.latest_signed_version_id)
        if version is None:
            raise ConsultationError.for_code("CONSULTATION_SUMMARY_NOT_AVAILABLE")
        content = json.loads(self._cipher.decrypt(version.content_ciphertext))

        diagnoses = await self._diagnoses.list_for_consultation(consultation_id, active_only=True)
        visible_diagnoses = [
            {"display": d.display, "code": d.code, "codingSystem": d.coding_system}
            for d in diagnoses
            if d.patient_visible
        ]

        outcome = await self._outcomes.get_for_consultation(consultation_id)

        return {
            "consultationId": str(consultation_id),
            "signedAt": note.signed_at.isoformat() if note.signed_at else None,
            "patientInstructions": content.get("patientInstructions"),
            "followUp": content.get("followUp"),
            "diagnoses": visible_diagnoses,
            "disposition": outcome.disposition if outcome else None,
            "followUpRecommended": outcome.follow_up_recommended if outcome else False,
            "followUpTargetDate": outcome.follow_up_target_date.isoformat()
            if outcome and outcome.follow_up_target_date
            else None,
            "prescriptionId": str(outcome.prescription_id) if outcome and outcome.prescription_id else None,
            "referralId": str(outcome.referral_id) if outcome and outcome.referral_id else None,
        }
