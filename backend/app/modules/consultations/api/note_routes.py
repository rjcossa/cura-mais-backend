"""Clinical-note endpoints (spec section 16)."""

from __future__ import annotations

import datetime
import uuid

from fastapi import APIRouter, Depends

from app.core.envelope import success
from app.core.exceptions import PermissionDeniedError
from app.modules.consultations.api.deps import (
    CurrentAuth,
    CurrentProviderId,
    MfaVerifiedAuth,
    get_note_service,
)
from app.modules.consultations.application.note_service import NoteService
from app.modules.consultations.application.schemas import (
    AmendNoteRequest,
    NoteOut,
    NoteSignatureOut,
    NoteVersionSummaryOut,
    SaveNoteRequest,
    SignNoteRequest,
)
from app.modules.consultations.domain.exceptions import ConsultationError

router = APIRouter(prefix="/provider/consultations", tags=["Consultations"])


@router.get("/{consultation_id}/note", summary="Read provider note aggregate")
async def get_note(
    consultation_id: uuid.UUID,
    provider_id: CurrentProviderId,
    auth: CurrentAuth,
    service: NoteService = Depends(get_note_service),
):
    if "CONSULTATION_NOTE_READ_ASSIGNED" not in auth.claims.permissions:
        raise PermissionDeniedError()
    note = await service.get_or_none(consultation_id, provider_id)
    if note is None:
        raise ConsultationError.for_code("CONSULTATION_NOTE_NOT_FOUND")
    content = None
    if note.current_version_id is not None:
        version = await service.get_version(note.id, note.current_version_number)
        content = service.decrypt_version_content(version)
    out = NoteOut(
        id=note.id,
        note_type=note.note_type,
        status=note.status,
        current_version_number=note.current_version_number,
        signed_at=note.signed_at,
        content=content,
    )
    return success(out.model_dump(by_alias=True, mode="json"))


@router.put("/{consultation_id}/note", summary="Save a note version")
async def save_note(
    consultation_id: uuid.UUID,
    body: SaveNoteRequest,
    provider_id: CurrentProviderId,
    auth: CurrentAuth,
    service: NoteService = Depends(get_note_service),
):
    if "CONSULTATION_NOTE_WRITE_ASSIGNED" not in auth.claims.permissions:
        raise PermissionDeniedError()
    version = await service.save_draft(
        consultation_id,
        provider_id=provider_id,
        actor_user_id=auth.user.id,
        expected_note_version=body.expected_note_version,
        schema_version=body.schema_version,
        content=body.content,
        now=datetime.datetime.now(datetime.UTC),
    )
    note = await service.get_or_none(consultation_id, provider_id)
    out = NoteOut(
        id=note.id,
        note_type=note.note_type,
        status=note.status,
        current_version_number=version.version_number,
        signed_at=note.signed_at,
        content=body.content,
    )
    return success(out.model_dump(by_alias=True, mode="json"))


@router.get("/{consultation_id}/note/versions", summary="List authorised note-version metadata")
async def list_note_versions(
    consultation_id: uuid.UUID,
    provider_id: CurrentProviderId,
    auth: CurrentAuth,
    service: NoteService = Depends(get_note_service),
):
    if "CONSULTATION_NOTE_READ_ASSIGNED" not in auth.claims.permissions:
        raise PermissionDeniedError()
    note = await service.get_or_none(consultation_id, provider_id)
    if note is None:
        raise ConsultationError.for_code("CONSULTATION_NOTE_NOT_FOUND")
    versions = await service.list_versions(note.id)
    out = [
        NoteVersionSummaryOut(
            version_number=v.version_number,
            change_type=v.change_type,
            author_user_id=v.created_by_user_id,
            content_hash=v.content_hash,
            signed=v.id == note.latest_signed_version_id,
            amendment_reason_code=v.amendment_reason_code,
            created_at=v.created_at,
        ).model_dump(by_alias=True, mode="json")
        for v in versions
    ]
    return success(out)


@router.get("/{consultation_id}/note/versions/{version_number}", summary="Read one authorised note version")
async def get_note_version(
    consultation_id: uuid.UUID,
    version_number: int,
    provider_id: CurrentProviderId,
    auth: CurrentAuth,
    service: NoteService = Depends(get_note_service),
):
    if "CONSULTATION_NOTE_READ_ASSIGNED" not in auth.claims.permissions:
        raise PermissionDeniedError()
    note = await service.get_or_none(consultation_id, provider_id)
    if note is None:
        raise ConsultationError.for_code("CONSULTATION_NOTE_NOT_FOUND")
    version = await service.get_version(note.id, version_number)
    content = service.decrypt_version_content(version)
    return success({"versionNumber": version.version_number, "content": content, "contentHash": version.content_hash})


@router.post("/{consultation_id}/note/sign", summary="Sign current note version")
async def sign_note(
    consultation_id: uuid.UUID,
    body: SignNoteRequest,
    provider_id: CurrentProviderId,
    auth: MfaVerifiedAuth,
    service: NoteService = Depends(get_note_service),
):
    if "CONSULTATION_NOTE_SIGN_ASSIGNED" not in auth.claims.permissions:
        raise PermissionDeniedError()
    signature = await service.sign(
        consultation_id,
        provider_id=provider_id,
        actor_user_id=auth.user.id,
        note_version_number=body.note_version,
        signature_method=body.signature_method,
        attestation=body.attestation,
        recent_authentication_reference=body.recent_authentication_reference,
        expected_consultation_version=body.expected_consultation_version,
        now=datetime.datetime.now(datetime.UTC),
    )
    out = NoteSignatureOut(
        id=signature.id,
        note_id=signature.note_id,
        note_version_id=signature.note_version_id,
        signer_user_id=signature.signer_user_id,
        signature_method=signature.signature_method,
        content_hash=signature.content_hash,
        signed_at=signature.signed_at,
    )
    return success(out.model_dump(by_alias=True, mode="json"))


@router.post("/{consultation_id}/note/amendments", summary="Append and sign an amendment")
async def amend_note(
    consultation_id: uuid.UUID,
    body: AmendNoteRequest,
    provider_id: CurrentProviderId,
    auth: MfaVerifiedAuth,
    service: NoteService = Depends(get_note_service),
):
    if "CONSULTATION_NOTE_SIGN_ASSIGNED" not in auth.claims.permissions:
        raise PermissionDeniedError()
    signature = await service.amend(
        consultation_id,
        provider_id=provider_id,
        actor_user_id=auth.user.id,
        base_signed_version=body.base_signed_version,
        amendment_reason_code=body.amendment_reason_code,
        amendment_reason=body.amendment_reason,
        content=body.content,
        signature_method=body.signature_method,
        recent_authentication_reference=body.recent_authentication_reference,
        now=datetime.datetime.now(datetime.UTC),
    )
    out = NoteSignatureOut(
        id=signature.id,
        note_id=signature.note_id,
        note_version_id=signature.note_version_id,
        signer_user_id=signature.signer_user_id,
        signature_method=signature.signature_method,
        content_hash=signature.content_hash,
        signed_at=signature.signed_at,
    )
    return success(out.model_dump(by_alias=True, mode="json"))
