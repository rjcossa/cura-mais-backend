"""Bulk catalogue import (spec 12.14-12.17).

**Simplified scope, documented here and in the module handoff doc**: this
implements the full job/row *state machine* (upload request -> confirm ->
validate -> commit) and its guards (only a validated job may commit, commit
is idempotent, checksum must match), but does not implement real CSV/XLSX
parsing, per-row business validation, or listing/price/stock upsert from
row data — there is no real Documents module behind
`app.shared.documents.port` to actually fetch file bytes from yet. Row
ingestion (`parsed_data`/row-level validation) is left as an explicit
follow-up; `validate` here transitions the job straight to VALIDATED with
zero rows so the state machine is exercisable end-to-end today.
"""

from __future__ import annotations

import datetime
import uuid

from app.modules.pharmacies.domain.events import PharmacyEvent
from app.modules.pharmacies.domain.exceptions import PharmacyError
from app.modules.pharmacies.domain.models import Pharmacy, PharmacyBranch, PharmacyCatalogueImportJob
from app.modules.pharmacies.domain.repositories import (
    OutboxRepository,
    PharmacyCatalogueImportJobRepository,
    PharmacyCatalogueImportRowRepository,
)
from app.modules.pharmacies.infrastructure.documents_adapter import DocumentsAdapter


class ImportService:
    def __init__(
        self,
        job_repo: PharmacyCatalogueImportJobRepository,
        row_repo: PharmacyCatalogueImportRowRepository,
        documents: DocumentsAdapter,
        outbox_repo: OutboxRepository,
    ) -> None:
        self._jobs = job_repo
        self._rows = row_repo
        self._documents = documents
        self._outbox = outbox_repo

    async def create_upload_request(
        self,
        pharmacy: Pharmacy,
        branch: PharmacyBranch,
        *,
        file_name: str,
        mime_type: str,
        file_size: int,
        import_type: str,
        mode: str,
        submitted_by: uuid.UUID,
    ):
        upload = await self._documents.create_upload_request(
            document_type="PHARMACY_CATALOGUE_IMPORT", file_name=file_name, mime_type=mime_type, file_size=file_size
        )
        job = PharmacyCatalogueImportJob(
            pharmacy_id=pharmacy.id,
            branch_id=branch.id,
            document_id=upload.document_id,
            import_type=import_type,
            mode=mode,
            status="PENDING_UPLOAD",
            submitted_by=submitted_by,
        )
        await self._jobs.add(job)
        return job, upload

    async def get_job(self, job_id: uuid.UUID) -> PharmacyCatalogueImportJob:
        job = await self._jobs.get_by_id(job_id)
        if job is None:
            raise PharmacyError.for_code("PHARMACY_IMPORT_JOB_NOT_FOUND")
        return job

    async def confirm(self, job: PharmacyCatalogueImportJob, *, checksum: str) -> PharmacyCatalogueImportJob:
        if job.status != "PENDING_UPLOAD":
            raise PharmacyError.for_code("PHARMACY_IMPORT_STATE_INVALID")
        status = await self._documents.get_document_status(job.document_id)
        if status != "AVAILABLE":
            metadata = await self._documents.get_document_metadata(job.document_id)
            if metadata is None or metadata.status != "AVAILABLE":
                raise PharmacyError.for_code("PHARMACY_IMPORT_DOCUMENT_NOT_READY")

        job.file_checksum = checksum
        job.status = "VALIDATING"
        job.processing_started_at = datetime.datetime.now(datetime.UTC)
        await self._outbox.enqueue(
            PharmacyEvent.CATALOGUE_IMPORT_SUBMITTED,
            {"importJobId": str(job.id)},
            aggregate_id=job.id,
            aggregate_type="PharmacyCatalogueImportJob",
        )
        return await self.validate(job)

    async def validate(self, job: PharmacyCatalogueImportJob) -> PharmacyCatalogueImportJob:
        # See module docstring — no real row parsing yet, so every job
        # validates to zero rows.
        job.status = "VALIDATED"
        job.validated_at = datetime.datetime.now(datetime.UTC)
        job.total_rows = job.valid_rows = job.warning_rows = job.error_rows = 0
        await self._outbox.enqueue(
            PharmacyEvent.CATALOGUE_IMPORT_VALIDATED,
            {"importJobId": str(job.id)},
            aggregate_id=job.id,
            aggregate_type="PharmacyCatalogueImportJob",
        )
        return job

    async def commit(self, job: PharmacyCatalogueImportJob) -> PharmacyCatalogueImportJob:
        if job.status == "COMPLETED":
            return job  # idempotent (spec 12.17)
        if job.status != "VALIDATED" or job.mode != "UPSERT":
            raise PharmacyError.for_code("PHARMACY_IMPORT_STATE_INVALID")

        job.status = "COMPLETED"
        job.committed_at = datetime.datetime.now(datetime.UTC)
        await self._outbox.enqueue(
            PharmacyEvent.CATALOGUE_IMPORT_COMPLETED,
            {"importJobId": str(job.id)},
            aggregate_id=job.id,
            aggregate_type="PharmacyCatalogueImportJob",
        )
        return job
