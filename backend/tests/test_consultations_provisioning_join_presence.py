"""Provisioning, join-access, connection-check, and presence/waiting-room
(spec sections 11, 12, 13)."""

from __future__ import annotations

import datetime

from sqlalchemy import select

from tests.conftest import (
    CONSULTATION_PATIENT_PERMISSIONS,
    CONSULTATION_PROVIDER_PERMISSIONS,
    INTERNAL_SERVICE_HEADERS,
    auth_header,
    create_consultation_via_adapter,
    make_confirmed_appointment,
    provision_consultation,
    token_for,
)


async def _patient_headers(appt) -> dict:
    token = await token_for(appt.patient_user_id, ["PATIENT"], CONSULTATION_PATIENT_PERMISSIONS)
    return auth_header(token)


async def _provider_headers(appt) -> dict:
    token = await token_for(appt.provider_user_id, ["DOCTOR"], CONSULTATION_PROVIDER_PERMISSIONS)
    return auth_header(token)


async def _satisfy_consent(session_factory, consultation_id) -> None:
    from app.modules.consultations.domain.models import Consultation

    async with session_factory() as session:
        consultation = await session.get(Consultation, consultation_id)
        consultation.consent_state = "SATISFIED"
        await session.commit()


async def test_provisioning_creates_ready_communication_session(session_factory):
    from app.modules.consultations.domain.models import Consultation, ConsultationCommunicationSession

    appt = await make_confirmed_appointment(session_factory, delivery_mode="VIDEO")
    consultation_id = await create_consultation_via_adapter(session_factory, appt.appointment_id)
    await provision_consultation(session_factory, consultation_id)

    async with session_factory() as session:
        consultation = await session.get(Consultation, consultation_id)
        assert consultation.status == "READY"
        assert consultation.provisioning_status == "READY"
        assert consultation.current_communication_session_id is not None

        comm_session = await session.get(
            ConsultationCommunicationSession, consultation.current_communication_session_id
        )
        assert comm_session.status == "READY"
        assert comm_session.provider_code == "MOCK_REALTIME"


async def test_provisioning_is_noop_for_in_person(session_factory):
    from app.modules.consultations.domain.models import Consultation

    appt = await make_confirmed_appointment(session_factory, delivery_mode="IN_PERSON")
    consultation_id = await create_consultation_via_adapter(session_factory, appt.appointment_id)
    await provision_consultation(session_factory, consultation_id)

    async with session_factory() as session:
        consultation = await session.get(Consultation, consultation_id)
        assert consultation.provisioning_status == "NOT_REQUIRED"
        assert consultation.status == "SCHEDULED"
        assert consultation.current_communication_session_id is None


async def test_provisioning_scan_only_picks_consultations_within_lead_window(session_factory):
    from app.core.config import get_settings
    from app.modules.consultations.application.provisioning_service import ProvisioningService
    from app.modules.consultations.domain.models import Consultation
    from app.modules.consultations.infrastructure.realtime_adapter import get_realtime_adapter
    from app.modules.consultations.infrastructure.repositories import (
        SqlAlchemyCommunicationSessionRepository,
        SqlAlchemyConsultationRepository,
        SqlAlchemyOutboxRepository,
        SqlAlchemyStatusHistoryRepository,
    )

    now = datetime.datetime.now(datetime.UTC)
    near_appt = await make_confirmed_appointment(session_factory, start_at=now + datetime.timedelta(minutes=10))
    far_appt = await make_confirmed_appointment(session_factory, start_at=now + datetime.timedelta(days=5))
    near_id = await create_consultation_via_adapter(session_factory, near_appt.appointment_id)
    far_id = await create_consultation_via_adapter(session_factory, far_appt.appointment_id)

    async with session_factory() as session:
        service = ProvisioningService(
            SqlAlchemyConsultationRepository(session),
            SqlAlchemyCommunicationSessionRepository(session),
            SqlAlchemyStatusHistoryRepository(session),
            SqlAlchemyOutboxRepository(session),
            get_realtime_adapter(),
            get_settings(),
        )
        count = await service.scan_and_provision(now=now)
        await session.commit()
    assert count == 1

    async with session_factory() as session:
        near = await session.get(Consultation, near_id)
        far = await session.get(Consultation, far_id)
        assert near.provisioning_status == "READY"
        assert far.provisioning_status == "NOT_REQUESTED"


async def test_join_access_issues_token_when_ready_and_consented(client, session_factory):
    now = datetime.datetime.now(datetime.UTC)
    appt = await make_confirmed_appointment(
        session_factory, delivery_mode="VIDEO", start_at=now + datetime.timedelta(minutes=5)
    )
    consultation_id = await create_consultation_via_adapter(session_factory, appt.appointment_id)
    await provision_consultation(session_factory, consultation_id)
    await _satisfy_consent(session_factory, consultation_id)

    r = await client.post(
        f"/api/v1/consultations/{consultation_id}/join-access",
        json={"requestedCapabilities": ["AUDIO", "VIDEO", "CHAT"]},
        headers=await _patient_headers(appt),
    )
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    assert data["joinToken"]
    assert set(data["capabilities"]) == {"AUDIO", "VIDEO", "CHAT"}
    assert data["waitingRoom"] is True

    from app.modules.consultations.domain.models import ConsultationAccessGrant

    async with session_factory() as session:
        grant = (
            await session.execute(
                select(ConsultationAccessGrant).where(ConsultationAccessGrant.consultation_id == consultation_id)
            )
        ).scalar_one()
        assert grant.token_jti_hash != data["joinToken"]


async def test_join_access_caps_capabilities_to_delivery_mode(client, session_factory):
    now = datetime.datetime.now(datetime.UTC)
    appt = await make_confirmed_appointment(
        session_factory, delivery_mode="SECURE_CHAT", start_at=now + datetime.timedelta(minutes=5)
    )
    consultation_id = await create_consultation_via_adapter(session_factory, appt.appointment_id)
    await provision_consultation(session_factory, consultation_id)
    await _satisfy_consent(session_factory, consultation_id)

    r = await client.post(
        f"/api/v1/consultations/{consultation_id}/join-access",
        json={"requestedCapabilities": ["AUDIO", "VIDEO", "CHAT"]},
        headers=await _patient_headers(appt),
    )
    assert r.status_code == 200, r.text
    assert r.json()["data"]["capabilities"] == ["CHAT"]


async def test_join_access_rejected_before_join_window_opens(client, session_factory):
    now = datetime.datetime.now(datetime.UTC)
    appt = await make_confirmed_appointment(session_factory, start_at=now + datetime.timedelta(days=3))
    consultation_id = await create_consultation_via_adapter(session_factory, appt.appointment_id)
    await _satisfy_consent(session_factory, consultation_id)

    r = await client.post(
        f"/api/v1/consultations/{consultation_id}/join-access", json={}, headers=await _patient_headers(appt)
    )
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "CONSULTATION_JOIN_WINDOW_NOT_OPEN"


async def test_join_access_requires_consent(client, session_factory):
    now = datetime.datetime.now(datetime.UTC)
    appt = await make_confirmed_appointment(session_factory, start_at=now + datetime.timedelta(minutes=5))
    consultation_id = await create_consultation_via_adapter(session_factory, appt.appointment_id)
    await provision_consultation(session_factory, consultation_id)

    r = await client.post(
        f"/api/v1/consultations/{consultation_id}/join-access", json={}, headers=await _patient_headers(appt)
    )
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "CONSULTATION_CONSENT_REQUIRED"


async def test_join_access_rejects_in_person_delivery(client, session_factory):
    appt = await make_confirmed_appointment(session_factory, delivery_mode="IN_PERSON")
    consultation_id = await create_consultation_via_adapter(session_factory, appt.appointment_id)
    await _satisfy_consent(session_factory, consultation_id)

    r = await client.post(
        f"/api/v1/consultations/{consultation_id}/join-access", json={}, headers=await _patient_headers(appt)
    )
    assert r.status_code == 409


async def test_join_access_rejects_unrelated_user(client, session_factory):
    from tests.conftest import make_user_with_role

    appt = await make_confirmed_appointment(session_factory)
    consultation_id = await create_consultation_via_adapter(session_factory, appt.appointment_id)
    await provision_consultation(session_factory, consultation_id)
    await _satisfy_consent(session_factory, consultation_id)

    other = await make_user_with_role(session_factory, "PATIENT")
    token = await token_for(other, ["PATIENT"], CONSULTATION_PATIENT_PERMISSIONS)

    r = await client.post(f"/api/v1/consultations/{consultation_id}/join-access", json={}, headers=auth_header(token))
    assert r.status_code == 403
    assert r.json()["error"]["code"] == "CONSULTATION_PARTICIPANT_NOT_AUTHORISED"


async def test_connection_check_bounded_results(client, session_factory):
    appt = await make_confirmed_appointment(session_factory)
    consultation_id = await create_consultation_via_adapter(session_factory, appt.appointment_id)
    headers = await _patient_headers(appt)

    r_pass = await client.post(f"/api/v1/consultations/{consultation_id}/connection-checks", json={}, headers=headers)
    assert r_pass.status_code == 200
    assert r_pass.json()["data"]["result"] == "PASS"

    r_warn = await client.post(
        f"/api/v1/consultations/{consultation_id}/connection-checks", json={"cameraOk": False}, headers=headers
    )
    assert r_warn.json()["data"]["result"] == "WARN"

    r_fail = await client.post(
        f"/api/v1/consultations/{consultation_id}/connection-checks", json={"networkReachable": False}, headers=headers
    )
    assert r_fail.json()["data"]["result"] == "FAIL"


async def _get_patient_participant_id(session_factory, consultation_id):
    from app.modules.consultations.domain.models import ConsultationParticipant

    async with session_factory() as session:
        participant = (
            await session.execute(
                select(ConsultationParticipant).where(
                    ConsultationParticipant.consultation_id == consultation_id,
                    ConsultationParticipant.participant_type == "PATIENT",
                )
            )
        ).scalar_one()
        return participant.id


async def test_presence_joined_moves_consultation_to_waiting_room(client, session_factory):
    appt = await make_confirmed_appointment(session_factory)
    consultation_id = await create_consultation_via_adapter(session_factory, appt.appointment_id)
    await provision_consultation(session_factory, consultation_id)
    participant_id = await _get_patient_participant_id(session_factory, consultation_id)

    r = await client.post(
        f"/api/v1/consultations/{consultation_id}/presence/joined",
        json={
            "participantId": str(participant_id),
            "providerEventId": "evt-1",
            "occurredAt": datetime.datetime.now(datetime.UTC).isoformat(),
            "connection": {"deviceClass": "MOBILE", "quality": "GOOD"},
        },
        headers=INTERNAL_SERVICE_HEADERS,
    )
    assert r.status_code == 200, r.text

    from app.modules.consultations.domain.models import (
        Consultation,
        ConsultationParticipant,
        ConsultationPresenceSession,
    )

    async with session_factory() as session:
        consultation = await session.get(Consultation, consultation_id)
        assert consultation.status == "WAITING_ROOM"
        participant = await session.get(ConsultationParticipant, participant_id)
        assert participant.attendance_status == "IN_WAITING_ROOM"
        presence_rows = (
            (
                await session.execute(
                    select(ConsultationPresenceSession).where(
                        ConsultationPresenceSession.participant_id == participant_id
                    )
                )
            )
            .scalars()
            .all()
        )
        assert len(presence_rows) == 1
        assert presence_rows[0].connection_quality == "GOOD"


async def test_presence_joined_duplicate_event_is_idempotent(client, session_factory):
    appt = await make_confirmed_appointment(session_factory)
    consultation_id = await create_consultation_via_adapter(session_factory, appt.appointment_id)
    await provision_consultation(session_factory, consultation_id)
    participant_id = await _get_patient_participant_id(session_factory, consultation_id)

    payload = {
        "participantId": str(participant_id),
        "providerEventId": "evt-dup",
        "occurredAt": datetime.datetime.now(datetime.UTC).isoformat(),
    }
    r1 = await client.post(
        f"/api/v1/consultations/{consultation_id}/presence/joined", json=payload, headers=INTERNAL_SERVICE_HEADERS
    )
    r2 = await client.post(
        f"/api/v1/consultations/{consultation_id}/presence/joined", json=payload, headers=INTERNAL_SERVICE_HEADERS
    )
    assert r1.status_code == 200
    assert r2.status_code == 200

    from app.modules.consultations.domain.models import ConsultationPresenceSession

    async with session_factory() as session:
        rows = (
            (
                await session.execute(
                    select(ConsultationPresenceSession).where(
                        ConsultationPresenceSession.participant_id == participant_id
                    )
                )
            )
            .scalars()
            .all()
        )
        assert len(rows) == 1


async def test_presence_left_closes_open_session(client, session_factory):
    appt = await make_confirmed_appointment(session_factory)
    consultation_id = await create_consultation_via_adapter(session_factory, appt.appointment_id)
    await provision_consultation(session_factory, consultation_id)
    participant_id = await _get_patient_participant_id(session_factory, consultation_id)

    joined_at = datetime.datetime.now(datetime.UTC)
    await client.post(
        f"/api/v1/consultations/{consultation_id}/presence/joined",
        json={"participantId": str(participant_id), "occurredAt": joined_at.isoformat()},
        headers=INTERNAL_SERVICE_HEADERS,
    )
    left_at = joined_at + datetime.timedelta(minutes=5)
    r = await client.post(
        f"/api/v1/consultations/{consultation_id}/presence/left",
        json={
            "participantId": str(participant_id),
            "occurredAt": left_at.isoformat(),
            "terminationReason": "CLIENT_LEFT",
        },
        headers=INTERNAL_SERVICE_HEADERS,
    )
    assert r.status_code == 200, r.text

    from app.modules.consultations.domain.models import ConsultationParticipant, ConsultationPresenceSession

    async with session_factory() as session:
        participant = await session.get(ConsultationParticipant, participant_id)
        assert participant.attendance_status == "LEFT"
        presence = (
            await session.execute(
                select(ConsultationPresenceSession).where(ConsultationPresenceSession.participant_id == participant_id)
            )
        ).scalar_one()
        assert presence.left_at is not None
        assert presence.termination_reason == "CLIENT_LEFT"


async def test_presence_requires_internal_service_token(client, session_factory):
    appt = await make_confirmed_appointment(session_factory)
    consultation_id = await create_consultation_via_adapter(session_factory, appt.appointment_id)
    await provision_consultation(session_factory, consultation_id)
    participant_id = await _get_patient_participant_id(session_factory, consultation_id)

    r = await client.post(
        f"/api/v1/consultations/{consultation_id}/presence/joined",
        json={"participantId": str(participant_id), "occurredAt": datetime.datetime.now(datetime.UTC).isoformat()},
    )
    assert r.status_code == 401
