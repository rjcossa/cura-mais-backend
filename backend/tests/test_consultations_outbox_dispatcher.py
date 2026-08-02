"""Consultation module's outbox dispatcher — Medical Records handoff
consumer (spec 23.9) for the `MedicalRecordArtifactRequested` events
`note_service.py`'s `sign()`/`amend()` already enqueue (Task 7).
"""

from __future__ import annotations

import uuid

from sqlalchemy import select

from app.modules.consultations.application.outbox_dispatcher import dispatch_once
from app.modules.consultations.domain.models import EventOutbox
from app.shared.medical_records.port import get_medical_record_adapter
from tests.conftest import (
    CONSULTATION_PROVIDER_PERMISSIONS,
    auth_header,
    create_consultation_via_adapter,
    get_consultation_version,
    make_confirmed_appointment,
    token_for,
)

_MINIMAL_CONTENT = {
    "chiefComplaint": "Persistent cough",
    "assessment": "Likely uncomplicated upper respiratory infection.",
    "plan": "Supportive care and safety-net advice.",
}


async def _provider_headers(appt) -> dict:
    token = await token_for(appt.provider_user_id, ["DOCTOR"], CONSULTATION_PROVIDER_PERMISSIONS, mfa_verified=True)
    return auth_header(token)


async def _setup_and_sign(client, session_factory):
    appt = await make_confirmed_appointment(session_factory)
    consultation_id = await create_consultation_via_adapter(session_factory, appt.appointment_id)
    headers = await _provider_headers(appt)

    r = await client.put(
        f"/api/v1/provider/consultations/{consultation_id}/note",
        json={"expectedNoteVersion": 0, "content": _MINIMAL_CONTENT},
        headers=headers,
    )
    assert r.status_code == 200, r.text

    version = await get_consultation_version(session_factory, consultation_id)
    r2 = await client.post(
        f"/api/v1/provider/consultations/{consultation_id}/note/sign",
        json={
            "noteVersion": 1,
            "attestation": "I confirm this note accurately represents the consultation.",
            "recentAuthenticationReference": "reauth-abc123",
            "expectedConsultationVersion": version,
        },
        headers=headers,
    )
    assert r2.status_code == 200, r2.text
    return appt, consultation_id, headers, r2.json()["data"]["noteVersionId"]


async def test_medical_record_handoff_creates_artifact_on_sign(client, session_factory):
    _appt, consultation_id, _headers, signed_note_version_id = await _setup_and_sign(client, session_factory)

    processed = await dispatch_once()
    assert processed >= 1

    async with session_factory() as session:
        rows = (
            (
                await session.execute(
                    select(EventOutbox).where(EventOutbox.event_type == "MedicalRecordArtifactRequested")
                )
            )
            .scalars()
            .all()
        )
        assert len(rows) == 1
        assert rows[0].status == "PROCESSED"
        assert rows[0].payload["consultationId"] == str(consultation_id)

    adapter = get_medical_record_adapter()
    result = await adapter.create_consultation_artifact(
        consultation_id=consultation_id,
        signed_note_version_id=uuid.UUID(signed_note_version_id),
        content_hash="irrelevant-for-dedup-lookup",
        diagnoses=[],
        observations=[],
        outcome=None,
        attachment_references=[],
        idempotency_reference=signed_note_version_id,
    )
    assert result.status == "CREATED"


async def test_medical_record_handoff_amendment_after_sign(client, session_factory):
    _appt, consultation_id, headers, signed_note_version_id = await _setup_and_sign(client, session_factory)
    await dispatch_once()

    r = await client.post(
        f"/api/v1/provider/consultations/{consultation_id}/note/amendments",
        json={
            "baseSignedVersion": 1,
            "amendmentReasonCode": "CLARIFICATION",
            "amendmentReason": "Added missing detail after review.",
            "content": {**_MINIMAL_CONTENT, "plan": "Updated plan — antibiotics considered."},
            "recentAuthenticationReference": "reauth-abc123",
        },
        headers=headers,
    )
    assert r.status_code == 200, r.text
    amended_note_version_id = r.json()["data"]["noteVersionId"]

    processed = await dispatch_once()
    assert processed >= 1

    adapter = get_medical_record_adapter()
    result = await adapter.amend_consultation_artifact(
        consultation_id=consultation_id,
        amended_note_version_id=uuid.UUID(amended_note_version_id),
        base_signed_version_id=uuid.UUID(signed_note_version_id),
        content_hash="irrelevant-for-dedup-lookup",
        idempotency_reference=amended_note_version_id,
    )
    assert result.status == "AMENDED"


async def test_dispatch_once_is_a_no_op_with_no_pending_rows(session_factory):
    processed = await dispatch_once()
    assert processed == 0
