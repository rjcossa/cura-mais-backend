"""Medical Records module port (Consultation spec section 23.9) and a mock
adapter standing in for it. Same rationale as `app.shared.prescriptions.
port` — the real longitudinal-record module doesn't exist yet.

The handoff MUST be asynchronous and idempotent, and Medical-Records
failure MUST NOT roll back a signed note (spec 23.9) — this module's own
outbox dispatcher is exactly that asynchronous, retryable boundary; the
call into this port happens during outbox delivery, never inline with
`note_service.sign_note`/`amend_note`'s own transaction.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Protocol


@dataclass(slots=True)
class MedicalRecordArtifactResult:
    artifact_id: uuid.UUID
    status: str


class MedicalRecordPort(Protocol):
    async def create_consultation_artifact(
        self,
        *,
        consultation_id: uuid.UUID,
        signed_note_version_id: uuid.UUID,
        content_hash: str,
        diagnoses: list[dict],
        observations: list[dict],
        outcome: dict | None,
        attachment_references: list[uuid.UUID],
        idempotency_reference: str,
    ) -> MedicalRecordArtifactResult: ...

    async def amend_consultation_artifact(
        self,
        *,
        consultation_id: uuid.UUID,
        amended_note_version_id: uuid.UUID,
        base_signed_version_id: uuid.UUID,
        content_hash: str,
        idempotency_reference: str,
    ) -> MedicalRecordArtifactResult: ...


class MockMedicalRecordAdapter:
    def __init__(self) -> None:
        self._by_reference: dict[str, uuid.UUID] = {}
        self._status: dict[uuid.UUID, str] = {}

    async def create_consultation_artifact(
        self,
        *,
        consultation_id: uuid.UUID,
        signed_note_version_id: uuid.UUID,
        content_hash: str,
        diagnoses: list[dict],
        observations: list[dict],
        outcome: dict | None,
        attachment_references: list[uuid.UUID],
        idempotency_reference: str,
    ) -> MedicalRecordArtifactResult:
        existing = self._by_reference.get(idempotency_reference)
        if existing is not None:
            return MedicalRecordArtifactResult(artifact_id=existing, status=self._status[existing])
        artifact_id = uuid.uuid4()
        self._by_reference[idempotency_reference] = artifact_id
        self._status[artifact_id] = "CREATED"
        return MedicalRecordArtifactResult(artifact_id=artifact_id, status="CREATED")

    async def amend_consultation_artifact(
        self,
        *,
        consultation_id: uuid.UUID,
        amended_note_version_id: uuid.UUID,
        base_signed_version_id: uuid.UUID,
        content_hash: str,
        idempotency_reference: str,
    ) -> MedicalRecordArtifactResult:
        existing = self._by_reference.get(idempotency_reference)
        if existing is not None:
            return MedicalRecordArtifactResult(artifact_id=existing, status=self._status[existing])
        artifact_id = uuid.uuid4()
        self._by_reference[idempotency_reference] = artifact_id
        self._status[artifact_id] = "AMENDED"
        return MedicalRecordArtifactResult(artifact_id=artifact_id, status="AMENDED")


_adapter: MockMedicalRecordAdapter | None = None


def get_medical_record_adapter() -> MockMedicalRecordAdapter:
    global _adapter
    if _adapter is None:
        _adapter = MockMedicalRecordAdapter()
    return _adapter
