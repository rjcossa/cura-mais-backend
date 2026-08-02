"""Prescriptions module's own transactional outbox, dispatched by the
shared `app.core.outbox.OutboxDispatcher` — same shape as every other
module's own dispatcher.

`_deliver()` has a dedicated branch for `PrescriptionDocumentRequested`,
completing the asynchronous document-generation handoff `IssuanceService
.issue()` enqueues (spec 21.7). Every other event type falls through to a
generic notification dispatch, matching Consultations' own dispatcher
pattern — inert scaffolding today since no enqueue call site in this
module sets a `notificationCommand` payload key yet.
"""

from __future__ import annotations

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.database import get_session_factory
from app.core.notifications import get_email_adapter, get_sms_adapter
from app.core.outbox import OutboxDispatcher
from app.modules.identity.infrastructure.repositories import SqlAlchemyUserRepository
from app.modules.prescriptions.application.document_access_service import DocumentAccessService
from app.modules.prescriptions.domain.events import PrescriptionEvent
from app.modules.prescriptions.domain.models import EventOutbox
from app.modules.prescriptions.infrastructure.repositories import (
    SqlAlchemyDocumentRepository,
    SqlAlchemyOutboxRepository,
    SqlAlchemyPrescriptionRepository,
)
from app.shared.documents.port import get_document_adapter

_dispatcher: OutboxDispatcher | None = None


async def _deliver_notification(session: AsyncSession, payload: dict) -> None:
    command = payload.get("notificationCommand")
    if not command:
        return
    recipient_user_id = payload.get("recipientUserId")
    if recipient_user_id is None:
        return
    user = await SqlAlchemyUserRepository(session).get_by_id(uuid.UUID(recipient_user_id))
    if user is None:
        return

    channel = payload.get("channel", "EMAIL")
    parameters = {k: v for k, v in payload.items() if k not in {"notificationCommand", "channel", "recipientUserId"}}
    if channel == "SMS" and user.mobile_number:
        await get_sms_adapter().send(destination=user.mobile_number, template_code=command, parameters=parameters)
    elif user.email:
        await get_email_adapter().send(destination=user.email, template_code=command, parameters=parameters)


async def _deliver_document_request(session: AsyncSession, payload: dict) -> None:
    import datetime

    service = DocumentAccessService(
        SqlAlchemyPrescriptionRepository(session),
        SqlAlchemyDocumentRepository(session),
        None,  # type: ignore[arg-type]  # not needed for generation requests
        SqlAlchemyOutboxRepository(session),
        get_document_adapter(),
        get_settings(),
    )
    await service.request_generation(
        uuid.UUID(payload["prescriptionId"]),
        canonical_payload_hash=payload["canonicalPayloadHash"],
        now=datetime.datetime.now(datetime.UTC),
    )


async def _deliver(row: EventOutbox, session: AsyncSession) -> None:
    payload = row.payload or {}
    if row.event_type == PrescriptionEvent.DOCUMENT_REQUESTED:
        await _deliver_document_request(session, payload)
    else:
        await _deliver_notification(session, payload)


def _get_dispatcher() -> OutboxDispatcher:
    global _dispatcher
    if _dispatcher is None:
        _dispatcher = OutboxDispatcher(
            name="prescriptions", session_factory=get_session_factory(), model=EventOutbox, deliver=_deliver
        )
    return _dispatcher


async def dispatch_once() -> int:
    return await _get_dispatcher().dispatch_once()


async def run_polling_loop(interval_seconds: float = 2.0, stop_event=None) -> None:
    await _get_dispatcher().run_polling_loop(interval_seconds, stop_event)
