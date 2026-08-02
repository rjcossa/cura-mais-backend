"""Rescheduling (spec 18) and cancellation (spec 19)."""

from __future__ import annotations

import datetime

from app.core.config import get_settings
from tests.conftest import (
    APPOINTMENT_BACKOFFICE_PERMISSIONS,
    APPOINTMENT_PATIENT_PERMISSIONS,
    PROVIDER_APPOINTMENT_PERMISSIONS,
    auth_header,
    make_bookable_provider,
    make_slot,
    make_user_with_role,
    token_for,
)


async def _book_free_appointment(client, session_factory, provider=None, *, start_at=None):
    provider = provider or await make_bookable_provider(session_factory, pro_bono=True, price=None, currency=None)
    start_at = start_at or (datetime.datetime.now(datetime.UTC) + datetime.timedelta(days=5))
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
    book = await client.post(
        "/api/v1/appointments",
        json={
            "holdId": hold.json()["data"]["holdId"],
            "holdToken": hold.json()["data"]["holdToken"],
            "patientId": str(patient_id),
            "acceptCancellationPolicy": True,
        },
        headers=headers,
    )
    assert book.status_code == 200, book.text
    return book.json()["data"], provider, patient_id, headers


async def test_successful_patient_reschedule(client, session_factory):
    appointment, provider, patient_id, headers = await _book_free_appointment(client, session_factory)
    new_start = datetime.datetime.now(datetime.UTC) + datetime.timedelta(days=8)
    new_slot_id = await make_slot(
        session_factory,
        provider.provider_id,
        provider.service_id,
        start_at=new_start,
        end_at=new_start + datetime.timedelta(minutes=30),
    )

    new_hold = await client.post(
        "/api/v1/appointments/holds", json={"slotId": str(new_slot_id), "patientId": str(patient_id)}, headers=headers
    )
    assert new_hold.status_code == 200, new_hold.text

    r = await client.post(
        f"/api/v1/appointments/{appointment['appointmentId']}/reschedule",
        json={
            "newHoldId": new_hold.json()["data"]["holdId"],
            "newHoldToken": new_hold.json()["data"]["holdToken"],
            "reasonCode": "PATIENT_REQUEST",
        },
        headers=headers,
    )
    assert r.status_code == 200, r.text
    assert r.json()["data"]["rescheduleCount"] == 1

    from app.modules.appointments.infrastructure.repositories import (
        SqlAlchemyRescheduleHistoryRepository,
        SqlAlchemySlotRepository,
    )

    async with session_factory() as session:
        history = await SqlAlchemyRescheduleHistoryRepository(session).list_for_appointment(
            appointment["appointmentId"]
        )
        assert len(history) == 1
        new_slot = await SqlAlchemySlotRepository(session).get_by_id(new_slot_id)
        assert new_slot.booked_capacity == 1


async def test_reschedule_inside_notice_period_rejected(client, session_factory):
    near_start = datetime.datetime.now(datetime.UTC) + datetime.timedelta(hours=1)
    appointment, provider, patient_id, headers = await _book_free_appointment(
        client, session_factory, start_at=near_start
    )

    new_start = near_start + datetime.timedelta(days=1)
    new_slot_id = await make_slot(
        session_factory,
        provider.provider_id,
        provider.service_id,
        start_at=new_start,
        end_at=new_start + datetime.timedelta(minutes=30),
    )
    new_hold = await client.post(
        "/api/v1/appointments/holds", json={"slotId": str(new_slot_id), "patientId": str(patient_id)}, headers=headers
    )

    r = await client.post(
        f"/api/v1/appointments/{appointment['appointmentId']}/reschedule",
        json={"newHoldId": new_hold.json()["data"]["holdId"], "newHoldToken": new_hold.json()["data"]["holdToken"]},
        headers=headers,
    )
    assert r.status_code == 409, r.text
    assert r.json()["error"]["code"] == "APPOINTMENT_RESCHEDULE_NOTICE_VIOLATION"


async def test_exceed_reschedule_limit_rejected(client, session_factory):
    appointment, provider, patient_id, headers = await _book_free_appointment(client, session_factory)
    appointment_id = appointment["appointmentId"]
    max_count = get_settings().appointment_max_reschedule_count

    for i in range(max_count):
        new_start = datetime.datetime.now(datetime.UTC) + datetime.timedelta(days=8 + i)
        new_slot_id = await make_slot(
            session_factory,
            provider.provider_id,
            provider.service_id,
            start_at=new_start,
            end_at=new_start + datetime.timedelta(minutes=30),
        )
        new_hold = await client.post(
            "/api/v1/appointments/holds",
            json={"slotId": str(new_slot_id), "patientId": str(patient_id)},
            headers=headers,
        )
        r = await client.post(
            f"/api/v1/appointments/{appointment_id}/reschedule",
            json={"newHoldId": new_hold.json()["data"]["holdId"], "newHoldToken": new_hold.json()["data"]["holdToken"]},
            headers=headers,
        )
        assert r.status_code == 200, r.text

    one_more_start = datetime.datetime.now(datetime.UTC) + datetime.timedelta(days=30)
    one_more_slot = await make_slot(
        session_factory,
        provider.provider_id,
        provider.service_id,
        start_at=one_more_start,
        end_at=one_more_start + datetime.timedelta(minutes=30),
    )
    one_more_hold = await client.post(
        "/api/v1/appointments/holds", json={"slotId": str(one_more_slot), "patientId": str(patient_id)}, headers=headers
    )
    r = await client.post(
        f"/api/v1/appointments/{appointment_id}/reschedule",
        json={
            "newHoldId": one_more_hold.json()["data"]["holdId"],
            "newHoldToken": one_more_hold.json()["data"]["holdToken"],
        },
        headers=headers,
    )
    assert r.status_code == 409, r.text
    assert r.json()["error"]["code"] == "APPOINTMENT_RESCHEDULE_LIMIT_EXCEEDED"


async def test_reschedule_completed_appointment_rejected(client, session_factory):
    import uuid

    from app.modules.appointments.application.consultation_event_service import ConsultationEventService
    from app.modules.appointments.application.reminder_service import ReminderService
    from app.modules.appointments.infrastructure.repositories import (
        SqlAlchemyAppointmentRepository,
        SqlAlchemyOutboxRepository,
        SqlAlchemyProcessedEventRepository,
        SqlAlchemyReminderRepository,
        SqlAlchemyStatusHistoryRepository,
    )

    appointment, provider, patient_id, headers = await _book_free_appointment(client, session_factory)
    appointment_id = appointment["appointmentId"]

    async with session_factory() as session:
        service = ConsultationEventService(
            SqlAlchemyAppointmentRepository(session),
            SqlAlchemyStatusHistoryRepository(session),
            SqlAlchemyProcessedEventRepository(session),
            ReminderService(SqlAlchemyReminderRepository(session), SqlAlchemyOutboxRepository(session)),
            SqlAlchemyOutboxRepository(session),
        )
        await service.handle_consultation_started(
            appointment_id=uuid.UUID(appointment_id), event_id=uuid.uuid4(), now=datetime.datetime.now(datetime.UTC)
        )
        await service.handle_consultation_completed(
            appointment_id=uuid.UUID(appointment_id), event_id=uuid.uuid4(), now=datetime.datetime.now(datetime.UTC)
        )
        await session.commit()

    new_start = datetime.datetime.now(datetime.UTC) + datetime.timedelta(days=8)
    new_slot_id = await make_slot(
        session_factory,
        provider.provider_id,
        provider.service_id,
        start_at=new_start,
        end_at=new_start + datetime.timedelta(minutes=30),
    )
    new_hold = await client.post(
        "/api/v1/appointments/holds", json={"slotId": str(new_slot_id), "patientId": str(patient_id)}, headers=headers
    )

    r = await client.post(
        f"/api/v1/appointments/{appointment_id}/reschedule",
        json={"newHoldId": new_hold.json()["data"]["holdId"], "newHoldToken": new_hold.json()["data"]["holdToken"]},
        headers=headers,
    )
    assert r.status_code == 409, r.text
    assert r.json()["error"]["code"] == "APPOINTMENT_ALREADY_COMPLETED"


async def test_patient_cancels_within_free_window_gets_full_refund(client, session_factory):
    provider = await make_bookable_provider(session_factory, price=1500.0, currency="MZN")
    start_at = datetime.datetime.now(datetime.UTC) + datetime.timedelta(days=10)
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
    book = await client.post(
        "/api/v1/appointments",
        json={
            "holdId": hold.json()["data"]["holdId"],
            "holdToken": hold.json()["data"]["holdToken"],
            "patientId": str(patient_id),
            "acceptCancellationPolicy": True,
        },
        headers=headers,
    )
    appointment_id = book.json()["data"]["appointmentId"]

    # Simulate payment so there's something to refund.
    bo_user = await make_user_with_role(session_factory, "PLATFORM_ADMIN")
    bo_headers = auth_header(await token_for(bo_user, ["PLATFORM_ADMIN"], APPOINTMENT_BACKOFFICE_PERMISSIONS))
    await client.post(
        f"/api/v1/back-office/appointments/{appointment_id}/simulate-payment",
        json={
            "outcome": "COMPLETED",
            "paymentReference": book.json()["data"]["paymentReference"],
            "amount": 1500.0,
            "currency": "MZN",
        },
        headers=bo_headers,
    )

    r = await client.post(
        f"/api/v1/appointments/{appointment_id}/cancel", json={"reasonCode": "PATIENT_UNAVAILABLE"}, headers=headers
    )
    assert r.status_code == 200, r.text
    body = r.json()["data"]
    assert body["status"] == "CANCELLED_BY_PATIENT"
    assert body["cancellationFee"] == 0.0
    assert body["refundAmount"] == 1500.0


async def test_patient_cancels_late_incurs_fee(client, session_factory):
    near_start = datetime.datetime.now(datetime.UTC) + datetime.timedelta(hours=1)
    provider = await make_bookable_provider(session_factory, price=1500.0, currency="MZN")
    slot_id = await make_slot(
        session_factory,
        provider.provider_id,
        provider.service_id,
        start_at=near_start,
        end_at=near_start + datetime.timedelta(minutes=30),
    )
    patient_id = await make_user_with_role(session_factory, "PATIENT")
    headers = auth_header(await token_for(patient_id, ["PATIENT"], APPOINTMENT_PATIENT_PERMISSIONS))

    hold = await client.post(
        "/api/v1/appointments/holds", json={"slotId": str(slot_id), "patientId": str(patient_id)}, headers=headers
    )
    book = await client.post(
        "/api/v1/appointments",
        json={
            "holdId": hold.json()["data"]["holdId"],
            "holdToken": hold.json()["data"]["holdToken"],
            "patientId": str(patient_id),
            "acceptCancellationPolicy": True,
        },
        headers=headers,
    )
    appointment_id = book.json()["data"]["appointmentId"]

    bo_user = await make_user_with_role(session_factory, "PLATFORM_ADMIN")
    bo_headers = auth_header(await token_for(bo_user, ["PLATFORM_ADMIN"], APPOINTMENT_BACKOFFICE_PERMISSIONS))
    await client.post(
        f"/api/v1/back-office/appointments/{appointment_id}/simulate-payment",
        json={
            "outcome": "COMPLETED",
            "paymentReference": book.json()["data"]["paymentReference"],
            "amount": 1500.0,
            "currency": "MZN",
        },
        headers=bo_headers,
    )

    r = await client.post(
        f"/api/v1/appointments/{appointment_id}/cancel", json={"reasonCode": "PATIENT_UNAVAILABLE"}, headers=headers
    )
    assert r.status_code == 200, r.text
    body = r.json()["data"]
    fee_percentage = get_settings().appointment_late_cancellation_fee_percentage
    assert body["cancellationFee"] == round(1500.0 * fee_percentage / 100, 2)


async def test_provider_cancellation_gives_full_refund(client, session_factory):
    appointment, provider, patient_id, headers = await _book_free_appointment(client, session_factory)
    provider_headers = auth_header(await token_for(provider.user_id, ["DOCTOR"], PROVIDER_APPOINTMENT_PERMISSIONS))

    r = await client.post(
        f"/api/v1/appointments/provider/{appointment['appointmentId']}/cancel",
        json={"reasonCode": "PROVIDER_EMERGENCY"},
        headers=provider_headers,
    )
    assert r.status_code == 200, r.text
    assert r.json()["data"]["status"] == "CANCELLED_BY_PROVIDER"


async def test_platform_cancellation_requires_authorisation(client, session_factory):
    appointment, provider, patient_id, headers = await _book_free_appointment(client, session_factory)

    r = await client.post(
        f"/api/v1/back-office/appointments/{appointment['appointmentId']}/cancel",
        json={"reasonCode": "COMPLIANCE_RESTRICTION"},
        headers=headers,  # patient headers, not back-office — must be rejected.
    )
    assert r.status_code == 403, r.text


async def test_duplicate_cancellation_rejected(client, session_factory):
    appointment, provider, patient_id, headers = await _book_free_appointment(client, session_factory)

    first = await client.post(
        f"/api/v1/appointments/{appointment['appointmentId']}/cancel",
        json={"reasonCode": "PATIENT_UNAVAILABLE"},
        headers=headers,
    )
    assert first.status_code == 200, first.text

    second = await client.post(
        f"/api/v1/appointments/{appointment['appointmentId']}/cancel",
        json={"reasonCode": "PATIENT_UNAVAILABLE"},
        headers=headers,
    )
    assert second.status_code == 409, second.text
    assert second.json()["error"]["code"] == "APPOINTMENT_ALREADY_CANCELLED"


async def test_cancel_in_progress_appointment_rejected_for_patient(client, session_factory):
    import uuid

    from app.modules.appointments.application.consultation_event_service import ConsultationEventService
    from app.modules.appointments.application.reminder_service import ReminderService
    from app.modules.appointments.infrastructure.repositories import (
        SqlAlchemyAppointmentRepository,
        SqlAlchemyOutboxRepository,
        SqlAlchemyProcessedEventRepository,
        SqlAlchemyReminderRepository,
        SqlAlchemyStatusHistoryRepository,
    )

    appointment, provider, patient_id, headers = await _book_free_appointment(client, session_factory)
    appointment_id = appointment["appointmentId"]

    async with session_factory() as session:
        service = ConsultationEventService(
            SqlAlchemyAppointmentRepository(session),
            SqlAlchemyStatusHistoryRepository(session),
            SqlAlchemyProcessedEventRepository(session),
            ReminderService(SqlAlchemyReminderRepository(session), SqlAlchemyOutboxRepository(session)),
            SqlAlchemyOutboxRepository(session),
        )
        await service.handle_consultation_started(
            appointment_id=uuid.UUID(appointment_id), event_id=uuid.uuid4(), now=datetime.datetime.now(datetime.UTC)
        )
        await session.commit()

    r = await client.post(
        f"/api/v1/appointments/{appointment_id}/cancel", json={"reasonCode": "PATIENT_UNAVAILABLE"}, headers=headers
    )
    assert r.status_code == 409, r.text
    assert r.json()["error"]["code"] == "APPOINTMENT_CANCELLATION_NOT_ALLOWED"
