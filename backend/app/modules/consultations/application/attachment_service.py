"""Consultation attachments (spec section 18). File storage, presigned
upload URLs, and malware scanning are delegated to the Documents module
port (`app.shared.documents.port`) — see that module's docstring for what's
mocked. `SCREENSHOT` is rejected outright per spec 18.3 ("SHOULD be
disabled by default and subject to additional privacy controls") — no
approved-workflow flag exists yet to lift that, same posture as
`domain.enums.INVITABLE_PARTICIPANT_TYPES` excluding OBSERVER for the same
"no approved workflow yet" reason.

Download access (spec 23.6's `createDownloadGrant`) is not surfaced here —
`app.shared.documents.port.DocumentPort` has no such method yet, so
`AttachmentOut` exposes metadata only, never a download URL. Building a
fabricated one would be inventing a capability the port doesn't actually
have.

`decision_locked` (spec 18.5's "not part of a signed clinical record") is
checked on removal but nothing in this module sets it yet — clinical notes
store free-form content, not a structured link to specific attachment IDs,
so there's no automatic trigger for it today. Documented gap, same
category as `consultation_attachments.decision_locked`'s sibling
`Consultation.recording_permitted` always being `False`.
"""

from __future__ import annotations

import datetime
import uuid

from app.core.config import Settings
from app.modules.consultations.domain.enums import (
    ALLOWED_ATTACHMENT_MIME_TYPES,
    DEFAULT_DISABLED_ATTACHMENT_TYPES,
    PROVIDER_PARTICIPANT_TYPES,
)
from app.modules.consultations.domain.events import ConsultationEvent
from app.modules.consultations.domain.exceptions import ConsultationError
from app.modules.consultations.domain.models import (
    Consultation,
    ConsultationAttachment,
    ConsultationParticipant,
)
from app.modules.consultations.domain.repositories import (
    AttachmentRepository,
    ConsultationRepository,
    OutboxRepository,
    ParticipantRepository,
)
from app.shared.documents.port import DocumentPort, UploadRequestResult

_CLOSED_STATUSES = frozenset({"CANCELLED", "FAILED"})

_VISIBILITY_ALLOWED_PARTICIPANT_TYPES: dict[str, frozenset[str] | None] = {
    "ALL_PARTICIPANTS": None,
    "CLINICAL_TEAM": frozenset({"PRIMARY_PROVIDER", "ADDITIONAL_PROVIDER"}),
    "PATIENT_AND_PROVIDER": frozenset({"PATIENT", "DEPENDANT", "PRIMARY_PROVIDER", "ADDITIONAL_PROVIDER"}),
    "PROVIDER_ONLY": frozenset({"PRIMARY_PROVIDER", "ADDITIONAL_PROVIDER"}),
}


class AttachmentService:
    def __init__(
        self,
        consultation_repo: ConsultationRepository,
        participant_repo: ParticipantRepository,
        attachment_repo: AttachmentRepository,
        outbox_repo: OutboxRepository,
        document_port: DocumentPort,
        settings: Settings,
    ) -> None:
        self._consultations = consultation_repo
        self._participants = participant_repo
        self._attachments = attachment_repo
        self._outbox = outbox_repo
        self._documents = document_port
        self._settings = settings

    async def _authorised_participant(
        self, consultation_id: uuid.UUID, actor_user_id: uuid.UUID
    ) -> tuple[Consultation, ConsultationParticipant]:
        consultation = await self._consultations.get_by_id(consultation_id)
        if consultation is None:
            raise ConsultationError.for_code("CONSULTATION_NOT_FOUND")
        participant = await self._participants.get_for_user(consultation_id, actor_user_id)
        if participant is None:
            raise ConsultationError.for_code("CONSULTATION_PARTICIPANT_NOT_AUTHORISED")
        return consultation, participant

    async def create_upload_request(
        self,
        consultation_id: uuid.UUID,
        *,
        actor_user_id: uuid.UUID,
        attachment_type: str,
        visibility: str,
        file_name: str,
        mime_type: str,
        file_size: int,
    ) -> tuple[ConsultationAttachment, UploadRequestResult]:
        consultation, participant = await self._authorised_participant(consultation_id, actor_user_id)
        if consultation.status in _CLOSED_STATUSES:
            raise ConsultationError.for_code("CONSULTATION_STATE_INVALID")
        if attachment_type in DEFAULT_DISABLED_ATTACHMENT_TYPES:
            raise ConsultationError.for_code("CONSULTATION_ATTACHMENT_TYPE_NOT_ALLOWED")
        if file_size > self._settings.consultation_attachment_max_file_size_bytes:
            raise ConsultationError.for_code("CONSULTATION_ATTACHMENT_FILE_TOO_LARGE")
        if mime_type not in ALLOWED_ATTACHMENT_MIME_TYPES:
            raise ConsultationError.for_code("CONSULTATION_ATTACHMENT_MIME_TYPE_NOT_ALLOWED")

        upload = await self._documents.create_upload_request(
            document_type=attachment_type, file_name=file_name, mime_type=mime_type, file_size=file_size
        )
        attachment = ConsultationAttachment(
            consultation_id=consultation_id,
            document_id=upload.document_id,
            uploaded_by_participant_id=participant.id,
            attachment_type=attachment_type,
            visibility=visibility,
        )
        await self._attachments.add(attachment)
        return attachment, upload

    async def confirm_upload(
        self,
        consultation_id: uuid.UUID,
        attachment_id: uuid.UUID,
        *,
        actor_user_id: uuid.UUID,
        checksum: str,
        caption: str | None,
        include_in_medical_record: bool,
    ) -> ConsultationAttachment:
        consultation, participant = await self._authorised_participant(consultation_id, actor_user_id)
        attachment = await self._attachments.get_by_id_for_update(attachment_id)
        if attachment is None or attachment.consultation_id != consultation_id:
            raise ConsultationError.for_code("CONSULTATION_ATTACHMENT_NOT_FOUND")
        if attachment.uploaded_by_participant_id != participant.id:
            raise ConsultationError.for_code("CONSULTATION_PARTICIPANT_NOT_AUTHORISED")

        status = await self._documents.confirm_upload(attachment.document_id, checksum=checksum)
        attachment.processing_status = status
        attachment.caption = caption
        attachment.include_in_medical_record = include_in_medical_record

        if status == "AVAILABLE":
            await self._outbox.enqueue(
                ConsultationEvent.ATTACHMENT_AVAILABLE,
                {"consultationId": str(consultation_id), "attachmentId": str(attachment.id)},
                aggregate_id=consultation_id,
                aggregate_version=consultation.version,
            )
        return attachment

    async def list_for_consultation(
        self, consultation_id: uuid.UUID, *, actor_user_id: uuid.UUID
    ) -> list[ConsultationAttachment]:
        _, participant = await self._authorised_participant(consultation_id, actor_user_id)
        attachments = await self._attachments.list_for_consultation(consultation_id)
        return [a for a in attachments if self._visible_to(a, participant)]

    @staticmethod
    def _visible_to(attachment: ConsultationAttachment, participant: ConsultationParticipant) -> bool:
        allowed = _VISIBILITY_ALLOWED_PARTICIPANT_TYPES.get(attachment.visibility)
        return allowed is None or participant.participant_type in allowed

    async def remove(
        self,
        consultation_id: uuid.UUID,
        attachment_id: uuid.UUID,
        *,
        actor_user_id: uuid.UUID,
        reason: str,
        now: datetime.datetime,
    ) -> ConsultationAttachment:
        _, participant = await self._authorised_participant(consultation_id, actor_user_id)
        attachment = await self._attachments.get_by_id_for_update(attachment_id)
        if attachment is None or attachment.consultation_id != consultation_id:
            raise ConsultationError.for_code("CONSULTATION_ATTACHMENT_NOT_FOUND")
        is_uploader = attachment.uploaded_by_participant_id == participant.id
        is_care_team = participant.participant_type in PROVIDER_PARTICIPANT_TYPES
        if not is_uploader and not is_care_team:
            raise ConsultationError.for_code("CONSULTATION_PARTICIPANT_NOT_AUTHORISED")
        if attachment.decision_locked:
            raise ConsultationError.for_code("CONSULTATION_ATTACHMENT_LOCKED")
        if attachment.removed_at is not None:
            return attachment

        await self._documents.request_document_deletion(attachment.document_id)
        attachment.processing_status = "REMOVED"
        attachment.removed_at = now
        attachment.removal_reason = reason
        return attachment
