"""Prescription/referral/emergency orchestration (spec section 19)."""

from __future__ import annotations

from app.modules.consultations.domain.models import Consultation
from tests.conftest import (
    CONSULTATION_PROVIDER_PERMISSIONS,
    auth_header,
    create_consultation_via_adapter,
    make_confirmed_appointment,
    token_for,
)


async def _provider_headers(appt, *, role: str = "DOCTOR") -> dict:
    token = await token_for(appt.provider_user_id, [role], CONSULTATION_PROVIDER_PERMISSIONS)
    return auth_header(token)


async def _mark_in_progress(session_factory, consultation_id) -> None:
    """Prescription requests now go through the real Prescriptions adapter
    (`ConsultationPrescriptionAdapter`), which validates encounter
    eligibility via `PRESCRIPTION_ENCOUNTER_NOT_ELIGIBLE` the same way a
    prescriber's own direct draft-creation call would — a `SCHEDULED`
    consultation (`create_consultation_via_adapter`'s default) is not yet
    eligible. Advancing straight to `IN_PROGRESS` here is a test-only
    shortcut standing in for the full `LifecycleService.start` flow, which
    isn't this test's concern.
    """
    from app.modules.consultations.domain.models import Consultation

    async with session_factory() as session:
        consultation = await session.get(Consultation, consultation_id)
        consultation.status = "IN_PROGRESS"
        await session.commit()


async def test_prescription_request_by_doctor_succeeds(client, session_factory):
    appt = await make_confirmed_appointment(session_factory, provider_type="DOCTOR")
    consultation_id = await create_consultation_via_adapter(session_factory, appt.appointment_id)
    await _mark_in_progress(session_factory, consultation_id)

    r = await client.post(
        f"/api/v1/provider/consultations/{consultation_id}/prescription-requests",
        json={
            "medicationLines": [
                {"medicationName": "Amoxicillin", "dosage": "500mg", "frequency": "TID", "duration": "7 days"}
            ],
            "clinicalJustification": "Bacterial infection.",
        },
        headers=await _provider_headers(appt),
    )
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    assert data["status"] == "DRAFT"
    assert data["prescriptionId"]


async def test_prescription_request_by_nutritionist_rejected(client, session_factory):
    appt = await make_confirmed_appointment(session_factory, provider_type="NUTRITIONIST", delivery_mode="AUDIO")
    consultation_id = await create_consultation_via_adapter(session_factory, appt.appointment_id)

    r = await client.post(
        f"/api/v1/provider/consultations/{consultation_id}/prescription-requests",
        json={"medicationLines": [{"medicationName": "Amoxicillin"}]},
        headers=await _provider_headers(appt, role="NUTRITIONIST"),
    )
    assert r.status_code == 403, r.text
    assert r.json()["error"]["code"] == "CONSULTATION_PROVIDER_NOT_AUTHORISED"


async def test_prescription_request_idempotent_by_key(client, session_factory):
    appt = await make_confirmed_appointment(session_factory)
    consultation_id = await create_consultation_via_adapter(session_factory, appt.appointment_id)
    await _mark_in_progress(session_factory, consultation_id)
    headers = {**(await _provider_headers(appt)), "Idempotency-Key": "presc-key-1"}
    payload = {"medicationLines": [{"medicationName": "Ibuprofen"}]}

    r1 = await client.post(
        f"/api/v1/provider/consultations/{consultation_id}/prescription-requests", json=payload, headers=headers
    )
    r2 = await client.post(
        f"/api/v1/provider/consultations/{consultation_id}/prescription-requests", json=payload, headers=headers
    )
    assert r1.json()["data"]["prescriptionId"] == r2.json()["data"]["prescriptionId"]


async def test_referral_request_succeeds(client, session_factory):
    appt = await make_confirmed_appointment(session_factory)
    consultation_id = await create_consultation_via_adapter(session_factory, appt.appointment_id)

    r = await client.post(
        f"/api/v1/provider/consultations/{consultation_id}/referral-requests",
        json={"targetSpeciality": "CARDIOLOGY", "urgency": "URGENT", "reason": "Suspected arrhythmia."},
        headers=await _provider_headers(appt),
    )
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    assert data["referralId"]
    assert data["status"] == "PENDING"


async def test_emergency_escalation_creates_incident_and_flags_consultation(client, session_factory):
    appt = await make_confirmed_appointment(session_factory)
    consultation_id = await create_consultation_via_adapter(session_factory, appt.appointment_id)

    r = await client.post(
        f"/api/v1/provider/consultations/{consultation_id}/emergency-escalations",
        json={
            "reasonCode": "RESPIRATORY_DISTRESS",
            "severity": "CRITICAL",
            "patientAdvisedToContactEmergencyServices": True,
            "comments": "Patient advised to seek immediate in-person emergency care.",
        },
        headers=await _provider_headers(appt),
    )
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    assert data["category"] == "EMERGENCY_ESCALATION"
    assert data["severity"] == "CRITICAL"

    async with session_factory() as session:
        consultation = await session.get(Consultation, consultation_id)
        assert consultation.emergency_escalation is True


async def test_orchestration_rejects_unassigned_provider(client, session_factory):
    appt = await make_confirmed_appointment(session_factory)
    consultation_id = await create_consultation_via_adapter(session_factory, appt.appointment_id)
    other_appt = await make_confirmed_appointment(session_factory)

    r = await client.post(
        f"/api/v1/provider/consultations/{consultation_id}/referral-requests",
        json={"reason": "Not my patient."},
        headers=await _provider_headers(other_appt),
    )
    assert r.status_code == 403
    assert r.json()["error"]["code"] == "CONSULTATION_PROVIDER_NOT_AUTHORISED"
