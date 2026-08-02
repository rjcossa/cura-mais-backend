"""Consultation module's own transactional outbox (spec 2.2, 26.23),
dispatched by the shared `app.core.outbox.OutboxDispatcher` — same shape
as every other module's own dispatcher.

`_deliver()` has a dedicated branch for `MEDICAL_RECORD_ARTIFACT_REQUESTED`
— this is the consumer for the events `note_service.py`'s `sign()`/
`amend()` already enqueue (Task 7), completing the Task 10 Medical Records
handoff the handoff doc asked to wire once this dispatcher exists. Per-row
delivery failures are never caught here — `app.core.outbox.OutboxDispatcher
.dispatch_once()` already isolates each row's exception, incrementing
`attempts`/retrying it later, which is exactly spec 23.9's "the handoff
MUST be asynchronous... the outbox event remains retryable" requirement;
swallowing the exception here would silently defeat that.

Every other event type falls through to a generic notification dispatch,
matching Appointments' own dispatcher pattern — it only fires when a
payload explicitly carries a `notificationCommand` key (same convention
`appointments/application/outbox_dispatcher.py::_deliver_notification`
established), which none of this module's current enqueue call sites set.
This is deliberately inert scaffolding today, ready for whichever future
task wires the `ConsultationNotification` template codes (spec 23.10) into
actual `notificationCommand` payloads.
"""

from __future__ import annotations

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_session_factory
from app.core.notifications import get_email_adapter, get_sms_adapter
from app.core.outbox import OutboxDispatcher
from app.modules.consultations.domain.events import ConsultationEvent
from app.modules.consultations.domain.models import EventOutbox
from app.modules.consultations.infrastructure.repositories import (
    SqlAlchemyAttachmentRepository,
    SqlAlchemyDiagnosisRepository,
    SqlAlchemyObservationRepository,
    SqlAlchemyOutcomeRepository,
)
from app.modules.identity.infrastructure.repositories import SqlAlchemyUserRepository
from app.shared.medical_records.port import get_medical_record_adapter

_dispatcher: OutboxDispatcher | None = None


async def _deliver_notification(session: AsyncSession, payload: dict) -> None:
    command = payload.get("notificationCommand")
    if not command:
        return  # Pure audit/event row — nothing patient/provider-facing to deliver.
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


async def _deliver_medical_record_handoff(session: AsyncSession, payload: dict) -> None:
    consultation_id = uuid.UUID(payload["consultationId"])
    signed_note_version_id = uuid.UUID(payload["signedNoteVersionId"])
    content_hash = payload["contentHash"]
    adapter = get_medical_record_adapter()

    if payload.get("kind") == "AMENDMENT":
        await adapter.amend_consultation_artifact(
            consultation_id=consultation_id,
            amended_note_version_id=signed_note_version_id,
            base_signed_version_id=uuid.UUID(payload["baseSignedVersionId"]),
            content_hash=content_hash,
            idempotency_reference=str(signed_note_version_id),
        )
        return

    diagnoses = [
        {
            "id": str(d.id),
            "diagnosisType": d.diagnosis_type,
            "code": d.code,
            "display": d.display,
            "clinicalText": d.clinical_text,
        }
        for d in await SqlAlchemyDiagnosisRepository(session).list_for_consultation(consultation_id, active_only=True)
    ]
    observations = [
        {"id": str(o.id), "code": o.code, "display": o.display, "valueType": o.value_type}
        for o in await SqlAlchemyObservationRepository(session).list_for_consultation(consultation_id)
    ]
    outcome_row = await SqlAlchemyOutcomeRepository(session).get_for_consultation(consultation_id)
    outcome = (
        {
            "disposition": outcome_row.disposition,
            "followUpRecommended": outcome_row.follow_up_recommended,
            "followUpTargetDate": outcome_row.follow_up_target_date.isoformat()
            if outcome_row.follow_up_target_date
            else None,
        }
        if outcome_row is not None
        else None
    )
    attachment_references = [
        a.document_id
        for a in await SqlAlchemyAttachmentRepository(session).list_for_consultation(consultation_id)
        if a.include_in_medical_record
    ]

    await adapter.create_consultation_artifact(
        consultation_id=consultation_id,
        signed_note_version_id=signed_note_version_id,
        content_hash=content_hash,
        diagnoses=diagnoses,
        observations=observations,
        outcome=outcome,
        attachment_references=attachment_references,
        idempotency_reference=str(signed_note_version_id),
    )


async def _deliver(row: EventOutbox, session: AsyncSession) -> None:
    payload = row.payload or {}

    if row.event_type == ConsultationEvent.MEDICAL_RECORD_ARTIFACT_REQUESTED:
        await _deliver_medical_record_handoff(session, payload)
    else:
        await _deliver_notification(session, payload)


def _get_dispatcher() -> OutboxDispatcher:
    global _dispatcher
    if _dispatcher is None:
        _dispatcher = OutboxDispatcher(
            name="consultations", session_factory=get_session_factory(), model=EventOutbox, deliver=_deliver
        )
    return _dispatcher


async def dispatch_once() -> int:
    return await _get_dispatcher().dispatch_once()


async def run_polling_loop(interval_seconds: float = 2.0, stop_event=None) -> None:
    await _get_dispatcher().run_polling_loop(interval_seconds, stop_event)
