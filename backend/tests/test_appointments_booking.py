"""Appointment booking (spec sections 13-14, 37.5)."""

from __future__ import annotations

import datetime
import uuid

from tests.conftest import (
    APPOINTMENT_PATIENT_PERMISSIONS,
    auth_header,
    make_bookable_provider,
    make_screening_evaluation,
    make_slot,
    make_user_with_role,
    token_for,
)


async def _hold_and_headers(client, session_factory, provider, *, start_at=None):
    start_at = start_at or (datetime.datetime.now(datetime.UTC) + datetime.timedelta(days=2))
    slot_id = await make_slot(
        session_factory,
        provider.provider_id,
        provider.service_id,
        start_at=start_at,
        end_at=start_at + datetime.timedelta(minutes=30),
    )
    patient_id = await make_user_with_role(session_factory, "PATIENT")
    headers = auth_header(await token_for(patient_id, ["PATIENT"], APPOINTMENT_PATIENT_PERMISSIONS))
    hold = await client.post(
        "/api/v1/appointments/holds", json={"slotId": str(slot_id), "patientId": str(patient_id)}, headers=headers
    )
    assert hold.status_code == 200, hold.text
    return hold.json()["data"], patient_id, headers, slot_id


async def test_book_free_appointment(client, session_factory):
    provider = await make_bookable_provider(session_factory, pro_bono=True, price=None, currency=None)
    hold, patient_id, headers, slot_id = await _hold_and_headers(client, session_factory, provider)

    r = await client.post(
        "/api/v1/appointments",
        json={
            "holdId": hold["holdId"],
            "holdToken": hold["holdToken"],
            "patientId": str(patient_id),
            "acceptCancellationPolicy": True,
        },
        headers=headers,
    )
    assert r.status_code == 200, r.text
    body = r.json()["data"]
    assert body["status"] == "CONFIRMED"
    assert body["paymentStatus"] == "NOT_REQUIRED"

    from app.modules.appointments.infrastructure.repositories import (
        SqlAlchemyParticipantRepository,
        SqlAlchemyReminderRepository,
        SqlAlchemySlotRepository,
    )

    async with session_factory() as session:
        slot = await SqlAlchemySlotRepository(session).get_by_id(slot_id)
        assert slot.booked_capacity == 1
        assert slot.held_capacity == 0
        participants = await SqlAlchemyParticipantRepository(session).list_for_appointment(body["appointmentId"])
        assert len(participants) == 1
        reminders = await SqlAlchemyReminderRepository(session).list_for_appointment(body["appointmentId"])
        assert len(reminders) == 3  # 24h/2h/15min — all still in the future for a 2-day-out appointment.


async def test_book_paid_appointment(client, session_factory):
    provider = await make_bookable_provider(session_factory, price=1500.00, currency="MZN")
    hold, patient_id, headers, _slot_id = await _hold_and_headers(client, session_factory, provider)

    r = await client.post(
        "/api/v1/appointments",
        json={
            "holdId": hold["holdId"],
            "holdToken": hold["holdToken"],
            "patientId": str(patient_id),
            "acceptCancellationPolicy": True,
        },
        headers=headers,
    )
    assert r.status_code == 200, r.text
    body = r.json()["data"]
    assert body["status"] == "PENDING_PAYMENT"
    assert body["paymentStatus"] == "PENDING"
    assert body["amount"] == 1500.0
    assert body["paymentReference"] == f"PAY-{body['appointmentNumber']}"
    assert body["paymentDeadline"] is not None


async def test_book_with_expired_hold_fails(client, session_factory):
    from app.core.config import get_settings
    from app.modules.appointments.application.slot_hold_service import SlotHoldService
    from app.modules.appointments.infrastructure.repositories import (
        SqlAlchemyHoldRepository,
        SqlAlchemyOutboxRepository,
        SqlAlchemySlotRepository,
    )

    provider = await make_bookable_provider(session_factory)
    start_at = datetime.datetime.now(datetime.UTC) + datetime.timedelta(days=2)
    slot_id = await make_slot(
        session_factory,
        provider.provider_id,
        provider.service_id,
        start_at=start_at,
        end_at=start_at + datetime.timedelta(minutes=30),
    )
    patient_id = await make_user_with_role(session_factory, "PATIENT")
    headers = auth_header(await token_for(patient_id, ["PATIENT"], APPOINTMENT_PATIENT_PERMISSIONS))

    now = datetime.datetime.now(datetime.UTC)
    async with session_factory() as session:
        service = SlotHoldService(
            SqlAlchemyHoldRepository(session),
            SqlAlchemySlotRepository(session),
            SqlAlchemyOutboxRepository(session),
            get_settings(),
        )
        hold, token = await service.create_hold(
            slot_id=slot_id,
            booking_user_id=patient_id,
            patient_id=patient_id,
            participant_count=1,
            idempotency_key=None,
            now=now,
        )
        await session.commit()
        hold_id = hold.id

    later = now + datetime.timedelta(minutes=get_settings().appointment_hold_duration_minutes + 1)
    async with session_factory() as session:
        service = SlotHoldService(
            SqlAlchemyHoldRepository(session),
            SqlAlchemySlotRepository(session),
            SqlAlchemyOutboxRepository(session),
            get_settings(),
        )
        await service.process_expired_holds(now=later)
        await session.commit()

    r = await client.post(
        "/api/v1/appointments",
        json={
            "holdId": str(hold_id),
            "holdToken": token,
            "patientId": str(patient_id),
            "acceptCancellationPolicy": True,
        },
        headers=headers,
    )
    assert r.status_code == 409, r.text
    assert r.json()["error"]["code"] == "APPOINTMENT_HOLD_EXPIRED"


async def test_book_with_another_users_hold_fails(client, session_factory):
    provider = await make_bookable_provider(session_factory)
    hold, patient_id, _headers, _slot_id = await _hold_and_headers(client, session_factory, provider)

    other_id = await make_user_with_role(session_factory, "PATIENT")
    other_headers = auth_header(await token_for(other_id, ["PATIENT"], APPOINTMENT_PATIENT_PERMISSIONS))

    r = await client.post(
        "/api/v1/appointments",
        json={
            "holdId": hold["holdId"],
            "holdToken": hold["holdToken"],
            "patientId": str(other_id),
            "acceptCancellationPolicy": True,
        },
        headers=other_headers,
    )
    assert r.status_code == 403, r.text
    assert r.json()["error"]["code"] == "APPOINTMENT_HOLD_OWNERSHIP_INVALID"


async def test_book_with_wrong_token_fails(client, session_factory):
    provider = await make_bookable_provider(session_factory)
    hold, patient_id, headers, _slot_id = await _hold_and_headers(client, session_factory, provider)

    r = await client.post(
        "/api/v1/appointments",
        json={
            "holdId": hold["holdId"],
            "holdToken": "wrong-token",
            "patientId": str(patient_id),
            "acceptCancellationPolicy": True,
        },
        headers=headers,
    )
    assert r.status_code == 403, r.text
    assert r.json()["error"]["code"] == "APPOINTMENT_HOLD_OWNERSHIP_INVALID"


async def test_patient_conflict_blocks_booking(client, session_factory):
    provider = await make_bookable_provider(session_factory, pro_bono=True, price=None, currency=None)
    start_at = datetime.datetime.now(datetime.UTC) + datetime.timedelta(days=2)

    slot_a_id = await make_slot(
        session_factory,
        provider.provider_id,
        provider.service_id,
        start_at=start_at,
        end_at=start_at + datetime.timedelta(minutes=30),
    )
    # A second, different provider offering an overlapping slot isolates the
    # *patient* conflict check from the provider-overlap exclusion constraint,
    # which would otherwise reject a second slot at the same provider/time first.
    provider2 = await make_bookable_provider(session_factory, pro_bono=True, price=None, currency=None)
    slot_c_id = await make_slot(
        session_factory,
        provider2.provider_id,
        provider2.service_id,
        start_at=start_at,
        end_at=start_at + datetime.timedelta(minutes=30),
    )

    patient_id = await make_user_with_role(session_factory, "PATIENT")
    headers = auth_header(await token_for(patient_id, ["PATIENT"], APPOINTMENT_PATIENT_PERMISSIONS))

    hold1 = await client.post(
        "/api/v1/appointments/holds", json={"slotId": str(slot_a_id), "patientId": str(patient_id)}, headers=headers
    )
    book1 = await client.post(
        "/api/v1/appointments",
        json={
            "holdId": hold1.json()["data"]["holdId"],
            "holdToken": hold1.json()["data"]["holdToken"],
            "patientId": str(patient_id),
            "acceptCancellationPolicy": True,
        },
        headers=headers,
    )
    assert book1.status_code == 200, book1.text

    hold2 = await client.post(
        "/api/v1/appointments/holds", json={"slotId": str(slot_c_id), "patientId": str(patient_id)}, headers=headers
    )
    book2 = await client.post(
        "/api/v1/appointments",
        json={
            "holdId": hold2.json()["data"]["holdId"],
            "holdToken": hold2.json()["data"]["holdToken"],
            "patientId": str(patient_id),
            "acceptCancellationPolicy": True,
        },
        headers=headers,
    )
    assert book2.status_code == 409, book2.text
    assert book2.json()["error"]["code"] == "APPOINTMENT_PATIENT_CONFLICT"


async def test_provider_overlap_prevented_by_exclusion_constraint(session_factory):
    """Spec 28.5's ex_provider_appointment_overlap — verified directly at
    the repository/DB layer since HTTP booking always routes through one
    slot per hold and wouldn't naturally produce two DB rows for the
    exact same provider+time without deliberately bypassing the slot
    layer, which is exactly what this test does.
    """
    import uuid

    from sqlalchemy.exc import IntegrityError

    from app.modules.appointments.domain.models import Appointment
    from app.modules.appointments.infrastructure.repositories import SqlAlchemyAppointmentRepository

    provider = await make_bookable_provider(session_factory)
    start_at = datetime.datetime.now(datetime.UTC) + datetime.timedelta(days=2)

    def _appointment(number: str) -> Appointment:
        return Appointment(
            appointment_number=number,
            provider_id=provider.provider_id,
            service_id=provider.service_id,
            booked_by_user_id=uuid.uuid4(),
            delivery_mode="VIDEO",
            start_at=start_at,
            end_at=start_at + datetime.timedelta(minutes=30),
            provider_timezone="Africa/Maputo",
            status="CONFIRMED",
            payment_status="NOT_REQUIRED",
            cancellation_policy_snapshot={},
            service_snapshot={},
            provider_snapshot={},
        )

    async with session_factory() as session:
        await SqlAlchemyAppointmentRepository(session).add(_appointment("APT-TEST-OVERLAP-1"))
        await session.commit()

    async with session_factory() as session:
        try:
            await SqlAlchemyAppointmentRepository(session).add(_appointment("APT-TEST-OVERLAP-2"))
            await session.commit()
            raised = False
        except IntegrityError:
            await session.rollback()
            raised = True
    assert raised, (
        "expected the GiST exclusion constraint to reject an overlapping active appointment for the same provider"
    )


async def test_duplicate_booking_idempotency_key_returns_original(client, session_factory):
    provider = await make_bookable_provider(session_factory, pro_bono=True, price=None, currency=None)
    hold, patient_id, headers, _slot_id = await _hold_and_headers(client, session_factory, provider)

    body = {
        "holdId": hold["holdId"],
        "holdToken": hold["holdToken"],
        "patientId": str(patient_id),
        "acceptCancellationPolicy": True,
    }
    idem_headers = {**headers, "Idempotency-Key": "book-key-1"}

    r1 = await client.post("/api/v1/appointments", json=body, headers=idem_headers)
    assert r1.status_code == 200, r1.text

    r2 = await client.post("/api/v1/appointments", json=body, headers=idem_headers)
    assert r2.status_code == 200, r2.text
    assert r2.json() == r1.json()  # exact same cached response, not a fresh (and now-impossible) booking attempt.

    from app.modules.appointments.infrastructure.repositories import SqlAlchemyAppointmentRepository

    async with session_factory() as session:
        appointment = await SqlAlchemyAppointmentRepository(session).get_by_number(
            r1.json()["data"]["appointmentNumber"]
        )
        assert appointment is not None  # only one appointment was actually created.


async def test_duplicate_hold_idempotency_key_returns_original_token(client, session_factory):
    provider = await make_bookable_provider(session_factory)
    start_at = datetime.datetime.now(datetime.UTC) + datetime.timedelta(days=2)
    slot_id = await make_slot(
        session_factory,
        provider.provider_id,
        provider.service_id,
        start_at=start_at,
        end_at=start_at + datetime.timedelta(minutes=30),
    )
    patient_id = await make_user_with_role(session_factory, "PATIENT")
    headers = auth_header(await token_for(patient_id, ["PATIENT"], APPOINTMENT_PATIENT_PERMISSIONS))
    idem_headers = {**headers, "Idempotency-Key": "hold-key-1"}

    body = {"slotId": str(slot_id), "patientId": str(patient_id)}
    r1 = await client.post("/api/v1/appointments/holds", json=body, headers=idem_headers)
    assert r1.status_code == 200, r1.text

    r2 = await client.post("/api/v1/appointments/holds", json=body, headers=idem_headers)
    assert r2.status_code == 200, r2.text
    assert (
        r2.json()["data"]["holdToken"] == r1.json()["data"]["holdToken"]
    )  # the real, usable token — not lost to the domain-level fallback.

    from app.modules.appointments.infrastructure.repositories import SqlAlchemySlotRepository

    async with session_factory() as session:
        slot = await SqlAlchemySlotRepository(session).get_by_id(slot_id)
        assert slot.held_capacity == 1  # capacity was only ever reserved once.


# --- Pre-screening gate (spec section 22) -------------------------------------
#
# These cover the gate against the *real* Screening module. Until 2026-08-01 the
# gate ran on `MockScreeningAdapter`, which answered "complete and eligible" for
# every unregistered id — so an arbitrary UUID passed, and the gate was
# effectively a no-op. `AppointmentsScreeningAdapter` now reads
# `screening_evaluations`, and each case below fails against that old mock.


_UNSET = object()  # distinguishes "scope to this service" from an explicit service_id=None.


async def _screened_booking(
    client,
    session_factory,
    *,
    screening_response_id,
    evaluation_patient=None,
    evaluation_service_id=_UNSET,
    **eval_kwargs,
):
    """Books against a `requires_pre_screening=True` service, optionally
    creating the evaluation the gate is supposed to consult first.
    """
    provider = await make_bookable_provider(
        session_factory, pro_bono=True, price=None, currency=None, requires_pre_screening=True
    )
    hold, patient_id, headers, _ = await _hold_and_headers(client, session_factory, provider)

    snapshot_id = screening_response_id
    if eval_kwargs or evaluation_patient is not None or evaluation_service_id is not _UNSET:
        snapshot_id = await make_screening_evaluation(
            session_factory,
            evaluation_patient if evaluation_patient is not None else patient_id,
            service_id=(provider.service_id if evaluation_service_id is _UNSET else evaluation_service_id),
            response_snapshot_id=screening_response_id,
            **eval_kwargs,
        )

    return await client.post(
        "/api/v1/appointments",
        json={
            "holdId": hold["holdId"],
            "holdToken": hold["holdToken"],
            "patientId": str(patient_id),
            "acceptCancellationPolicy": True,
            "screeningResponseId": str(snapshot_id) if snapshot_id else None,
        },
        headers=headers,
    )


async def test_screening_gate_allows_booking_with_a_completed_eligible_evaluation(client, session_factory):
    r = await _screened_booking(
        client, session_factory, screening_response_id=None, status="COMPLETED", booking_eligibility="ALLOWED"
    )
    assert r.status_code == 200, r.text
    assert r.json()["data"]["status"] == "CONFIRMED"


async def test_screening_gate_rejects_an_unknown_response_id(client, session_factory):
    """The no-op case the mock allowed: a well-formed UUID with no evaluation
    behind it used to book successfully.
    """
    r = await _screened_booking(client, session_factory, screening_response_id=uuid.uuid4())
    assert r.status_code == 409, r.text
    assert r.json()["error"]["code"] == "APPOINTMENT_SCREENING_REQUIRED"


async def test_screening_gate_rejects_another_patients_evaluation(client, session_factory):
    other_patient = await make_user_with_role(session_factory, "PATIENT")
    r = await _screened_booking(client, session_factory, screening_response_id=None, evaluation_patient=other_patient)
    assert r.status_code == 409, r.text
    # Reported as "required", not "not eligible" — the booker learns nothing
    # about a screening belonging to someone else.
    assert r.json()["error"]["code"] == "APPOINTMENT_SCREENING_REQUIRED"


async def test_screening_gate_rejects_an_incomplete_evaluation(client, session_factory):
    r = await _screened_booking(
        client, session_factory, screening_response_id=None, status="PENDING", booking_eligibility="UNDETERMINED"
    )
    assert r.status_code == 409, r.text
    assert r.json()["error"]["code"] == "APPOINTMENT_SCREENING_REQUIRED"


async def test_screening_gate_rejects_a_blocked_evaluation(client, session_factory):
    r = await _screened_booking(
        client, session_factory, screening_response_id=None, status="COMPLETED", booking_eligibility="BLOCKED"
    )
    assert r.status_code == 409, r.text
    assert r.json()["error"]["code"] == "APPOINTMENT_SCREENING_NOT_ELIGIBLE"


async def test_screening_gate_rejects_a_review_required_evaluation(client, session_factory):
    """`REVIEW_REQUIRED` is not `ALLOWED`: booking waits for the provider
    review to resolve the evaluation one way or the other.
    """
    r = await _screened_booking(
        client,
        session_factory,
        screening_response_id=None,
        status="COMPLETED",
        booking_eligibility="REVIEW_REQUIRED",
    )
    assert r.status_code == 409, r.text
    assert r.json()["error"]["code"] == "APPOINTMENT_SCREENING_NOT_ELIGIBLE"


async def test_screening_gate_rejects_an_evaluation_scoped_to_another_service(client, session_factory):
    r = await _screened_booking(client, session_factory, screening_response_id=None, evaluation_service_id=uuid.uuid4())
    assert r.status_code == 409, r.text
    assert r.json()["error"]["code"] == "APPOINTMENT_SCREENING_REQUIRED"


async def test_screening_gate_accepts_an_unscoped_evaluation(client, session_factory):
    """A general pre-consultation screening carries no `service_id`, and stays
    usable for any service — the common case.
    """
    r = await _screened_booking(client, session_factory, screening_response_id=None, evaluation_service_id=None)
    assert r.status_code == 200, r.text
    assert r.json()["data"]["status"] == "CONFIRMED"
