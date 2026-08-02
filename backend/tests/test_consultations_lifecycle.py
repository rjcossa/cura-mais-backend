"""Encounter lifecycle: start/pause/resume/complete/forced-termination
(spec section 14)."""

from __future__ import annotations

import datetime

from tests.conftest import (
    CONSULTATION_BACKOFFICE_APPROVER_PERMISSIONS,
    CONSULTATION_PROVIDER_PERMISSIONS,
    auth_header,
    get_consultation_version,
    make_startable_consultation,
    make_user_with_role,
    token_for,
)


async def _provider_headers(appt, *, mfa=True) -> dict:
    token = await token_for(appt.provider_user_id, ["DOCTOR"], CONSULTATION_PROVIDER_PERMISSIONS, mfa_verified=mfa)
    return auth_header(token)


async def _start(client, session_factory, consultation_id, headers) -> None:
    version = await get_consultation_version(session_factory, consultation_id)
    r = await client.post(
        f"/api/v1/provider/consultations/{consultation_id}/start", json={"expectedVersion": version}, headers=headers
    )
    assert r.status_code == 200, r.text


async def test_start_consultation_success_and_pushes_appointment_in_progress(client, session_factory):
    appt, consultation_id = await make_startable_consultation(session_factory)
    headers = await _provider_headers(appt)
    version = await get_consultation_version(session_factory, consultation_id)

    r = await client.post(
        f"/api/v1/provider/consultations/{consultation_id}/start", json={"expectedVersion": version}, headers=headers
    )
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    assert data["status"] == "IN_PROGRESS"
    assert data["actualStartAt"] is not None

    from sqlalchemy import select

    from app.modules.appointments.domain.models import Appointment
    from app.modules.consultations.domain.models import ConsultationParticipant

    async with session_factory() as session:
        appointment = await session.get(Appointment, appt.appointment_id)
        assert appointment.status == "IN_PROGRESS"

        participants = (
            (
                await session.execute(
                    select(ConsultationParticipant).where(ConsultationParticipant.consultation_id == consultation_id)
                )
            )
            .scalars()
            .all()
        )
        for p in participants:
            assert p.attendance_status == "PRESENT"


async def test_start_fails_without_patient_presence(client, session_factory):
    import datetime as _dt

    from tests.conftest import (
        create_consultation_via_adapter,
        make_confirmed_appointment,
        provision_consultation,
    )

    now = _dt.datetime.now(_dt.UTC)
    appt = await make_confirmed_appointment(session_factory, start_at=now + _dt.timedelta(minutes=5))
    consultation_id = await create_consultation_via_adapter(session_factory, appt.appointment_id)
    await provision_consultation(session_factory, consultation_id, now=now)

    from app.modules.consultations.domain.models import Consultation

    async with session_factory() as session:
        consultation = await session.get(Consultation, consultation_id)
        consultation.consent_state = "SATISFIED"
        await session.commit()

    version = await get_consultation_version(session_factory, consultation_id)
    r = await client.post(
        f"/api/v1/provider/consultations/{consultation_id}/start",
        json={"expectedVersion": version},
        headers=await _provider_headers(appt),
    )
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "CONSULTATION_REQUIRED_PARTICIPANT_ABSENT"


async def test_start_fails_without_consent(client, session_factory):
    appt, consultation_id = await make_startable_consultation(session_factory)

    from app.modules.consultations.domain.models import Consultation

    async with session_factory() as session:
        consultation = await session.get(Consultation, consultation_id)
        consultation.consent_state = "PENDING"
        await session.commit()

    version = await get_consultation_version(session_factory, consultation_id)
    r = await client.post(
        f"/api/v1/provider/consultations/{consultation_id}/start",
        json={"expectedVersion": version},
        headers=await _provider_headers(appt),
    )
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "CONSULTATION_CONSENT_REQUIRED"


async def test_start_fails_by_unassigned_provider(client, session_factory):
    from tests.conftest import make_bookable_provider

    appt, consultation_id = await make_startable_consultation(session_factory)
    other = await make_bookable_provider(session_factory)
    other_token = await token_for(other.user_id, ["DOCTOR"], CONSULTATION_PROVIDER_PERMISSIONS, mfa_verified=True)

    version = await get_consultation_version(session_factory, consultation_id)
    r = await client.post(
        f"/api/v1/provider/consultations/{consultation_id}/start",
        json={"expectedVersion": version},
        headers=auth_header(other_token),
    )
    assert r.status_code == 403
    assert r.json()["error"]["code"] == "CONSULTATION_PROVIDER_NOT_AUTHORISED"


async def test_start_fails_version_conflict(client, session_factory):
    appt, consultation_id = await make_startable_consultation(session_factory)

    r = await client.post(
        f"/api/v1/provider/consultations/{consultation_id}/start",
        json={"expectedVersion": 9999},
        headers=await _provider_headers(appt),
    )
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "CONSULTATION_VERSION_CONFLICT"


async def test_start_is_idempotent_via_idempotency_key(client, session_factory):
    appt, consultation_id = await make_startable_consultation(session_factory)
    version = await get_consultation_version(session_factory, consultation_id)
    headers = {**await _provider_headers(appt), "Idempotency-Key": "start-key-1"}

    r1 = await client.post(
        f"/api/v1/provider/consultations/{consultation_id}/start", json={"expectedVersion": version}, headers=headers
    )
    r2 = await client.post(
        f"/api/v1/provider/consultations/{consultation_id}/start", json={"expectedVersion": version}, headers=headers
    )
    assert r1.status_code == 200, r1.text
    assert r2.status_code == 200
    assert r1.json() == r2.json()


async def test_pause_and_resume(client, session_factory):
    appt, consultation_id = await make_startable_consultation(session_factory)
    headers = await _provider_headers(appt)
    await _start(client, session_factory, consultation_id, headers)

    pause_version = await get_consultation_version(session_factory, consultation_id)
    r_pause = await client.post(
        f"/api/v1/provider/consultations/{consultation_id}/pause",
        json={"reasonCode": "CONNECTION_INTERRUPTION", "expectedVersion": pause_version},
        headers=headers,
    )
    assert r_pause.status_code == 200, r_pause.text
    assert r_pause.json()["data"]["status"] == "PAUSED"

    resume_version = await get_consultation_version(session_factory, consultation_id)
    r_resume = await client.post(
        f"/api/v1/provider/consultations/{consultation_id}/resume",
        json={"expectedVersion": resume_version},
        headers=headers,
    )
    assert r_resume.status_code == 200, r_resume.text
    assert r_resume.json()["data"]["status"] == "IN_PROGRESS"


async def test_complete_records_outcome_and_sets_signature_required(client, session_factory):
    appt, consultation_id = await make_startable_consultation(session_factory)
    headers = await _provider_headers(appt)
    await _start(client, session_factory, consultation_id, headers)

    version = await get_consultation_version(session_factory, consultation_id)
    r = await client.post(
        f"/api/v1/provider/consultations/{consultation_id}/complete",
        json={
            "expectedVersion": version,
            "disposition": "FOLLOW_UP_REQUIRED",
            "followUp": {
                "recommended": True,
                "targetDate": (datetime.date.today() + datetime.timedelta(days=14)).isoformat(),
            },
            "patientInstructions": "Continue hydration and return if symptoms worsen.",
            "prescriptionRequested": True,
        },
        headers=headers,
    )
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    assert data["status"] == "COMPLETED"
    assert data["documentationStatus"] == "SIGNATURE_REQUIRED"

    from sqlalchemy import select

    from app.modules.appointments.domain.models import Appointment
    from app.modules.consultations.domain.models import ConsultationOutcome

    async with session_factory() as session:
        outcome = (
            await session.execute(
                select(ConsultationOutcome).where(ConsultationOutcome.consultation_id == consultation_id)
            )
        ).scalar_one()
        assert outcome.disposition == "FOLLOW_UP_REQUIRED"
        assert outcome.prescription_requested is True
        assert outcome.patient_instructions_ciphertext is not None

        appointment = await session.get(Appointment, appt.appointment_id)
        assert appointment.status == "COMPLETED"


async def test_complete_without_clinical_service_does_not_fabricate_diagnosis(client, session_factory):
    appt, consultation_id = await make_startable_consultation(session_factory)
    headers = await _provider_headers(appt)
    await _start(client, session_factory, consultation_id, headers)

    version = await get_consultation_version(session_factory, consultation_id)
    r = await client.post(
        f"/api/v1/provider/consultations/{consultation_id}/complete",
        json={"expectedVersion": version, "disposition": "NO_CLINICAL_SERVICE_DELIVERED"},
        headers=headers,
    )
    assert r.status_code == 200, r.text

    from sqlalchemy import select

    from app.modules.consultations.domain.models import ConsultationDiagnosis

    async with session_factory() as session:
        diagnoses = (
            (
                await session.execute(
                    select(ConsultationDiagnosis).where(ConsultationDiagnosis.consultation_id == consultation_id)
                )
            )
            .scalars()
            .all()
        )
        assert diagnoses == []


async def test_force_terminate_requires_backoffice_permission_and_mfa(client, session_factory):
    appt, consultation_id = await make_startable_consultation(session_factory)
    headers = await _provider_headers(appt)
    await _start(client, session_factory, consultation_id, headers)

    approver = await make_user_with_role(session_factory, "BACK_OFFICE_APPROVER")
    approver_token = await token_for(
        approver, ["BACK_OFFICE_APPROVER"], CONSULTATION_BACKOFFICE_APPROVER_PERMISSIONS, mfa_verified=True
    )

    version = await get_consultation_version(session_factory, consultation_id)
    r = await client.post(
        f"/api/v1/back-office/consultations/{consultation_id}/terminate",
        json={
            "reasonCode": "PRIVACY_INCIDENT",
            "comments": "Session terminated by safety operator.",
            "expectedVersion": version,
        },
        headers=auth_header(approver_token),
    )
    assert r.status_code == 200, r.text
    assert r.json()["data"]["status"] == "CANCELLED"

    from sqlalchemy import select

    from app.modules.consultations.domain.models import ConsultationIncident

    async with session_factory() as session:
        incidents = (
            (
                await session.execute(
                    select(ConsultationIncident).where(ConsultationIncident.consultation_id == consultation_id)
                )
            )
            .scalars()
            .all()
        )
        assert len(incidents) == 1
        assert incidents[0].severity == "CRITICAL"


async def test_force_terminate_rejects_without_mfa(client, session_factory):
    appt, consultation_id = await make_startable_consultation(session_factory)
    headers = await _provider_headers(appt)
    await _start(client, session_factory, consultation_id, headers)

    approver = await make_user_with_role(session_factory, "BACK_OFFICE_APPROVER")
    approver_token = await token_for(
        approver, ["BACK_OFFICE_APPROVER"], CONSULTATION_BACKOFFICE_APPROVER_PERMISSIONS, mfa_verified=False
    )

    version = await get_consultation_version(session_factory, consultation_id)
    r = await client.post(
        f"/api/v1/back-office/consultations/{consultation_id}/terminate",
        json={"reasonCode": "PRIVACY_INCIDENT", "expectedVersion": version},
        headers=auth_header(approver_token),
    )
    assert r.status_code == 401
