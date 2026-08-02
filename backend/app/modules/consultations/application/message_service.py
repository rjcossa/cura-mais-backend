"""Secure consultation messaging (spec section 15).

Sequence numbers are allocated by locking the parent `consultations` row
first (`ConsultationRepository.get_by_id_for_update`), then reading
`MAX(sequence_number) + 1` — the lock is what makes this atomic under
concurrent senders (spec 26.8/28.6 explicitly prohibits an unlocked
`MAX + 1`), not the query alone. See
`infrastructure/repositories.py::SqlAlchemyMessageRepository
.next_sequence_number`'s own docstring.
"""

from __future__ import annotations

import datetime
import uuid

from app.core.config import Settings
from app.modules.consultations.domain.enums import PARTICIPANT_SUBMITTABLE_MESSAGE_TYPES
from app.modules.consultations.domain.events import ConsultationEvent
from app.modules.consultations.domain.exceptions import ConsultationError
from app.modules.consultations.domain.models import ConsultationMessage
from app.modules.consultations.domain.repositories import (
    AttachmentRepository,
    ConsultationRepository,
    MessageRepository,
    OutboxRepository,
    ParticipantRepository,
)
from app.modules.consultations.infrastructure.crypto import CONTENT_KEY_REFERENCE, ContentCipher, content_hash

_CLOSED_STATUSES = frozenset({"CANCELLED", "FAILED"})


class MessageService:
    def __init__(
        self,
        consultation_repo: ConsultationRepository,
        participant_repo: ParticipantRepository,
        message_repo: MessageRepository,
        attachment_repo: AttachmentRepository,
        outbox_repo: OutboxRepository,
        cipher: ContentCipher,
        settings: Settings,
    ) -> None:
        self._consultations = consultation_repo
        self._participants = participant_repo
        self._messages = message_repo
        self._attachments = attachment_repo
        self._outbox = outbox_repo
        self._cipher = cipher
        self._settings = settings

    async def send(
        self,
        consultation_id: uuid.UUID,
        *,
        sender_user_id: uuid.UUID,
        client_message_id: uuid.UUID,
        message_type: str,
        text: str | None,
        attachment_id: uuid.UUID | None,
        reply_to_message_id: uuid.UUID | None,
        now: datetime.datetime,
    ) -> ConsultationMessage:
        existing = await self._messages.get_by_client_message_id(consultation_id, client_message_id)
        if existing is not None:
            return existing

        consultation = await self._consultations.get_by_id_for_update(consultation_id)
        if consultation is None:
            raise ConsultationError.for_code("CONSULTATION_NOT_FOUND")
        if consultation.status in _CLOSED_STATUSES:
            raise ConsultationError.for_code("CONSULTATION_MESSAGE_WINDOW_CLOSED")

        if message_type not in PARTICIPANT_SUBMITTABLE_MESSAGE_TYPES:
            raise ConsultationError.for_code("CONSULTATION_MESSAGE_TYPE_NOT_ALLOWED")

        participant = await self._participants.get_for_user(consultation_id, sender_user_id)
        if participant is None or participant.revoked_at is not None:
            raise ConsultationError.for_code("CONSULTATION_PARTICIPANT_NOT_AUTHORISED")
        if "CHAT" not in (participant.allowed_capabilities or []):
            raise ConsultationError.for_code("CONSULTATION_CAPABILITY_NOT_ALLOWED")

        ciphertext = None
        key_reference = None
        hash_value = None

        if message_type == "ATTACHMENT_REFERENCE":
            if attachment_id is None:
                raise ConsultationError.for_code("CONSULTATION_MESSAGE_ATTACHMENT_INVALID")
            attachment = await self._attachments.get_by_id(attachment_id)
            if attachment is None or attachment.consultation_id != consultation_id:
                raise ConsultationError.for_code("CONSULTATION_MESSAGE_ATTACHMENT_INVALID")
        else:
            if not text:
                raise ConsultationError.for_code("CONSULTATION_MESSAGE_ATTACHMENT_INVALID", "Message text is required.")
            if len(text) > self._settings.consultation_message_max_length:
                raise ConsultationError.for_code("CONSULTATION_MESSAGE_TOO_LARGE")
            ciphertext = self._cipher.encrypt(text)
            key_reference = CONTENT_KEY_REFERENCE
            hash_value = content_hash(text)

        sequence_number = await self._messages.next_sequence_number(consultation_id)

        message = ConsultationMessage(
            consultation_id=consultation_id,
            sender_participant_id=participant.id,
            client_message_id=client_message_id,
            sequence_number=sequence_number,
            message_type=message_type,
            content_ciphertext=ciphertext,
            content_key_reference=key_reference,
            content_hash=hash_value,
            attachment_id=attachment_id,
            reply_to_message_id=reply_to_message_id,
            sent_at=now,
        )
        await self._messages.add(message)

        await self._outbox.enqueue(
            ConsultationEvent.MESSAGE_SENT,
            {"consultationId": str(consultation_id), "messageId": str(message.id), "sequenceNumber": sequence_number},
            aggregate_id=consultation_id,
            aggregate_version=consultation.version,
        )
        return message

    async def list_for_consultation(
        self, consultation_id: uuid.UUID, *, actor_user_id: uuid.UUID, after_sequence: int, size: int
    ) -> list[ConsultationMessage]:
        participant = await self._participants.get_for_user(consultation_id, actor_user_id)
        if participant is None or participant.revoked_at is not None:
            raise ConsultationError.for_code("CONSULTATION_PARTICIPANT_NOT_AUTHORISED")
        return await self._messages.list_for_consultation(consultation_id, after_sequence=after_sequence, size=size)

    def decrypt_text(self, message: ConsultationMessage) -> str | None:
        if message.tombstoned_at is not None or message.content_ciphertext is None:
            return None
        return self._cipher.decrypt(message.content_ciphertext)

    async def tombstone(
        self,
        consultation_id: uuid.UUID,
        message_id: uuid.UUID,
        *,
        actor_user_id: uuid.UUID,
        reason: str,
        now: datetime.datetime,
    ) -> ConsultationMessage:
        message = await self._messages.get_by_id(message_id)
        if message is None or message.consultation_id != consultation_id:
            raise ConsultationError.for_code("CONSULTATION_MESSAGE_NOT_FOUND")
        participant = await self._participants.get_for_user(consultation_id, actor_user_id)
        if participant is None or message.sender_participant_id != participant.id:
            raise ConsultationError.for_code("CONSULTATION_PARTICIPANT_NOT_AUTHORISED")

        message.tombstoned_at = now
        message.tombstone_reason = reason
        return message
