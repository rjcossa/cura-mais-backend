"""Reminders (spec 24, 37.13) and waitlist (spec 27, 37.16)."""

from __future__ import annotations

import datetime

from tests.conftest import (
    APPOINTMENT_PATIENT_PERMISSIONS,
    auth_header,
    make_bookable_provider,
    make_slot,
    make_user_with_role,
    token_for,
)


async def test_create_reminders_on_confirmation_skips_past_offsets(client, session_factory):
    # Only 20 minutes out — the 24h and 2h offsets are already in the past
    # relative to the appointment start, so only the 15-minute reminder
    # should be scheduled (spec 37.13: "reminders in the past are skipped").
    provider = await make_bookable_provider(session_factory, pro_bono=True, price=None, currency=None)
    start_at = datetime.datetime.now(datetime.UTC) + datetime.timedelta(minutes=20)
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

    from app.modules.appointments.infrastructure.repositories import SqlAlchemyReminderRepository

    async with session_factory() as session:
        reminders = await SqlAlchemyReminderRepository(session).list_for_appointment(appointment_id)
        assert len(reminders) == 1
        assert reminders[0].reminder_type == "15_MINUTES_BEFORE"


async def test_send_due_reminder_marks_sent(session_factory):
    from app.modules.appointments.application.reminder_service import ReminderService
    from app.modules.appointments.domain.models import Appointment
    from app.modules.appointments.infrastructure.repositories import (
        SqlAlchemyAppointmentRepository,
        SqlAlchemyOutboxRepository,
        SqlAlchemyReminderRepository,
    )

    provider = await make_bookable_provider(session_factory, pro_bono=True, price=None, currency=None)
    patient_id = await make_user_with_role(session_factory, "PATIENT")
    start_at = datetime.datetime.now(datetime.UTC) + datetime.timedelta(hours=1)

    async with session_factory() as session:
        appointment = Appointment(
            appointment_number="APT-TEST-REM-1",
            provider_id=provider.provider_id,
            service_id=provider.service_id,
            booked_by_user_id=patient_id,
            delivery_mode="VIDEO",
            start_at=start_at,
            end_at=start_at + datetime.timedelta(minutes=30),
            provider_timezone="Africa/Maputo",
            status="CONFIRMED",
            payment_status="NOT_REQUIRED",
            pro_bono=True,
            cancellation_policy_snapshot={},
            service_snapshot={},
            provider_snapshot={},
        )
        await SqlAlchemyAppointmentRepository(session).add(appointment)
        reminders = ReminderService(SqlAlchemyReminderRepository(session), SqlAlchemyOutboxRepository(session))
        await reminders.schedule_for_appointment(appointment, now=datetime.datetime.now(datetime.UTC))
        await session.commit()
        appointment_id = appointment.id

    later = datetime.datetime.now(datetime.UTC) + datetime.timedelta(minutes=50)
    async with session_factory() as session:
        reminders = ReminderService(SqlAlchemyReminderRepository(session), SqlAlchemyOutboxRepository(session))
        sent_count = await reminders.process_due_reminders(now=later)
        await session.commit()
    assert sent_count == 1

    async with session_factory() as session:
        rows = await SqlAlchemyReminderRepository(session).list_for_appointment(appointment_id)
        assert all(r.status == "SENT" for r in rows)


async def test_cancellation_cancels_pending_reminders(client, session_factory):
    provider = await make_bookable_provider(session_factory, pro_bono=True, price=None, currency=None)
    start_at = datetime.datetime.now(datetime.UTC) + datetime.timedelta(days=5)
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

    cancel = await client.post(
        f"/api/v1/appointments/{appointment_id}/cancel", json={"reasonCode": "PATIENT_UNAVAILABLE"}, headers=headers
    )
    assert cancel.status_code == 200, cancel.text

    from app.modules.appointments.infrastructure.repositories import SqlAlchemyReminderRepository

    async with session_factory() as session:
        reminders = await SqlAlchemyReminderRepository(session).list_for_appointment(appointment_id)
        assert all(r.status == "CANCELLED" for r in reminders)


async def test_rescheduling_recreates_reminders(client, session_factory):
    provider = await make_bookable_provider(session_factory, pro_bono=True, price=None, currency=None)
    start_at = datetime.datetime.now(datetime.UTC) + datetime.timedelta(days=5)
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

    from app.modules.appointments.infrastructure.repositories import SqlAlchemyReminderRepository

    async with session_factory() as session:
        original_reminders = await SqlAlchemyReminderRepository(session).list_for_appointment(appointment_id)
    original_ids = {r.id for r in original_reminders}

    new_start = start_at + datetime.timedelta(days=3)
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
    reschedule = await client.post(
        f"/api/v1/appointments/{appointment_id}/reschedule",
        json={"newHoldId": new_hold.json()["data"]["holdId"], "newHoldToken": new_hold.json()["data"]["holdToken"]},
        headers=headers,
    )
    assert reschedule.status_code == 200, reschedule.text

    async with session_factory() as session:
        all_reminders = await SqlAlchemyReminderRepository(session).list_for_appointment(appointment_id)
    old_ones = [r for r in all_reminders if r.id in original_ids]
    new_ones = [r for r in all_reminders if r.id not in original_ids]
    assert all(r.status == "CANCELLED" for r in old_ones)
    assert len(new_ones) == 3
    assert all(r.scheduled_for < new_start for r in new_ones)


async def test_join_waitlist(client, session_factory):
    provider = await make_bookable_provider(session_factory)
    patient_id = await make_user_with_role(session_factory, "PATIENT")
    headers = auth_header(await token_for(patient_id, ["PATIENT"], APPOINTMENT_PATIENT_PERMISSIONS))
    today = datetime.date.today()

    r = await client.post(
        "/api/v1/appointments/waitlist",
        json={
            "providerId": str(provider.provider_id),
            "serviceId": str(provider.service_id),
            "patientId": str(patient_id),
            "dateFrom": today.isoformat(),
            "dateTo": (today + datetime.timedelta(days=14)).isoformat(),
            "preferredDeliveryModes": ["VIDEO"],
        },
        headers=headers,
    )
    assert r.status_code == 200, r.text
    assert r.json()["data"]["status"] == "ACTIVE"


async def test_waitlist_match_notifies_without_auto_booking(session_factory):
    from app.modules.appointments.application.waitlist_service import WaitlistService
    from app.modules.appointments.infrastructure.repositories import (
        SqlAlchemyOutboxRepository,
        SqlAlchemyWaitlistRepository,
    )

    provider = await make_bookable_provider(session_factory)
    patient_id = await make_user_with_role(session_factory, "PATIENT")
    slot_start = datetime.datetime.now(datetime.UTC) + datetime.timedelta(days=5)

    async with session_factory() as session:
        service = WaitlistService(SqlAlchemyWaitlistRepository(session), SqlAlchemyOutboxRepository(session))
        entry = await service.join(
            provider_id=provider.provider_id,
            service_id=provider.service_id,
            patient_id=patient_id,
            created_by_user_id=patient_id,
            date_from=slot_start.date(),
            date_to=slot_start.date() + datetime.timedelta(days=10),
            preferred_delivery_modes=None,
            preferred_location_ids=None,
            preferred_time_periods=None,
        )
        await session.commit()
        entry_id = entry.id

    async with session_factory() as session:
        service = WaitlistService(SqlAlchemyWaitlistRepository(session), SqlAlchemyOutboxRepository(session))
        notified = await service.notify_matches_for_slot(
            provider_id=provider.provider_id,
            service_id=provider.service_id,
            slot_start_at=slot_start,
            now=datetime.datetime.now(datetime.UTC),
        )
        await session.commit()
    assert notified == 1

    async with session_factory() as session:
        entry = await SqlAlchemyWaitlistRepository(session).get_by_id(entry_id)
        assert entry.status == "NOTIFIED"
        assert entry.notification_count == 1
        # Critically: no appointment was auto-created for this patient.
        from app.modules.appointments.infrastructure.repositories import SqlAlchemyAppointmentRepository

        appointments, total = await SqlAlchemyAppointmentRepository(session).search(patient_id=patient_id)
        assert total == 0


async def test_waitlist_notification_respects_cooldown(session_factory):
    from app.modules.appointments.application.waitlist_service import WaitlistService
    from app.modules.appointments.infrastructure.repositories import (
        SqlAlchemyOutboxRepository,
        SqlAlchemyWaitlistRepository,
    )

    provider = await make_bookable_provider(session_factory)
    patient_id = await make_user_with_role(session_factory, "PATIENT")
    slot_start = datetime.datetime.now(datetime.UTC) + datetime.timedelta(days=5)

    async with session_factory() as session:
        service = WaitlistService(SqlAlchemyWaitlistRepository(session), SqlAlchemyOutboxRepository(session))
        await service.join(
            provider_id=provider.provider_id,
            service_id=provider.service_id,
            patient_id=patient_id,
            created_by_user_id=patient_id,
            date_from=slot_start.date(),
            date_to=slot_start.date() + datetime.timedelta(days=10),
            preferred_delivery_modes=None,
            preferred_location_ids=None,
            preferred_time_periods=None,
        )
        await session.commit()

    now = datetime.datetime.now(datetime.UTC)
    async with session_factory() as session:
        service = WaitlistService(SqlAlchemyWaitlistRepository(session), SqlAlchemyOutboxRepository(session))
        first = await service.notify_matches_for_slot(
            provider_id=provider.provider_id, service_id=provider.service_id, slot_start_at=slot_start, now=now
        )
        await session.commit()
    assert first == 1

    # Immediately trying again (still within cooldown) must not re-notify.
    async with session_factory() as session:
        service = WaitlistService(SqlAlchemyWaitlistRepository(session), SqlAlchemyOutboxRepository(session))
        second = await service.notify_matches_for_slot(
            provider_id=provider.provider_id,
            service_id=provider.service_id,
            slot_start_at=slot_start,
            now=now + datetime.timedelta(minutes=1),
        )
        await session.commit()
    assert second == 0


async def test_leave_waitlist(client, session_factory):
    provider = await make_bookable_provider(session_factory)
    patient_id = await make_user_with_role(session_factory, "PATIENT")
    headers = auth_header(await token_for(patient_id, ["PATIENT"], APPOINTMENT_PATIENT_PERMISSIONS))
    today = datetime.date.today()

    join = await client.post(
        "/api/v1/appointments/waitlist",
        json={
            "providerId": str(provider.provider_id),
            "serviceId": str(provider.service_id),
            "patientId": str(patient_id),
            "dateFrom": today.isoformat(),
            "dateTo": (today + datetime.timedelta(days=14)).isoformat(),
        },
        headers=headers,
    )
    entry_id = join.json()["data"]["id"]

    r = await client.delete(f"/api/v1/appointments/waitlist/{entry_id}", headers=headers)
    assert r.status_code == 200, r.text
    assert r.json()["data"]["status"] == "CANCELLED"
