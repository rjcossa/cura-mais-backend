"""Consent capture/withdrawal and participant invite/accept/revoke
(spec sections 10.1-10.5)."""

from __future__ import annotations

import datetime

from sqlalchemy import select

from tests.conftest import (
    CONSULTATION_PATIENT_PERMISSIONS,
    CONSULTATION_PROVIDER_PERMISSIONS,
    auth_header,
    create_consultation_via_adapter,
    make_confirmed_appointment,
    make_user_with_role,
    token_for,
)


async def _patient_headers(appt) -> dict:
    token = await token_for(appt.patient_user_id, ["PATIENT"], CONSULTATION_PATIENT_PERMISSIONS)
    return auth_header(token)


async def _provider_headers(appt) -> dict:
    token = await token_for(appt.provider_user_id, ["DOCTOR"], CONSULTATION_PROVIDER_PERMISSIONS, mfa_verified=True)
    return auth_header(token)


async def _grant(client, consultation_id, headers, *, consent_type, decision="GRANTED", subject_patient_id=None):
    body = {
        "consentType": consent_type,
        "policyCode": f"{consent_type}_POLICY_MZ",
        "policyVersion": "2026-01",
        "decision": decision,
        "captureMethod": "WEB_CHECKBOX",
    }
    if subject_patient_id:
        body["subjectPatientId"] = str(subject_patient_id)
    return await client.post(f"/api/v1/consultations/{consultation_id}/consents", json=body, headers=headers)


async def test_granting_both_mandatory_consents_satisfies_consent_state(client, session_factory):
    appt = await make_confirmed_appointment(session_factory, delivery_mode="VIDEO")
    consultation_id = await create_consultation_via_adapter(session_factory, appt.appointment_id)
    headers = await _patient_headers(appt)

    r1 = await _grant(client, consultation_id, headers, consent_type="TELECONSULTATION")
    assert r1.status_code == 200, r1.text
    r2 = await _grant(client, consultation_id, headers, consent_type="CLINICAL_DATA_PROCESSING")
    assert r2.status_code == 200, r2.text

    from app.modules.consultations.domain.models import Consultation

    async with session_factory() as session:
        consultation = await session.get(Consultation, consultation_id)
        assert consultation.consent_state == "SATISFIED"


async def test_declining_mandatory_consent_sets_declined_state(client, session_factory):
    appt = await make_confirmed_appointment(session_factory)
    consultation_id = await create_consultation_via_adapter(session_factory, appt.appointment_id)
    headers = await _patient_headers(appt)

    await _grant(client, consultation_id, headers, consent_type="TELECONSULTATION", decision="DECLINED")

    from app.modules.consultations.domain.models import Consultation

    async with session_factory() as session:
        consultation = await session.get(Consultation, consultation_id)
        assert consultation.consent_state == "DECLINED"


async def test_consent_capture_rejects_unrelated_user(client, session_factory):
    appt = await make_confirmed_appointment(session_factory)
    consultation_id = await create_consultation_via_adapter(session_factory, appt.appointment_id)

    other = await make_user_with_role(session_factory, "PATIENT")
    token = await token_for(other, ["PATIENT"], CONSULTATION_PATIENT_PERMISSIONS)

    r = await _grant(client, consultation_id, auth_header(token), consent_type="TELECONSULTATION")
    assert r.status_code == 403
    assert r.json()["error"]["code"] == "CONSULTATION_PARTICIPANT_NOT_AUTHORISED"


async def test_guardian_consent_rejected_no_dependant_module(client, session_factory):
    """Documents the known gap (`IdentityAdapter.validate_guardian_authority`
    always returns False — no dependant/guardian module exists yet).
    """
    appt = await make_confirmed_appointment(session_factory)
    consultation_id = await create_consultation_via_adapter(session_factory, appt.appointment_id)
    headers = await _patient_headers(appt)
    other_patient_id = await make_user_with_role(session_factory, "PATIENT")

    r = await _grant(
        client, consultation_id, headers, consent_type="TELECONSULTATION", subject_patient_id=other_patient_id
    )
    assert r.status_code == 403
    assert r.json()["error"]["code"] == "CONSULTATION_GUARDIAN_AUTHORITY_INVALID"


async def test_withdraw_consent_during_active_encounter_creates_incident(client, session_factory):
    appt = await make_confirmed_appointment(session_factory)
    consultation_id = await create_consultation_via_adapter(session_factory, appt.appointment_id)
    headers = await _patient_headers(appt)

    r = await _grant(client, consultation_id, headers, consent_type="TELECONSULTATION")
    consent_id = r.json()["data"]["id"]

    from app.modules.consultations.domain.models import Consultation

    async with session_factory() as session:
        consultation = await session.get(Consultation, consultation_id)
        consultation.status = "IN_PROGRESS"
        await session.commit()

    r2 = await client.post(
        f"/api/v1/consultations/{consultation_id}/consents/{consent_id}/withdraw",
        json={"reason": "Patient changed their mind mid-encounter."},
        headers=headers,
    )
    assert r2.status_code == 200, r2.text
    assert r2.json()["data"]["withdrawnAt"] is not None

    from app.modules.consultations.domain.models import ConsultationIncident

    async with session_factory() as session:
        consultation = await session.get(Consultation, consultation_id)
        assert consultation.consent_state == "WITHDRAWN"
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
        assert incidents[0].category == "CONSENT_CONCERN"


async def test_withdraw_consent_before_start_does_not_create_incident(client, session_factory):
    appt = await make_confirmed_appointment(session_factory)
    consultation_id = await create_consultation_via_adapter(session_factory, appt.appointment_id)
    headers = await _patient_headers(appt)

    r = await _grant(client, consultation_id, headers, consent_type="TELECONSULTATION")
    consent_id = r.json()["data"]["id"]

    r2 = await client.post(
        f"/api/v1/consultations/{consultation_id}/consents/{consent_id}/withdraw",
        json={"reason": "Changed my mind."},
        headers=headers,
    )
    assert r2.status_code == 200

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
        assert len(incidents) == 0


async def test_list_consents(client, session_factory):
    appt = await make_confirmed_appointment(session_factory)
    consultation_id = await create_consultation_via_adapter(session_factory, appt.appointment_id)
    headers = await _patient_headers(appt)
    await _grant(client, consultation_id, headers, consent_type="TELECONSULTATION")

    r = await client.get(f"/api/v1/consultations/{consultation_id}/consents", headers=headers)
    assert r.status_code == 200, r.text
    assert len(r.json()["data"]) == 1


async def test_invite_interpreter_and_accept(client, session_factory):
    appt = await make_confirmed_appointment(session_factory)
    consultation_id = await create_consultation_via_adapter(session_factory, appt.appointment_id)
    interpreter_user_id = await make_user_with_role(session_factory, "PATIENT")

    r = await client.post(
        f"/api/v1/provider/consultations/{consultation_id}/participants/invitations",
        json={
            "participantType": "INTERPRETER",
            "identityUserId": str(interpreter_user_id),
            "subjectReferenceId": str(interpreter_user_id),
            "allowedCapabilities": ["AUDIO", "VIDEO"],
            "reason": "Patient requested language interpretation.",
        },
        headers=await _provider_headers(appt),
    )
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    assert data["participantType"] == "INTERPRETER"
    assert data["invitationStatus"] == "INVITED"
    assert set(data["allowedCapabilities"]) == {"AUDIO", "VIDEO"}
    participant_id = data["id"]

    interpreter_token = await token_for(interpreter_user_id, ["PATIENT"], CONSULTATION_PATIENT_PERMISSIONS)
    r2 = await client.post(
        f"/api/v1/consultations/{consultation_id}/participants/{participant_id}/accept",
        headers=auth_header(interpreter_token),
    )
    assert r2.status_code == 200, r2.text
    assert r2.json()["data"]["invitationStatus"] == "ACCEPTED"


async def test_invite_rejects_disallowed_participant_type(client, session_factory):
    appt = await make_confirmed_appointment(session_factory)
    consultation_id = await create_consultation_via_adapter(session_factory, appt.appointment_id)
    other_user_id = await make_user_with_role(session_factory, "PATIENT")

    r = await client.post(
        f"/api/v1/provider/consultations/{consultation_id}/participants/invitations",
        json={
            "participantType": "OBSERVER",
            "identityUserId": str(other_user_id),
            "subjectReferenceId": str(other_user_id),
        },
        headers=await _provider_headers(appt),
    )
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "CONSULTATION_PARTICIPANT_TYPE_NOT_ALLOWED"


async def test_invite_rejects_non_assigned_provider(client, session_factory):
    from tests.conftest import make_bookable_provider

    appt = await make_confirmed_appointment(session_factory)
    consultation_id = await create_consultation_via_adapter(session_factory, appt.appointment_id)
    other_provider = await make_bookable_provider(session_factory)
    other_provider_token = await token_for(
        other_provider.user_id, ["DOCTOR"], CONSULTATION_PROVIDER_PERMISSIONS, mfa_verified=True
    )
    other_user_id = await make_user_with_role(session_factory, "PATIENT")

    r = await client.post(
        f"/api/v1/provider/consultations/{consultation_id}/participants/invitations",
        json={
            "participantType": "INTERPRETER",
            "identityUserId": str(other_user_id),
            "subjectReferenceId": str(other_user_id),
        },
        headers=auth_header(other_provider_token),
    )
    assert r.status_code == 403
    assert r.json()["error"]["code"] == "CONSULTATION_PROVIDER_NOT_AUTHORISED"


async def test_accept_rejects_wrong_user(client, session_factory):
    appt = await make_confirmed_appointment(session_factory)
    consultation_id = await create_consultation_via_adapter(session_factory, appt.appointment_id)
    interpreter_user_id = await make_user_with_role(session_factory, "PATIENT")

    r = await client.post(
        f"/api/v1/provider/consultations/{consultation_id}/participants/invitations",
        json={
            "participantType": "INTERPRETER",
            "identityUserId": str(interpreter_user_id),
            "subjectReferenceId": str(interpreter_user_id),
        },
        headers=await _provider_headers(appt),
    )
    participant_id = r.json()["data"]["id"]

    wrong_user = await make_user_with_role(session_factory, "PATIENT")
    wrong_token = await token_for(wrong_user, ["PATIENT"], CONSULTATION_PATIENT_PERMISSIONS)
    r2 = await client.post(
        f"/api/v1/consultations/{consultation_id}/participants/{participant_id}/accept",
        headers=auth_header(wrong_token),
    )
    assert r2.status_code == 403


async def test_revoke_participant_revokes_access_grants(client, session_factory):
    from app.modules.consultations.domain.models import (
        ConsultationAccessGrant,
        ConsultationCommunicationSession,
    )

    appt = await make_confirmed_appointment(session_factory)
    consultation_id = await create_consultation_via_adapter(session_factory, appt.appointment_id)
    interpreter_user_id = await make_user_with_role(session_factory, "PATIENT")

    r = await client.post(
        f"/api/v1/provider/consultations/{consultation_id}/participants/invitations",
        json={
            "participantType": "INTERPRETER",
            "identityUserId": str(interpreter_user_id),
            "subjectReferenceId": str(interpreter_user_id),
        },
        headers=await _provider_headers(appt),
    )
    participant_id = r.json()["data"]["id"]

    import uuid as _uuid

    async with session_factory() as session:
        comm_session = ConsultationCommunicationSession(
            consultation_id=consultation_id,
            provider_code="MOCK_REALTIME",
            external_session_id=f"mock-{_uuid.uuid4().hex[:8]}",
            status="READY",
        )
        session.add(comm_session)
        await session.flush()
        now = datetime.datetime.now(datetime.UTC)
        session.add(
            ConsultationAccessGrant(
                consultation_id=consultation_id,
                participant_id=_uuid.UUID(participant_id),
                communication_session_id=comm_session.id,
                token_jti_hash="test-hash-interpreter",
                capabilities=["AUDIO"],
                issued_at=now,
                expires_at=now + datetime.timedelta(minutes=15),
            )
        )
        await session.commit()

    r2 = await client.post(
        f"/api/v1/provider/consultations/{consultation_id}/participants/{participant_id}/revoke",
        json={"reason": "No longer needed."},
        headers=await _provider_headers(appt),
    )
    assert r2.status_code == 200, r2.text
    assert r2.json()["data"]["invitationStatus"] == "REVOKED"

    async with session_factory() as session:
        grant = (
            await session.execute(
                select(ConsultationAccessGrant).where(
                    ConsultationAccessGrant.participant_id == _uuid.UUID(participant_id)
                )
            )
        ).scalar_one()
        assert grant.revoked_at is not None


async def test_invite_requires_mfa_verified_session(client, session_factory):
    appt = await make_confirmed_appointment(session_factory)
    consultation_id = await create_consultation_via_adapter(session_factory, appt.appointment_id)
    other_user_id = await make_user_with_role(session_factory, "PATIENT")

    non_mfa_token = await token_for(
        appt.provider_user_id, ["DOCTOR"], CONSULTATION_PROVIDER_PERMISSIONS, mfa_verified=False
    )
    r = await client.post(
        f"/api/v1/provider/consultations/{consultation_id}/participants/invitations",
        json={
            "participantType": "INTERPRETER",
            "identityUserId": str(other_user_id),
            "subjectReferenceId": str(other_user_id),
        },
        headers=auth_header(non_mfa_token),
    )
    assert r.status_code == 401
    assert r.json()["error"]["code"] == "MFA_REQUIRED"
