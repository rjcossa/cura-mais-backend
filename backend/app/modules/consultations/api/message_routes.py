"""Secure consultation messaging (spec section 15) — REST fallback. Spec
15.1 allows a WebSocket/managed real-time transport in addition to this,
with Postgres remaining the durable source of truth either way; this
module implements the REST path only (see the handoff doc for why a real-
time push transport is deferred).
"""

from __future__ import annotations

import datetime
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Query, Request
from fastapi.responses import JSONResponse

from app.core.envelope import success
from app.core.exceptions import PermissionDeniedError
from app.core.idempotency import get_idempotent_response, save_idempotent_response
from app.modules.consultations.api.deps import CurrentAuth, DbSession, get_message_service
from app.modules.consultations.application.message_service import MessageService
from app.modules.consultations.application.schemas import MessageListOut, MessageOut, SendMessageRequest

router = APIRouter(prefix="/consultations", tags=["Consultations"])

_MESSAGE_PERMISSIONS = {"CONSULTATION_MESSAGE_SELF", "CONSULTATION_MESSAGE_ASSIGNED"}


def _to_out(message, service: MessageService) -> MessageOut:
    return MessageOut(
        message_id=message.id,
        sequence_number=message.sequence_number,
        sender_participant_id=message.sender_participant_id,
        message_type=message.message_type,
        text=service.decrypt_text(message),
        attachment_id=message.attachment_id,
        reply_to_message_id=message.reply_to_message_id,
        sent_at=message.sent_at,
        tombstoned=message.tombstoned_at is not None,
    )


@router.post("/{consultation_id}/messages", summary="Send a secure consultation message")
async def send_message(
    consultation_id: uuid.UUID,
    body: SendMessageRequest,
    auth: CurrentAuth,
    db: DbSession,
    request: Request,
    service: MessageService = Depends(get_message_service),
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
):
    if not _MESSAGE_PERMISSIONS & set(auth.claims.permissions):
        raise PermissionDeniedError()

    raw_body = await request.body()
    if idempotency_key:
        cached = await get_idempotent_response(db, "consultations.messages.send", idempotency_key, raw_body)
        if cached is not None:
            return JSONResponse(status_code=cached.status, content=cached.body)

    message = await service.send(
        consultation_id,
        sender_user_id=auth.user.id,
        client_message_id=body.client_message_id,
        message_type=body.message_type,
        text=body.text,
        attachment_id=body.attachment_id,
        reply_to_message_id=body.reply_to_message_id,
        now=datetime.datetime.now(datetime.UTC),
    )
    body_out = success(_to_out(message, service).model_dump(by_alias=True, mode="json"))
    if idempotency_key:
        await save_idempotent_response(db, "consultations.messages.send", idempotency_key, raw_body, 200, body_out)
    return body_out


@router.get("/{consultation_id}/messages", summary="List authorised messages")
async def list_messages(
    consultation_id: uuid.UUID,
    auth: CurrentAuth,
    after_sequence: int = Query(0, alias="afterSequence", ge=0),
    size: int = Query(100, ge=1, le=200),
    service: MessageService = Depends(get_message_service),
):
    if not _MESSAGE_PERMISSIONS & set(auth.claims.permissions):
        raise PermissionDeniedError()

    messages = await service.list_for_consultation(
        consultation_id, actor_user_id=auth.user.id, after_sequence=after_sequence, size=min(size, 100)
    )
    out = MessageListOut(content=[_to_out(m, service) for m in messages])
    return success(out.model_dump(by_alias=True, mode="json"))
