"""Clinical-note drafting, signing, and amendment (spec section 16).

Signing produces `signature_value_hash`, an HMAC-SHA256 tamper-evident
attestation over the version's content hash, signer, version, and
timestamp — not a real PKI/non-repudiation digital signature (documented
MVP simplification, same posture as `infrastructure/crypto.py`'s content
encryption). `recentAuthenticationReference` is validated only for
presence, not verified against Identity — Identity doesn't expose a
step-up/recent-authentication query yet (same category of gap as
`infrastructure/identity_adapter.py`'s guardian-authority stand-in).

A signed version is immutable: `sign`/`amend` never mutate an existing
`consultation_note_versions` row, only ever insert a new one.
"""

from __future__ import annotations

import datetime
import hashlib
import hmac
import uuid

from app.core.config import Settings
from app.modules.consultations.domain.enums import DocumentationStatus
from app.modules.consultations.domain.events import ConsultationEvent
from app.modules.consultations.domain.exceptions import ConsultationError
from app.modules.consultations.domain.models import (
    ConsultationNote,
    ConsultationNoteSignature,
    ConsultationNoteVersion,
)
from app.modules.consultations.domain.repositories import (
    ConsultationRepository,
    NoteRepository,
    NoteSignatureRepository,
    NoteVersionRepository,
    OutboxRepository,
)
from app.modules.consultations.infrastructure.crypto import (
    CONTENT_KEY_REFERENCE,
    ContentCipher,
    canonicalize_json,
    content_hash,
)
from app.modules.consultations.infrastructure.providers_adapter import ProvidersAdapter

_REQUIRED_FIELDS = ("chiefComplaint", "assessment", "plan")
_SCHEMA_VERSION = "1.0"


def _sign_value(
    content_hash_value: str,
    signer_user_id: uuid.UUID,
    note_version_id: uuid.UUID,
    signed_at: datetime.datetime,
    pepper: str,
) -> str:
    payload = f"{content_hash_value}:{signer_user_id}:{note_version_id}:{signed_at.isoformat()}"
    return hmac.new(pepper.encode(), payload.encode(), hashlib.sha256).hexdigest()


class NoteService:
    def __init__(
        self,
        consultation_repo: ConsultationRepository,
        note_repo: NoteRepository,
        note_version_repo: NoteVersionRepository,
        note_signature_repo: NoteSignatureRepository,
        outbox_repo: OutboxRepository,
        providers: ProvidersAdapter,
        cipher: ContentCipher,
        settings: Settings,
    ) -> None:
        self._consultations = consultation_repo
        self._notes = note_repo
        self._versions = note_version_repo
        self._signatures = note_signature_repo
        self._outbox = outbox_repo
        self._providers = providers
        self._cipher = cipher
        self._settings = settings

    def decrypt_version_content(self, version: ConsultationNoteVersion) -> dict:
        import json

        return json.loads(self._cipher.decrypt(version.content_ciphertext))

    async def get_or_none(self, consultation_id: uuid.UUID, provider_id: uuid.UUID) -> ConsultationNote | None:
        return await self._notes.get_for_author(consultation_id, provider_id)

    async def require_for_author(self, consultation_id: uuid.UUID, provider_id: uuid.UUID) -> ConsultationNote:
        note = await self._notes.get_for_author(consultation_id, provider_id)
        if note is None:
            raise ConsultationError.for_code("CONSULTATION_NOTE_NOT_FOUND")
        return note

    async def save_draft(
        self,
        consultation_id: uuid.UUID,
        *,
        provider_id: uuid.UUID,
        actor_user_id: uuid.UUID,
        expected_note_version: int,
        schema_version: str,
        content: dict,
        now: datetime.datetime,
    ) -> ConsultationNoteVersion:
        consultation = await self._consultations.get_by_id_for_update(consultation_id)
        if consultation is None:
            raise ConsultationError.for_code("CONSULTATION_NOT_FOUND")
        if consultation.provider_id != provider_id:
            raise ConsultationError.for_code("CONSULTATION_PROVIDER_NOT_AUTHORISED")
        if schema_version != _SCHEMA_VERSION:
            raise ConsultationError.for_code("VALIDATION_ERROR", f"Unsupported note schema version '{schema_version}'.")

        note = await self._notes.get_for_author(consultation_id, provider_id)
        if note is None:
            note = ConsultationNote(
                consultation_id=consultation_id, author_provider_id=provider_id, note_type="ENCOUNTER_NOTE"
            )
            await self._notes.add(note)
        else:
            note = await self._notes.get_by_id_for_update(note.id)
            if note.status != "DRAFT":
                raise ConsultationError.for_code("CONSULTATION_NOTE_NOT_EDITABLE")
            if note.current_version_number != expected_note_version:
                raise ConsultationError.for_code("CONSULTATION_NOTE_VERSION_CONFLICT")

        canonical = canonicalize_json(content)
        version = ConsultationNoteVersion(
            note_id=note.id,
            version_number=note.current_version_number + 1,
            change_type="DRAFT_SAVE",
            schema_version=schema_version,
            content_ciphertext=self._cipher.encrypt(canonical),
            content_key_reference=CONTENT_KEY_REFERENCE,
            content_hash=content_hash(canonical),
            previous_version_id=note.current_version_id,
            created_by_user_id=actor_user_id,
        )
        await self._versions.add(version)

        note.current_version_number = version.version_number
        note.current_version_id = version.id

        if consultation.documentation_status == DocumentationStatus.NOT_STARTED.value:
            consultation.documentation_status = DocumentationStatus.DRAFT.value

        await self._outbox.enqueue(
            ConsultationEvent.CLINICAL_NOTE_DRAFTED,
            {"consultationId": str(consultation_id), "noteId": str(note.id), "versionNumber": version.version_number},
            aggregate_id=consultation_id,
            aggregate_version=consultation.version,
        )
        return version

    async def sign(
        self,
        consultation_id: uuid.UUID,
        *,
        provider_id: uuid.UUID,
        actor_user_id: uuid.UUID,
        note_version_number: int,
        signature_method: str,
        attestation: str,
        recent_authentication_reference: str | None,
        expected_consultation_version: int,
        now: datetime.datetime,
    ) -> ConsultationNoteSignature:
        consultation = await self._consultations.get_by_id_for_update(consultation_id)
        if consultation is None:
            raise ConsultationError.for_code("CONSULTATION_NOT_FOUND")
        if consultation.provider_id != provider_id:
            raise ConsultationError.for_code("CONSULTATION_PROVIDER_NOT_AUTHORISED")
        if consultation.version != expected_consultation_version:
            raise ConsultationError.for_code("CONSULTATION_VERSION_CONFLICT")
        if not await self._providers.is_provider_authorised_for_consultation(provider_id):
            raise ConsultationError.for_code("CONSULTATION_PROVIDER_NOT_AUTHORISED")
        if not recent_authentication_reference:
            raise ConsultationError.for_code("RECENT_AUTHENTICATION_REQUIRED")

        note = await self._notes.get_for_author(consultation_id, provider_id)
        if note is None:
            raise ConsultationError.for_code("CONSULTATION_NOTE_NOT_FOUND")
        note = await self._notes.get_by_id_for_update(note.id)
        if note.status == "SIGNED" or note.status == "AMENDED":
            raise ConsultationError.for_code("CONSULTATION_NOTE_ALREADY_SIGNED")
        if note.current_version_number != note_version_number:
            raise ConsultationError.for_code("CONSULTATION_NOTE_VERSION_CONFLICT")

        current_version = await self._versions.get_by_id(note.current_version_id)
        if current_version is None:
            raise ConsultationError.for_code("CONSULTATION_NOTE_NOT_FOUND")

        content = self.decrypt_version_content(current_version)
        missing = [f for f in _REQUIRED_FIELDS if not content.get(f)]
        if missing:
            raise ConsultationError.for_code("CONSULTATION_NOTE_INCOMPLETE", details={"missingFields": missing})

        signature = ConsultationNoteSignature(
            note_id=note.id,
            note_version_id=current_version.id,
            signer_user_id=actor_user_id,
            signer_provider_id=provider_id,
            signature_method=signature_method,
            signature_meaning=attestation,
            content_hash=current_version.content_hash,
            signature_value_hash=_sign_value(
                current_version.content_hash, actor_user_id, current_version.id, now, self._settings.token_hash_pepper
            ),
            identity_assurance_level="AAL2",
            signed_at=now,
        )
        await self._signatures.add(signature)

        note.status = "SIGNED"
        note.latest_signed_version_id = current_version.id
        note.signed_at = now

        if note.note_type == "ENCOUNTER_NOTE":
            consultation.documentation_status = DocumentationStatus.SIGNED.value

        await self._outbox.enqueue(
            ConsultationEvent.CLINICAL_NOTE_SIGNED,
            {"consultationId": str(consultation_id), "noteId": str(note.id), "noteVersionId": str(current_version.id)},
            aggregate_id=consultation_id,
            aggregate_version=consultation.version,
        )
        await self._outbox.enqueue(
            ConsultationEvent.MEDICAL_RECORD_ARTIFACT_REQUESTED,
            {
                "consultationId": str(consultation_id),
                "signedNoteVersionId": str(current_version.id),
                "contentHash": current_version.content_hash,
                "kind": "SIGNED",
            },
            aggregate_id=consultation_id,
            aggregate_version=consultation.version,
        )
        return signature

    async def amend(
        self,
        consultation_id: uuid.UUID,
        *,
        provider_id: uuid.UUID,
        actor_user_id: uuid.UUID,
        base_signed_version: int,
        amendment_reason_code: str,
        amendment_reason: str,
        content: dict,
        signature_method: str,
        recent_authentication_reference: str | None,
        now: datetime.datetime,
    ) -> ConsultationNoteSignature:
        consultation = await self._consultations.get_by_id_for_update(consultation_id)
        if consultation is None:
            raise ConsultationError.for_code("CONSULTATION_NOT_FOUND")
        if consultation.provider_id != provider_id:
            raise ConsultationError.for_code("CONSULTATION_PROVIDER_NOT_AUTHORISED")
        if not recent_authentication_reference:
            raise ConsultationError.for_code("RECENT_AUTHENTICATION_REQUIRED")
        if not amendment_reason_code or not amendment_reason:
            raise ConsultationError.for_code("CONSULTATION_NOTE_AMENDMENT_REASON_REQUIRED")

        note = await self._notes.get_for_author(consultation_id, provider_id)
        if note is None:
            raise ConsultationError.for_code("CONSULTATION_NOTE_NOT_FOUND")
        note = await self._notes.get_by_id_for_update(note.id)
        if note.status not in {"SIGNED", "AMENDED"}:
            raise ConsultationError.for_code("CONSULTATION_NOTE_SIGNATURE_REQUIRED")

        base_version = await self._versions.get_by_id(note.latest_signed_version_id)
        if base_version is None or base_version.version_number != base_signed_version:
            raise ConsultationError.for_code("CONSULTATION_NOTE_VERSION_CONFLICT")

        canonical = canonicalize_json(content)
        new_version = ConsultationNoteVersion(
            note_id=note.id,
            version_number=note.current_version_number + 1,
            change_type="AMENDMENT",
            schema_version=_SCHEMA_VERSION,
            content_ciphertext=self._cipher.encrypt(canonical),
            content_key_reference=CONTENT_KEY_REFERENCE,
            content_hash=content_hash(canonical),
            previous_version_id=base_version.id,
            amendment_reason_code=amendment_reason_code,
            amendment_reason=amendment_reason,
            created_by_user_id=actor_user_id,
        )
        await self._versions.add(new_version)

        signature = ConsultationNoteSignature(
            note_id=note.id,
            note_version_id=new_version.id,
            signer_user_id=actor_user_id,
            signer_provider_id=provider_id,
            signature_method=signature_method,
            signature_meaning=f"Amendment: {amendment_reason_code}",
            content_hash=new_version.content_hash,
            signature_value_hash=_sign_value(
                new_version.content_hash, actor_user_id, new_version.id, now, self._settings.token_hash_pepper
            ),
            identity_assurance_level="AAL2",
            signed_at=now,
        )
        await self._signatures.add(signature)

        note.current_version_number = new_version.version_number
        note.current_version_id = new_version.id
        note.latest_signed_version_id = new_version.id
        note.status = "AMENDED"

        if note.note_type == "ENCOUNTER_NOTE":
            consultation.documentation_status = DocumentationStatus.AMENDED.value

        await self._outbox.enqueue(
            ConsultationEvent.CLINICAL_NOTE_AMENDED,
            {"consultationId": str(consultation_id), "noteId": str(note.id), "noteVersionId": str(new_version.id)},
            aggregate_id=consultation_id,
            aggregate_version=consultation.version,
        )
        await self._outbox.enqueue(
            ConsultationEvent.MEDICAL_RECORD_ARTIFACT_REQUESTED,
            {
                "consultationId": str(consultation_id),
                "signedNoteVersionId": str(new_version.id),
                "baseSignedVersionId": str(base_version.id),
                "contentHash": new_version.content_hash,
                "kind": "AMENDMENT",
            },
            aggregate_id=consultation_id,
            aggregate_version=consultation.version,
        )
        return signature

    async def list_versions(self, note_id: uuid.UUID) -> list[ConsultationNoteVersion]:
        return await self._versions.list_for_note(note_id)

    async def get_version(self, note_id: uuid.UUID, version_number: int) -> ConsultationNoteVersion:
        version = await self._versions.get_by_number(note_id, version_number)
        if version is None:
            raise ConsultationError.for_code("CONSULTATION_NOTE_NOT_FOUND")
        return version
