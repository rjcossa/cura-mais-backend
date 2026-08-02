"""Consultation diagnoses (spec section 17.1-17.2).

"Locked" (spec: "A diagnosis attached to a signed note cannot be
overwritten") is approximated at the consultation level — once
`documentation_status` reaches `SIGNED`/`AMENDED` every diagnosis on the
consultation is locked, rather than tracking a precise per-diagnosis
`note_version_id` backlink at sign time. Simpler, and matches the spec's
intent (the clinical record is finalised) without adding note-signing's
transaction another cross-aggregate write. Retraction remains allowed at
any time — it's the sanctioned "correction after signing" path, not a
locked mutation.
"""

from __future__ import annotations

import datetime
import uuid

from app.modules.consultations.domain.events import ConsultationEvent
from app.modules.consultations.domain.exceptions import ConsultationError
from app.modules.consultations.domain.models import ConsultationDiagnosis
from app.modules.consultations.domain.repositories import (
    ConsultationRepository,
    DiagnosisRepository,
    OutboxRepository,
)

_LOCKED_DOCUMENTATION_STATUSES = frozenset({"SIGNED", "AMENDED"})


class DiagnosisService:
    def __init__(
        self,
        consultation_repo: ConsultationRepository,
        diagnosis_repo: DiagnosisRepository,
        outbox_repo: OutboxRepository,
    ) -> None:
        self._consultations = consultation_repo
        self._diagnoses = diagnosis_repo
        self._outbox = outbox_repo

    async def list_for_consultation(self, consultation_id: uuid.UUID) -> list[ConsultationDiagnosis]:
        return await self._diagnoses.list_for_consultation(consultation_id)

    async def add(
        self,
        consultation_id: uuid.UUID,
        *,
        provider_id: uuid.UUID,
        diagnosis_type: str,
        coding_system: str | None,
        coding_system_version: str | None,
        code: str | None,
        display: str | None,
        clinical_text: str | None,
        rank: int | None,
        patient_visible: bool,
        now: datetime.datetime,
    ) -> ConsultationDiagnosis:
        consultation = await self._consultations.get_by_id(consultation_id)
        if consultation is None:
            raise ConsultationError.for_code("CONSULTATION_NOT_FOUND")
        if consultation.provider_id != provider_id:
            raise ConsultationError.for_code("CONSULTATION_PROVIDER_NOT_AUTHORISED")
        if not code and not clinical_text:
            raise ConsultationError.for_code("CONSULTATION_DIAGNOSIS_CODE_INVALID")

        diagnosis = ConsultationDiagnosis(
            consultation_id=consultation_id,
            recorded_by_provider_id=provider_id,
            diagnosis_type=diagnosis_type,
            coding_system=coding_system,
            coding_system_version=coding_system_version,
            code=code,
            display=display,
            clinical_text=clinical_text,
            rank=rank,
            patient_visible=patient_visible,
        )
        await self._diagnoses.add(diagnosis)
        await self._outbox.enqueue(
            ConsultationEvent.DIAGNOSIS_RECORDED,
            {"consultationId": str(consultation_id), "diagnosisId": str(diagnosis.id)},
            aggregate_id=consultation_id,
            aggregate_version=consultation.version,
        )
        return diagnosis

    async def update(
        self,
        consultation_id: uuid.UUID,
        diagnosis_id: uuid.UUID,
        *,
        provider_id: uuid.UUID,
        expected_version: int,
        fields: dict,
    ) -> ConsultationDiagnosis:
        consultation = await self._consultations.get_by_id(consultation_id)
        if consultation is None:
            raise ConsultationError.for_code("CONSULTATION_NOT_FOUND")
        if consultation.provider_id != provider_id:
            raise ConsultationError.for_code("CONSULTATION_PROVIDER_NOT_AUTHORISED")

        diagnosis = await self._diagnoses.get_by_id_for_update(diagnosis_id)
        if diagnosis is None or diagnosis.consultation_id != consultation_id:
            raise ConsultationError.for_code("CONSULTATION_DIAGNOSIS_NOT_FOUND")
        if consultation.documentation_status in _LOCKED_DOCUMENTATION_STATUSES:
            raise ConsultationError.for_code("CONSULTATION_DIAGNOSIS_LOCKED")
        if diagnosis.version != expected_version:
            raise ConsultationError.for_code("CONSULTATION_VERSION_CONFLICT")

        for field_name, value in fields.items():
            if value is not None:
                setattr(diagnosis, field_name, value)
        return diagnosis

    async def retract(
        self,
        consultation_id: uuid.UUID,
        diagnosis_id: uuid.UUID,
        *,
        provider_id: uuid.UUID,
        reason: str,
        now: datetime.datetime,
    ) -> ConsultationDiagnosis:
        consultation = await self._consultations.get_by_id(consultation_id)
        if consultation is None:
            raise ConsultationError.for_code("CONSULTATION_NOT_FOUND")
        if consultation.provider_id != provider_id:
            raise ConsultationError.for_code("CONSULTATION_PROVIDER_NOT_AUTHORISED")

        diagnosis = await self._diagnoses.get_by_id_for_update(diagnosis_id)
        if diagnosis is None or diagnosis.consultation_id != consultation_id:
            raise ConsultationError.for_code("CONSULTATION_DIAGNOSIS_NOT_FOUND")
        if diagnosis.status != "ACTIVE":
            return diagnosis

        diagnosis.status = "RETRACTED"
        diagnosis.retracted_at = now
        diagnosis.retraction_reason = reason
        return diagnosis
