"""Consultation creation from AppointmentConfirmed, reschedule/cancel
handling, and retrieval endpoints (spec sections 6, 9)."""

from __future__ import annotations

import datetime
import uuid

from sqlalchemy import select

from tests.conftest import (
    CONSULTATION_PATIENT_PERMISSIONS,
    CONSULTATION_PROVIDER_PERMISSIONS,
    ConfirmedAppointment,
    auth_header,
    create_consultation_via_adapter,
    make_confirmed_appointment,
    make_user_with_role,
    token_for,
)


async def _patient_headers(appt: ConfirmedAppointment) -> dict:
    token = await token_for(appt.patient_user_id, ["PATIENT"], CONSULTATION_PATIENT_PERMISSIONS)
    return auth_header(token)


async def _provider_headers(appt: ConfirmedAppointment) -> dict:
    token = await token_for(appt.provider_user_id, ["DOCTOR"], CONSULTATION_PROVIDER_PERMISSIONS)
    return auth_header(token)


async def test_creation_from_confirmed_virtual_appointment(session_factory):
    appt = await make_confirmed_appointment(session_factory, delivery_mode="VIDEO")
    session_id = await create_consultation_via_adapter(session_factory, appt.appointment_id)

    from app.modules.consultations.domain.models import Consultation, ConsultationParticipant

    async with session_factory() as session:
        consultation = await session.get(Consultation, session_id)
        assert consultation is not None
        assert consultation.status == "SCHEDULED"
        assert consultation.provisioning_status == "NOT_REQUESTED"
        assert consultation.documentation_status == "NOT_STARTED"
        assert consultation.consent_state == "PENDING"
        assert consultation.provider_id == appt.provider_id
        assert consultation.patient_id == appt.patient_user_id
        assert consultation.consultation_number.startswith("CON-")
        assert consultation.appointment_snapshot["deliveryMode"] == "VIDEO"

        participants = (
            (
                await session.execute(
                    select(ConsultationParticipant).where(ConsultationParticipant.consultation_id == session_id)
                )
            )
            .scalars()
            .all()
        )
        types = {p.participant_type for p in participants}
        assert types == {"PRIMARY_PROVIDER", "PATIENT"}
        for p in participants:
            assert p.allowed_capabilities == ["AUDIO", "VIDEO", "CHAT"]
            assert p.attendance_status == "EXPECTED"


async def test_creation_from_confirmed_in_person_appointment_skips_provisioning(session_factory):
    appt = await make_confirmed_appointment(session_factory, delivery_mode="IN_PERSON")
    session_id = await create_consultation_via_adapter(session_factory, appt.appointment_id)

    from app.modules.consultations.domain.models import Consultation

    async with session_factory() as session:
        consultation = await session.get(Consultation, session_id)
        assert consultation.provisioning_status == "NOT_REQUIRED"


async def test_creation_is_idempotent_by_appointment(session_factory):
    appt = await make_confirmed_appointment(session_factory)
    first = await create_consultation_via_adapter(session_factory, appt.appointment_id)
    second = await create_consultation_via_adapter(session_factory, appt.appointment_id)
    assert first == second

    from app.modules.consultations.domain.models import Consultation

    async with session_factory() as session:
        count = (
            (await session.execute(select(Consultation).where(Consultation.appointment_id == appt.appointment_id)))
            .scalars()
            .all()
        )
        assert len(count) == 1


async def test_creation_rejects_unconfirmed_appointment(session_factory):
    appt = await make_confirmed_appointment(session_factory, status="PENDING_PAYMENT")
    from app.modules.consultations.domain.exceptions import ConsultationError

    try:
        await create_consultation_via_adapter(session_factory, appt.appointment_id)
        raise AssertionError("expected ConsultationError")
    except ConsultationError as exc:
        assert exc.code == "CONSULTATION_APPOINTMENT_INVALID"


async def test_appointment_confirmed_event_delivery_creates_real_consultation(session_factory):
    """End-to-end proof of the wiring: Appointments' own outbox dispatcher,
    delivering a real `AppointmentConfirmed` row, actually creates a
    consultation and stamps `appointment.consultation_session_id`.
    """
    from app.modules.appointments.application.outbox_dispatcher import dispatch_once
    from app.modules.appointments.domain.models import Appointment
    from app.modules.appointments.domain.models import EventOutbox as AppointmentsOutbox
    from app.modules.consultations.domain.models import Consultation

    appt = await make_confirmed_appointment(session_factory, delivery_mode="VIDEO")

    async with session_factory() as session:
        session.add(
            AppointmentsOutbox(
                event_type="AppointmentConfirmed",
                aggregate_type="Appointment",
                aggregate_id=appt.appointment_id,
                payload={"appointmentId": str(appt.appointment_id)},
                status="PENDING",
            )
        )
        await session.commit()

    processed = await dispatch_once()
    assert processed == 1

    async with session_factory() as session:
        appointment = await session.get(Appointment, appt.appointment_id)
        assert appointment.consultation_session_id is not None
        consultation = await session.get(Consultation, appointment.consultation_session_id)
        assert consultation is not None
        assert consultation.appointment_id == appt.appointment_id


async def test_get_consultation_for_patient(client, session_factory):
    appt = await make_confirmed_appointment(session_factory)
    session_id = await create_consultation_via_adapter(session_factory, appt.appointment_id)

    r = await client.get(f"/api/v1/consultations/{session_id}", headers=await _patient_headers(appt))
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    assert data["id"] == str(session_id)
    assert data["patient"]["id"] == str(appt.patient_user_id)
    assert data["status"] == "SCHEDULED"
    assert data["consentState"] == "PENDING"
    assert data["joinEligible"] is False
    assert "ACCEPT_TELECONSULTATION_CONSENT" in data["requiredActions"]


async def test_get_consultation_for_assigned_provider(client, session_factory):
    appt = await make_confirmed_appointment(session_factory)
    session_id = await create_consultation_via_adapter(session_factory, appt.appointment_id)

    r = await client.get(f"/api/v1/consultations/{session_id}", headers=await _provider_headers(appt))
    assert r.status_code == 200, r.text
    assert r.json()["data"]["provider"]["id"] == str(appt.provider_id)


async def test_get_consultation_conceals_existence_for_unrelated_user(client, session_factory):
    appt = await make_confirmed_appointment(session_factory)
    session_id = await create_consultation_via_adapter(session_factory, appt.appointment_id)

    other_user = await make_user_with_role(session_factory, "PATIENT")
    token = await token_for(other_user, ["PATIENT"], CONSULTATION_PATIENT_PERMISSIONS)

    r = await client.get(f"/api/v1/consultations/{session_id}", headers=auth_header(token))
    assert r.status_code == 404


async def test_resolve_consultation_by_appointment(client, session_factory):
    appt = await make_confirmed_appointment(session_factory)
    await create_consultation_via_adapter(session_factory, appt.appointment_id)

    r = await client.get(
        f"/api/v1/appointments/{appt.appointment_id}/consultation", headers=await _patient_headers(appt)
    )
    assert r.status_code == 200, r.text
    assert r.json()["data"]["appointmentId"] == str(appt.appointment_id)


async def test_resolve_consultation_by_appointment_404_before_creation(client, session_factory):
    appt = await make_confirmed_appointment(session_factory)
    r = await client.get(
        f"/api/v1/appointments/{appt.appointment_id}/consultation", headers=await _patient_headers(appt)
    )
    assert r.status_code == 404


async def test_list_my_consultations_patient_role(client, session_factory):
    appt = await make_confirmed_appointment(session_factory)
    await create_consultation_via_adapter(session_factory, appt.appointment_id)

    r = await client.get("/api/v1/consultations/me?role=PATIENT", headers=await _patient_headers(appt))
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    assert data["totalElements"] == 1
    assert data["content"][0]["patientId"] == str(appt.patient_user_id)


async def test_list_my_consultations_provider_role(client, session_factory):
    appt = await make_confirmed_appointment(session_factory)
    await create_consultation_via_adapter(session_factory, appt.appointment_id)

    r = await client.get("/api/v1/consultations/me?role=PROVIDER", headers=await _provider_headers(appt))
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    assert data["totalElements"] == 1
    assert data["content"][0]["providerId"] == str(appt.provider_id)


async def test_reschedule_updates_join_window_and_revokes_grants(session_factory):
    from app.modules.consultations.domain.models import (
        Consultation,
        ConsultationAccessGrant,
        ConsultationCommunicationSession,
        ConsultationParticipant,
    )

    appt = await make_confirmed_appointment(session_factory)
    session_id = await create_consultation_via_adapter(session_factory, appt.appointment_id)

    async with session_factory() as session:
        participant = (
            await session.execute(
                select(ConsultationParticipant).where(
                    ConsultationParticipant.consultation_id == session_id,
                    ConsultationParticipant.participant_type == "PATIENT",
                )
            )
        ).scalar_one()
        comm_session = ConsultationCommunicationSession(
            consultation_id=session_id,
            provider_code="MOCK_REALTIME",
            external_session_id=f"mock-room-{uuid.uuid4().hex[:10]}",
            status="READY",
        )
        session.add(comm_session)
        await session.flush()
        now = datetime.datetime.now(datetime.UTC)
        session.add(
            ConsultationAccessGrant(
                consultation_id=session_id,
                participant_id=participant.id,
                communication_session_id=comm_session.id,
                token_jti_hash="test-hash",
                capabilities=["AUDIO"],
                issued_at=now,
                expires_at=now + datetime.timedelta(minutes=15),
            )
        )
        await session.commit()

    new_start = appt.start_at + datetime.timedelta(days=1)
    new_end = appt.end_at + datetime.timedelta(days=1)

    from app.shared.consultation.port import get_consultation_adapter

    async with session_factory() as session:
        await get_consultation_adapter(session).reschedule_consultation_session(
            session_id, delivery_mode=appt.delivery_mode, scheduled_start_at=new_start, scheduled_end_at=new_end
        )
        await session.commit()

    async with session_factory() as session:
        consultation = await session.get(Consultation, session_id)
        assert consultation.scheduled_start_at == new_start
        assert consultation.scheduled_end_at == new_end

        grant = (
            await session.execute(
                select(ConsultationAccessGrant).where(ConsultationAccessGrant.consultation_id == session_id)
            )
        ).scalar_one()
        assert grant.revoked_at is not None
        assert grant.revoke_reason == "CONSULTATION_RESCHEDULED"


async def test_reschedule_via_real_appointment_event(session_factory):
    from app.modules.appointments.application.outbox_dispatcher import dispatch_once
    from app.modules.appointments.domain.models import EventOutbox as AppointmentsOutbox
    from app.modules.consultations.domain.models import Consultation

    appt = await make_confirmed_appointment(session_factory)
    session_id = await create_consultation_via_adapter(session_factory, appt.appointment_id)
    new_start = appt.start_at + datetime.timedelta(days=2)
    new_end = appt.end_at + datetime.timedelta(days=2)

    async with session_factory() as session:
        from app.modules.appointments.domain.models import Appointment

        appointment = await session.get(Appointment, appt.appointment_id)
        appointment.start_at = new_start
        appointment.end_at = new_end
        session.add(
            AppointmentsOutbox(
                event_type="AppointmentRescheduled",
                aggregate_type="Appointment",
                aggregate_id=appt.appointment_id,
                payload={"appointmentId": str(appt.appointment_id)},
                status="PENDING",
            )
        )
        await session.commit()

    processed = await dispatch_once()
    assert processed == 1

    async with session_factory() as session:
        consultation = await session.get(Consultation, session_id)
        assert consultation.scheduled_start_at == new_start


async def test_cancel_before_start_via_real_appointment_event(session_factory):
    from app.modules.appointments.application.outbox_dispatcher import dispatch_once
    from app.modules.appointments.domain.models import EventOutbox as AppointmentsOutbox
    from app.modules.consultations.domain.models import Consultation

    appt = await make_confirmed_appointment(session_factory)
    session_id = await create_consultation_via_adapter(session_factory, appt.appointment_id)

    async with session_factory() as session:
        session.add(
            AppointmentsOutbox(
                event_type="AppointmentCancelledByPatient",
                aggregate_type="Appointment",
                aggregate_id=appt.appointment_id,
                payload={"appointmentId": str(appt.appointment_id)},
                status="PENDING",
            )
        )
        await session.commit()

    processed = await dispatch_once()
    assert processed == 1

    async with session_factory() as session:
        consultation = await session.get(Consultation, session_id)
        assert consultation.status == "CANCELLED"
        assert consultation.cancelled_at is not None


async def test_cancel_during_active_encounter_creates_incident_not_silent_cancel(session_factory):
    from app.modules.consultations.domain.models import Consultation, ConsultationIncident

    appt = await make_confirmed_appointment(session_factory)
    session_id = await create_consultation_via_adapter(session_factory, appt.appointment_id)

    async with session_factory() as session:
        consultation = await session.get(Consultation, session_id)
        consultation.status = "IN_PROGRESS"
        consultation.actual_start_at = datetime.datetime.now(datetime.UTC)
        await session.commit()

    from app.shared.consultation.port import get_consultation_adapter

    async with session_factory() as session:
        await get_consultation_adapter(session).cancel_consultation_session(session_id)
        await session.commit()

    async with session_factory() as session:
        consultation = await session.get(Consultation, session_id)
        assert consultation.status == "IN_PROGRESS"

        incidents = (
            (
                await session.execute(
                    select(ConsultationIncident).where(ConsultationIncident.consultation_id == session_id)
                )
            )
            .scalars()
            .all()
        )
        assert len(incidents) == 1
        assert incidents[0].severity == "CRITICAL"
