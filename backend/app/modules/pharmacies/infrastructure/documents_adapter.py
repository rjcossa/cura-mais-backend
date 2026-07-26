"""Documents module integration (spec section 25.13, used by bulk
catalogue import — section 12.14-12.17). The real Documents module doesn't
exist yet — this wraps the existing `app.shared.documents.port` mock, the
same one Onboarding already builds against.
"""

from __future__ import annotations

import uuid

from app.shared.documents.port import DocumentMetadata, DocumentPort, UploadRequestResult


class DocumentsAdapter:
    def __init__(self, port: DocumentPort) -> None:
        self._port = port

    async def create_upload_request(
        self, *, document_type: str, file_name: str, mime_type: str, file_size: int
    ) -> UploadRequestResult:
        return await self._port.create_upload_request(
            document_type=document_type, file_name=file_name, mime_type=mime_type, file_size=file_size
        )

    async def get_document_metadata(self, document_id: uuid.UUID) -> DocumentMetadata | None:
        return await self._port.get_document_metadata(document_id)

    async def get_document_status(self, document_id: uuid.UUID) -> str:
        return await self._port.get_document_status(document_id)
