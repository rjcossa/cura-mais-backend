"""Prescription document generation/status and pharmacy access grants
(spec sections 11.10's document request, 12.3-12.6; iteration 4).

`app.shared.documents.port.DocumentPort` has no download-URL method (only
upload-request/confirm/status/metadata/deletion — it's shaped for
*user-uploaded* files, not module-generated PDFs). Same honest-gap posture
already documented for Consultations' attachments (`AttachmentOut` never
fabricates a download URL either): `get_document_status` here returns
document metadata only, never a URL that doesn't actually exist.
"""

from __future__ import annotations

import datetime
import hashlib
import hmac
import secrets
import uuid

from app.core.config import Settings
from app.modules.prescriptions.domain.events import PrescriptionEvent
from app.modules.prescriptions.domain.exceptions import PrescriptionError
from app.modules.prescriptions.domain.models import (
    PrescriptionAccessGrant,
    PrescriptionDocument,
)
from app.modules.prescriptions.domain.repositories import (
    AccessGrantRepository,
    DocumentRepository,
    OutboxRepository,
    PrescriptionRepository,
)
from app.shared.documents.port import DocumentPort


def _hash_token(value: str, pepper: str) -> str:
    return hmac.new(pepper.encode(), value.encode(), hashlib.sha256).hexdigest()


class DocumentAccessService:
    def __init__(
        self,
        prescription_repo: PrescriptionRepository,
        document_repo: DocumentRepository,
        access_grant_repo: AccessGrantRepository,
        outbox_repo: OutboxRepository,
        documents: DocumentPort,
        settings: Settings,
    ) -> None:
        self._prescriptions = prescription_repo
        self._documents = document_repo
        self._grants = access_grant_repo
        self._outbox = outbox_repo
        self._documents_port = documents
        self._settings = settings

    async def request_generation(
        self, prescription_id: uuid.UUID, *, canonical_payload_hash: str, now: datetime.datetime
    ) -> PrescriptionDocument:
        """Called by the outbox dispatcher when it delivers
        `PrescriptionDocumentRequested` (spec 21.7: generation is
        asynchronous) — not from the request/response cycle that issued
        the prescription."""
        existing = await self._documents.get_active_for_prescription(prescription_id)
        if existing is not None and existing.generation_status == "AVAILABLE":
            return existing

        document = existing or PrescriptionDocument(
            prescription_id=prescription_id, canonical_payload_hash=canonical_payload_hash, generation_status="PENDING"
        )
        if existing is None:
            await self._documents.add(document)

        document.generation_attempt_count += 1
        upload = await self._documents_port.create_upload_request(
            document_type="PRESCRIPTION_PDF",
            file_name=f"{prescription_id}.pdf",
            mime_type="application/pdf",
            file_size=0,
        )
        status = await self._documents_port.confirm_upload(upload.document_id, checksum=canonical_payload_hash)
        document.document_id = upload.document_id
        document.generation_status = "AVAILABLE" if status == "AVAILABLE" else "FAILED"
        document.generated_at = now if document.generation_status == "AVAILABLE" else None
        document.updated_at = now

        await self._outbox.enqueue(
            PrescriptionEvent.DOCUMENT_AVAILABLE,
            {"prescriptionId": str(prescription_id), "documentId": str(document.document_id)},
            aggregate_id=prescription_id,
        )
        return document

    async def get_document_status(self, prescription_id: uuid.UUID, *, patient_id: uuid.UUID) -> PrescriptionDocument:
        prescription = await self._prescriptions.get_by_id(prescription_id)
        if prescription is None or prescription.patient_id != patient_id:
            raise PrescriptionError.for_code("PRESCRIPTION_NOT_FOUND")
        document = await self._documents.get_active_for_prescription(prescription_id)
        if document is None:
            raise PrescriptionError.for_code("PRESCRIPTION_DOCUMENT_NOT_AVAILABLE")
        return document

    async def grant_access(
        self,
        prescription_id: uuid.UUID,
        *,
        patient_id: uuid.UUID,
        pharmacy_id: uuid.UUID,
        pharmacy_branch_id: uuid.UUID | None,
        purpose: str,
        expires_at: datetime.datetime,
        now: datetime.datetime,
    ) -> tuple[PrescriptionAccessGrant, str]:
        prescription = await self._prescriptions.get_by_id(prescription_id)
        if prescription is None or prescription.patient_id != patient_id:
            raise PrescriptionError.for_code("PRESCRIPTION_NOT_FOUND")
        if prescription.clinical_status != "ISSUED":
            raise PrescriptionError.for_code("PRESCRIPTION_STATE_INVALID")
        if expires_at <= now:
            raise PrescriptionError.for_code("PRESCRIPTION_ITEM_INVALID", "Expiry must be in the future.")
        max_expiry = now + datetime.timedelta(hours=self._settings.prescription_access_grant_max_hours)
        if expires_at > max_expiry:
            expires_at = max_expiry

        raw_token = secrets.token_urlsafe(32)
        grant = PrescriptionAccessGrant(
            prescription_id=prescription_id,
            granted_by_user_id=patient_id,
            granted_for_patient_id=prescription.patient_id,
            pharmacy_id=pharmacy_id,
            pharmacy_branch_id=pharmacy_branch_id,
            purpose=purpose,
            scope={},
            access_token_hash=_hash_token(raw_token, self._settings.token_hash_pepper),
            status="ACTIVE",
            valid_from=now,
            expires_at=expires_at,
        )
        await self._grants.add(grant)
        await self._outbox.enqueue(
            PrescriptionEvent.ACCESS_GRANTED,
            {"prescriptionId": str(prescription_id), "grantId": str(grant.id), "pharmacyId": str(pharmacy_id)},
            aggregate_id=prescription_id,
        )
        return grant, raw_token

    async def list_grants(self, prescription_id: uuid.UUID, *, patient_id: uuid.UUID) -> list[PrescriptionAccessGrant]:
        prescription = await self._prescriptions.get_by_id(prescription_id)
        if prescription is None or prescription.patient_id != patient_id:
            raise PrescriptionError.for_code("PRESCRIPTION_NOT_FOUND")
        return await self._grants.list_for_prescription(prescription_id)

    async def revoke_grant(
        self, prescription_id: uuid.UUID, grant_id: uuid.UUID, *, patient_id: uuid.UUID, now: datetime.datetime
    ) -> None:
        prescription = await self._prescriptions.get_by_id(prescription_id)
        if prescription is None or prescription.patient_id != patient_id:
            raise PrescriptionError.for_code("PRESCRIPTION_NOT_FOUND")
        grant = await self._grants.get_by_id_for_update(grant_id)
        if grant is None or grant.prescription_id != prescription_id:
            raise PrescriptionError.for_code("PRESCRIPTION_ACCESS_GRANT_NOT_FOUND")
        if grant.status != "ACTIVE":
            return
        grant.status = "REVOKED"
        grant.revoked_at = now
        grant.revoked_by = patient_id
        grant.revocation_reason = "PATIENT_REVOKED"
        await self._outbox.enqueue(
            PrescriptionEvent.ACCESS_REVOKED,
            {"prescriptionId": str(prescription_id), "grantId": str(grant_id)},
            aggregate_id=prescription_id,
        )
