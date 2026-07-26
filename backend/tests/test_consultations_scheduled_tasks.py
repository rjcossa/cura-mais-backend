"""Consultation module's scheduled jobs (spec section 31): provisioning
scan+retry, access-grant expiry, overdue-documentation scan.
"""

from __future__ import annotations

import datetime

from sqlalchemy import select

from app.modules.consultations.application.scheduled_tasks import run_once
from app.modules.consultations.domain.models import (
    Consultation,
    ConsultationAccessGrant,
    ConsultationParticipant,
)
from tests.conftest import (
    create_consultation_via_adapter,
    make_confirmed_appointment,
    make_startable_consultation,
)


async def test_scheduled_run_provisions_due_consultation(session_factory):
    now = datetime.datetime.now(datetime.UTC)
    appt = await make_confirmed_appointment(session_factory, start_at=now + datetime.timedelta(minutes=10))
    consultation_id = await create_consultation_via_adapter(session_factory, appt.appointment_id)

    async with session_factory() as session:
        consultation = await session.get(Consultation, consultation_id)
        assert consultation.provisioning_status == "NOT_REQUESTED"

    await run_once()

    async with session_factory() as session:
        consultation = await session.get(Consultation, consultation_id)
        assert consultation.provisioning_status == "READY"
        assert consultation.current_communication_session_id is not None


async def test_scheduled_run_does_not_provision_far_future_consultation(session_factory):
    now = datetime.datetime.now(datetime.UTC)
    appt = await make_confirmed_appointment(session_factory, start_at=now + datetime.timedelta(days=3))
    consultation_id = await create_consultation_via_adapter(session_factory, appt.appointment_id)

    await run_once()

    async with session_factory() as session:
        consultation = await session.get(Consultation, consultation_id)
        assert consultation.provisioning_status == "NOT_REQUESTED"


async def test_scheduled_run_expires_unrevoked_access_grants(session_factory):
    _appt, consultation_id = await make_startable_consultation(session_factory)

    async with session_factory() as session:
        consultation = await session.get(Consultation, consultation_id)
        participant = (
            await session.execute(
                select(ConsultationParticipant).where(
                    ConsultationParticipant.consultation_id == consultation_id,
                    ConsultationParticipant.participant_type == "PATIENT",
                )
            )
        ).scalar_one()
        session_row_id = consultation.current_communication_session_id

        past = datetime.datetime.now(datetime.UTC) - datetime.timedelta(hours=1)
        grant = ConsultationAccessGrant(
            consultation_id=consultation_id,
            participant_id=participant.id,
            communication_session_id=session_row_id,
            token_jti_hash="test-hash-expired",
            capabilities=["AUDIO", "VIDEO", "CHAT"],
            issued_at=past - datetime.timedelta(minutes=15),
            expires_at=past,
        )
        session.add(grant)
        await session.commit()
        grant_id = grant.id

    await run_once()

    async with session_factory() as session:
        updated = await session.get(ConsultationAccessGrant, grant_id)
        assert updated.revoked_at is not None
        assert updated.revoke_reason == "EXPIRED"


async def test_scheduled_run_marks_overdue_documentation(session_factory):
    appt = await make_confirmed_appointment(session_factory)
    consultation_id = await create_consultation_via_adapter(session_factory, appt.appointment_id)

    async with session_factory() as session:
        consultation = await session.get(Consultation, consultation_id)
        consultation.documentation_status = "DRAFT"
        consultation.documentation_due_at = datetime.datetime.now(datetime.UTC) - datetime.timedelta(hours=2)
        await session.commit()

    await run_once()

    async with session_factory() as session:
        consultation = await session.get(Consultation, consultation_id)
        assert consultation.documentation_status == "OVERDUE"


async def test_scheduled_run_leaves_active_access_grants_alone(session_factory):
    _appt, consultation_id = await make_startable_consultation(session_factory)

    async with session_factory() as session:
        consultation = await session.get(Consultation, consultation_id)
        participant = (
            await session.execute(
                select(ConsultationParticipant).where(
                    ConsultationParticipant.consultation_id == consultation_id,
                    ConsultationParticipant.participant_type == "PATIENT",
                )
            )
        ).scalar_one()
        now = datetime.datetime.now(datetime.UTC)
        grant = ConsultationAccessGrant(
            consultation_id=consultation_id,
            participant_id=participant.id,
            communication_session_id=consultation.current_communication_session_id,
            token_jti_hash="test-hash-active",
            capabilities=["AUDIO", "VIDEO", "CHAT"],
            issued_at=now,
            expires_at=now + datetime.timedelta(minutes=15),
        )
        session.add(grant)
        await session.commit()
        grant_id = grant.id

    await run_once()

    async with session_factory() as session:
        updated = await session.get(ConsultationAccessGrant, grant_id)
        assert updated.revoked_at is None
