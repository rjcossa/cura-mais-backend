"""Back-office search/detail/provisioning-retry (spec section 21) —
projection separation (patient/provider/back-office) and 404-concealment
for the operational endpoints added on top of the existing forced-
termination endpoint.
"""

from __future__ import annotations

from tests.conftest import (
    CONSULTATION_BACKOFFICE_APPROVER_PERMISSIONS,
    CONSULTATION_BACKOFFICE_PERMISSIONS,
    CONSULTATION_PATIENT_PERMISSIONS,
    auth_header,
    create_consultation_via_adapter,
    make_confirmed_appointment,
    make_user_with_role,
    token_for,
)


async def _reviewer_headers(session_factory) -> dict:
    user_id = await make_user_with_role(session_factory, "BACK_OFFICE_REVIEWER")
    token = await token_for(user_id, ["BACK_OFFICE_REVIEWER"], CONSULTATION_BACKOFFICE_PERMISSIONS)
    return auth_header(token)


async def _approver_headers(session_factory) -> dict:
    user_id = await make_user_with_role(session_factory, "BACK_OFFICE_APPROVER")
    token = await token_for(user_id, ["BACK_OFFICE_APPROVER"], CONSULTATION_BACKOFFICE_APPROVER_PERMISSIONS)
    return auth_header(token)


async def _patient_headers(appt) -> dict:
    token = await token_for(appt.patient_user_id, ["PATIENT"], CONSULTATION_PATIENT_PERMISSIONS)
    return auth_header(token)


async def test_search_finds_by_consultation_number_and_masks_patient_id(client, session_factory):
    appt = await make_confirmed_appointment(session_factory)
    consultation_id = await create_consultation_via_adapter(session_factory, appt.appointment_id)

    from app.modules.consultations.domain.models import Consultation

    async with session_factory() as session:
        consultation = await session.get(Consultation, consultation_id)
        consultation_number = consultation.consultation_number
        patient_id = str(consultation.patient_id)

    r = await client.get(
        f"/api/v1/back-office/consultations?consultationNumber={consultation_number}",
        headers=await _reviewer_headers(session_factory),
    )
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    assert data["totalElements"] == 1
    row = data["content"][0]
    assert row["id"] == str(consultation_id)
    assert row["patientIdMasked"] != patient_id
    assert row["patientIdMasked"] == f"{patient_id[:8]}…"
    assert "note" not in row
    assert "diagnoses" not in row


async def test_search_filters_by_provider_id(client, session_factory):
    appt = await make_confirmed_appointment(session_factory)
    consultation_id = await create_consultation_via_adapter(session_factory, appt.appointment_id)
    other_appt = await make_confirmed_appointment(session_factory)
    await create_consultation_via_adapter(session_factory, other_appt.appointment_id)

    r = await client.get(
        f"/api/v1/back-office/consultations?providerId={appt.provider_id}",
        headers=await _reviewer_headers(session_factory),
    )
    assert r.status_code == 200, r.text
    ids = [row["id"] for row in r.json()["data"]["content"]]
    assert str(consultation_id) in ids
    assert all(row["providerId"] == str(appt.provider_id) for row in r.json()["data"]["content"])


async def test_search_rejects_without_permission(client, session_factory):
    appt = await make_confirmed_appointment(session_factory)
    await create_consultation_via_adapter(session_factory, appt.appointment_id)

    r = await client.get("/api/v1/back-office/consultations", headers=await _patient_headers(appt))
    assert r.status_code == 403


async def test_operational_detail_includes_status_history_and_conceals_clinical_content(client, session_factory):
    appt = await make_confirmed_appointment(session_factory)
    consultation_id = await create_consultation_via_adapter(session_factory, appt.appointment_id)

    r = await client.get(
        f"/api/v1/back-office/consultations/{consultation_id}", headers=await _reviewer_headers(session_factory)
    )
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    assert data["id"] == str(consultation_id)
    assert isinstance(data["statusHistory"], list)
    assert isinstance(data["incidents"], list)
    assert "note" not in data
    assert "messages" not in data
    assert "attachments" not in data


async def test_operational_detail_rejects_without_permission(client, session_factory):
    appt = await make_confirmed_appointment(session_factory)
    consultation_id = await create_consultation_via_adapter(session_factory, appt.appointment_id)

    r = await client.get(f"/api/v1/back-office/consultations/{consultation_id}", headers=await _patient_headers(appt))
    assert r.status_code == 403


async def test_operational_detail_404_for_unknown_consultation(client, session_factory):
    import uuid

    r = await client.get(
        f"/api/v1/back-office/consultations/{uuid.uuid4()}", headers=await _reviewer_headers(session_factory)
    )
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "CONSULTATION_NOT_FOUND"


async def test_provisioning_retry_requires_approver_permission(client, session_factory):
    appt = await make_confirmed_appointment(session_factory)
    consultation_id = await create_consultation_via_adapter(session_factory, appt.appointment_id)

    r = await client.post(
        f"/api/v1/back-office/consultations/{consultation_id}/provisioning/retry",
        headers=await _reviewer_headers(session_factory),
    )
    assert r.status_code == 403


async def test_provisioning_retry_is_idempotent(client, session_factory):
    appt = await make_confirmed_appointment(session_factory)
    consultation_id = await create_consultation_via_adapter(session_factory, appt.appointment_id)
    headers = await _approver_headers(session_factory)

    r1 = await client.post(f"/api/v1/back-office/consultations/{consultation_id}/provisioning/retry", headers=headers)
    assert r1.status_code == 200, r1.text
    assert r1.json()["data"]["provisioningStatus"] == "READY"

    r2 = await client.post(f"/api/v1/back-office/consultations/{consultation_id}/provisioning/retry", headers=headers)
    assert r2.status_code == 200, r2.text
    assert r2.json()["data"]["provisioningStatus"] == "READY"

    from sqlalchemy import select

    from app.modules.consultations.domain.models import ConsultationCommunicationSession

    async with session_factory() as session:
        sessions = (
            (
                await session.execute(
                    select(ConsultationCommunicationSession).where(
                        ConsultationCommunicationSession.consultation_id == consultation_id
                    )
                )
            )
            .scalars()
            .all()
        )
        assert len(sessions) == 1
