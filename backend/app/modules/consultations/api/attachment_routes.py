"""Attachment endpoints (spec section 18)."""

from __future__ import annotations

import datetime
import uuid

from fastapi import APIRouter, Depends, Query

from app.core.envelope import success
from app.core.exceptions import PermissionDeniedError
from app.modules.consultations.api.deps import CurrentAuth, get_attachment_service
from app.modules.consultations.application.attachment_service import AttachmentService
from app.modules.consultations.application.schemas import (
    AttachmentOut,
    AttachmentUploadOut,
    ConfirmAttachmentUploadRequest,
    CreateAttachmentUploadRequest,
)

router = APIRouter(prefix="/consultations", tags=["Consultations"])

_ATTACHMENT_PERMISSIONS = {"CONSULTATION_ATTACHMENT_MANAGE_SELF", "CONSULTATION_ATTACHMENT_MANAGE_ASSIGNED"}


def _to_out(attachment) -> dict:
    return AttachmentOut(
        id=attachment.id,
        document_id=attachment.document_id,
        attachment_type=attachment.attachment_type,
        visibility=attachment.visibility,
        processing_status=attachment.processing_status,
        caption=attachment.caption,
        include_in_medical_record=attachment.include_in_medical_record,
        uploaded_by_participant_id=attachment.uploaded_by_participant_id,
        created_at=attachment.created_at,
    ).model_dump(by_alias=True, mode="json")


@router.post("/{consultation_id}/attachments/upload-request", summary="Request a document upload")
async def create_upload_request(
    consultation_id: uuid.UUID,
    body: CreateAttachmentUploadRequest,
    auth: CurrentAuth,
    service: AttachmentService = Depends(get_attachment_service),
):
    if not _ATTACHMENT_PERMISSIONS & set(auth.claims.permissions):
        raise PermissionDeniedError()

    attachment, upload = await service.create_upload_request(
        consultation_id,
        actor_user_id=auth.user.id,
        attachment_type=body.attachment_type,
        visibility=body.visibility,
        file_name=body.file_name,
        mime_type=body.mime_type,
        file_size=body.file_size,
    )
    out = AttachmentUploadOut(
        attachment_id=attachment.id,
        document_id=upload.document_id,
        upload_url=upload.upload_url,
        expires_at=upload.expires_at,
    )
    return success(out.model_dump(by_alias=True, mode="json"))


@router.post("/{consultation_id}/attachments/{attachment_id}/confirm", summary="Confirm upload and metadata")
async def confirm_upload(
    consultation_id: uuid.UUID,
    attachment_id: uuid.UUID,
    body: ConfirmAttachmentUploadRequest,
    auth: CurrentAuth,
    service: AttachmentService = Depends(get_attachment_service),
):
    if not _ATTACHMENT_PERMISSIONS & set(auth.claims.permissions):
        raise PermissionDeniedError()

    attachment = await service.confirm_upload(
        consultation_id,
        attachment_id,
        actor_user_id=auth.user.id,
        checksum=body.checksum,
        caption=body.caption,
        include_in_medical_record=body.include_in_medical_record,
    )
    return success(_to_out(attachment))


@router.get("/{consultation_id}/attachments", summary="List authorised attachments")
async def list_attachments(
    consultation_id: uuid.UUID,
    auth: CurrentAuth,
    service: AttachmentService = Depends(get_attachment_service),
):
    if not _ATTACHMENT_PERMISSIONS & set(auth.claims.permissions):
        raise PermissionDeniedError()

    attachments = await service.list_for_consultation(consultation_id, actor_user_id=auth.user.id)
    return success([_to_out(a) for a in attachments])


@router.delete("/{consultation_id}/attachments/{attachment_id}", summary="Remove eligible attachment association")
async def remove_attachment(
    consultation_id: uuid.UUID,
    attachment_id: uuid.UUID,
    auth: CurrentAuth,
    reason: str = Query("Removed by participant.", max_length=500),
    service: AttachmentService = Depends(get_attachment_service),
):
    if not _ATTACHMENT_PERMISSIONS & set(auth.claims.permissions):
        raise PermissionDeniedError()

    attachment = await service.remove(
        consultation_id,
        attachment_id,
        actor_user_id=auth.user.id,
        reason=reason,
        now=datetime.datetime.now(datetime.UTC),
    )
    return success(_to_out(attachment))
