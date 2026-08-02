"""Check-in and attendance (spec 20), no-show processing (spec 21), and
consultation event handling (spec 20.4-20.5, 23).
"""

from __future__ import annotations

import datetime
import uuid

from app.core.config import get_settings
from tests.conftest import (
    APPOINTMENT_PATIENT_PERMISSIONS,
    PROVIDER_APPOINTMENT_PERMISSIONS,
    auth_header,
    make_bookable_provider,
    make_slot,
    make_user_with_role,
    token_for,
)


async def _book_confirmed_appointment(client, session_factory, *, start_at=None):
    provider = await make_bookable_provider(session_factory, pro_bono=True, price=None, currency=None)
    # VIDEO's check-in window opens 15 minutes before start (spec 20.1's own
    # example) — 10 minutes out means the window is already open by the time
    # the test calls check-in, without being so close it collides with the
    # no-show grace-period tests that also build near-start appointments.
    start_at = start_at or (datetime.datetime.now(datetime.UTC) + datetime.timedelta(minutes=10))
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


async def test_open_check_in_transitions_confirmed_to_check_in_open(session_factory):
    from app.modules.appointments.application.checkin_service import CheckInService
    from app.modules.appointments.infrastructure.repositories import (
        SqlAlchemyAppointmentRepository,
        SqlAlchemyOutboxRepository,
        SqlAlchemyParticipantRepository,
        SqlAlchemyStatusHistoryRepository,
    )

    provider = await make_bookable_provider(session_factory, pro_bono=True, price=None, currency=None)
    # 15 minutes before start is the virtual check-in window (spec 20.1's own example).
    start_at = datetime.datetime.now(datetime.UTC) + datetime.timedelta(minutes=10)
    slot_id = await make_slot(
        session_factory,
        provider.provider_id,
        provider.service_id,
        start_at=start_at,
        end_at=start_at + datetime.timedelta(minutes=30),
    )
    patient_id = await make_user_with_role(session_factory, "PATIENT")

    from app.modules.appointments.application.booking_service import BookingService
    from app.modules.appointments.application.reminder_service import ReminderService
    from app.modules.appointments.application.slot_hold_service import SlotHoldService
    from app.modules.appointments.infrastructure.identity_adapter import IdentityAdapter
    from app.modules.appointments.infrastructure.providers_adapter import ProvidersAdapter
    from app.modules.appointments.infrastructure.repositories import (
        SqlAlchemyHoldRepository,
        SqlAlchemyReminderRepository,
        SqlAlchemySlotRepository,
    )
    from app.modules.appointments.infrastructure.screening_adapter import AppointmentsScreeningAdapter
    from app.modules.identity.application.identity_ports import IdentityQueryService
    from app.modules.identity.infrastructure.repositories import (
        SqlAlchemyRoleRepository,
        SqlAlchemyUserRepository,
    )

    now = datetime.datetime.now(datetime.UTC)
    async with session_factory() as session:
        hold_service = SlotHoldService(
            SqlAlchemyHoldRepository(session),
            SqlAlchemySlotRepository(session),
            SqlAlchemyOutboxRepository(session),
            get_settings(),
        )
        hold, token = await hold_service.create_hold(
            slot_id=slot_id,
            booking_user_id=patient_id,
            patient_id=patient_id,
            participant_count=1,
            idempotency_key=None,
            now=now,
        )
        booking = BookingService(
            SqlAlchemyAppointmentRepository(session),
            SqlAlchemyParticipantRepository(session),
            SqlAlchemyStatusHistoryRepository(session),
            SqlAlchemyHoldRepository(session),
            SqlAlchemySlotRepository(session),
            SqlAlchemyOutboxRepository(session),
            ReminderService(SqlAlchemyReminderRepository(session), SqlAlchemyOutboxRepository(session)),
            ProvidersAdapter(session),
            IdentityAdapter(IdentityQueryService(SqlAlchemyUserRepository(session), SqlAlchemyRoleRepository(session))),
            AppointmentsScreeningAdapter(session),
            get_settings(),
        )
        appointment = await booking.create_appointment(
            hold_id=hold.id,
            hold_token=token,
            booked_by_user_id=patient_id,
            patient_id=patient_id,
            dependant_id=None,
            screening_response_id=None,
            reason_for_visit=None,
            accept_cancellation_policy=True,
            requested_display_timezone=None,
            now=now,
        )
        await session.commit()
        appointment_id = appointment.id

    async with session_factory() as session:
        checkin = CheckInService(
            SqlAlchemyAppointmentRepository(session),
            SqlAlchemyParticipantRepository(session),
            SqlAlchemyStatusHistoryRepository(session),
            SqlAlchemyOutboxRepository(session),
        )
        opened = await checkin.open_due_check_ins(now=now)
        await session.commit()
    assert opened == 1

    async with session_factory() as session:
        appointment = await SqlAlchemyAppointmentRepository(session).get_by_id(appointment_id)
        assert appointment.status == "CHECK_IN_OPEN"


async def test_patient_check_in(client, session_factory):
    appointment, provider, patient_id, headers = await _book_confirmed_appointment(client, session_factory)

    from app.modules.appointments.application.checkin_service import CheckInService
    from app.modules.appointments.infrastructure.repositories import (
        SqlAlchemyAppointmentRepository,
        SqlAlchemyOutboxRepository,
        SqlAlchemyParticipantRepository,
        SqlAlchemyStatusHistoryRepository,
    )

    async with session_factory() as session:
        checkin = CheckInService(
            SqlAlchemyAppointmentRepository(session),
            SqlAlchemyParticipantRepository(session),
            SqlAlchemyStatusHistoryRepository(session),
            SqlAlchemyOutboxRepository(session),
        )
        await checkin.open_due_check_ins(now=datetime.datetime.now(datetime.UTC))
        await session.commit()

    r = await client.post(f"/api/v1/appointments/{appointment['appointmentId']}/check-in", json={}, headers=headers)
    assert r.status_code == 200, r.text
    assert r.json()["data"]["status"] == "CHECKED_IN"


async def test_early_check_in_rejected(client, session_factory):
    far_start = datetime.datetime.now(datetime.UTC) + datetime.timedelta(days=3)
    appointment, provider, patient_id, headers = await _book_confirmed_appointment(
        client, session_factory, start_at=far_start
    )

    r = await client.post(f"/api/v1/appointments/{appointment['appointmentId']}/check-in", json={}, headers=headers)
    assert r.status_code == 409, r.text
    assert r.json()["error"]["code"] == "APPOINTMENT_CHECK_IN_NOT_OPEN"


async def test_duplicate_check_in_rejected(client, session_factory):
    appointment, provider, patient_id, headers = await _book_confirmed_appointment(client, session_factory)
    from app.modules.appointments.application.checkin_service import CheckInService
    from app.modules.appointments.infrastructure.repositories import (
        SqlAlchemyAppointmentRepository,
        SqlAlchemyOutboxRepository,
        SqlAlchemyParticipantRepository,
        SqlAlchemyStatusHistoryRepository,
    )

    async with session_factory() as session:
        checkin = CheckInService(
            SqlAlchemyAppointmentRepository(session),
            SqlAlchemyParticipantRepository(session),
            SqlAlchemyStatusHistoryRepository(session),
            SqlAlchemyOutboxRepository(session),
        )
        await checkin.open_due_check_ins(now=datetime.datetime.now(datetime.UTC))
        await session.commit()

    first = await client.post(f"/api/v1/appointments/{appointment['appointmentId']}/check-in", json={}, headers=headers)
    assert first.status_code == 200, first.text
    second = await client.post(
        f"/api/v1/appointments/{appointment['appointmentId']}/check-in", json={}, headers=headers
    )
    assert second.status_code == 409, second.text
    assert second.json()["error"]["code"] == "APPOINTMENT_ALREADY_CHECKED_IN"


async def test_provider_check_in(client, session_factory):
    appointment, provider, patient_id, headers = await _book_confirmed_appointment(client, session_factory)
    provider_headers = auth_header(await token_for(provider.user_id, ["DOCTOR"], PROVIDER_APPOINTMENT_PERMISSIONS))

    r = await client.post(
        f"/api/v1/appointments/provider/{appointment['appointmentId']}/check-in", headers=provider_headers
    )
    assert r.status_code == 200, r.text
    assert r.json()["data"]["providerCheckedInAt"] is not None


async def test_consultation_started_and_completed(client, session_factory):
    from app.modules.appointments.application.consultation_event_service import ConsultationEventService
    from app.modules.appointments.application.reminder_service import ReminderService
    from app.modules.appointments.infrastructure.repositories import (
        SqlAlchemyAppointmentRepository,
        SqlAlchemyOutboxRepository,
        SqlAlchemyProcessedEventRepository,
        SqlAlchemyReminderRepository,
        SqlAlchemyStatusHistoryRepository,
    )

    appointment, provider, patient_id, headers = await _book_confirmed_appointment(client, session_factory)
    appointment_id = uuid.UUID(appointment["appointmentId"])

    async with session_factory() as session:
        service = ConsultationEventService(
            SqlAlchemyAppointmentRepository(session),
            SqlAlchemyStatusHistoryRepository(session),
            SqlAlchemyProcessedEventRepository(session),
            ReminderService(SqlAlchemyReminderRepository(session), SqlAlchemyOutboxRepository(session)),
            SqlAlchemyOutboxRepository(session),
        )
        started = await service.handle_consultation_started(
            appointment_id=appointment_id, event_id=uuid.uuid4(), now=datetime.datetime.now(datetime.UTC)
        )
        await session.commit()
    assert started.status == "IN_PROGRESS"

    async with session_factory() as session:
        service = ConsultationEventService(
            SqlAlchemyAppointmentRepository(session),
            SqlAlchemyStatusHistoryRepository(session),
            SqlAlchemyProcessedEventRepository(session),
            ReminderService(SqlAlchemyReminderRepository(session), SqlAlchemyOutboxRepository(session)),
            SqlAlchemyOutboxRepository(session),
        )
        completed = await service.handle_consultation_completed(
            appointment_id=appointment_id, event_id=uuid.uuid4(), now=datetime.datetime.now(datetime.UTC)
        )
        await session.commit()
    assert completed.status == "COMPLETED"

    from app.modules.appointments.infrastructure.repositories import (
        SqlAlchemyReminderRepository as ReminderRepo,
    )

    async with session_factory() as session:
        reminders = await ReminderRepo(session).list_for_appointment(appointment_id)
        follow_ups = [r for r in reminders if r.reminder_type == "FOLLOW_UP_AFTER_COMPLETION"]
        assert len(follow_ups) == 1


async def test_duplicate_consultation_event_is_idempotent(client, session_factory):
    from app.modules.appointments.application.consultation_event_service import ConsultationEventService
    from app.modules.appointments.application.reminder_service import ReminderService
    from app.modules.appointments.infrastructure.repositories import (
        SqlAlchemyAppointmentRepository,
        SqlAlchemyOutboxRepository,
        SqlAlchemyProcessedEventRepository,
        SqlAlchemyReminderRepository,
        SqlAlchemyStatusHistoryRepository,
    )

    appointment, provider, patient_id, headers = await _book_confirmed_appointment(client, session_factory)
    appointment_id = uuid.UUID(appointment["appointmentId"])
    event_id = uuid.uuid4()

    async def _start():
        async with session_factory() as session:
            service = ConsultationEventService(
                SqlAlchemyAppointmentRepository(session),
                SqlAlchemyStatusHistoryRepository(session),
                SqlAlchemyProcessedEventRepository(session),
                ReminderService(SqlAlchemyReminderRepository(session), SqlAlchemyOutboxRepository(session)),
                SqlAlchemyOutboxRepository(session),
            )
            result = await service.handle_consultation_started(
                appointment_id=appointment_id, event_id=event_id, now=datetime.datetime.now(datetime.UTC)
            )
            await session.commit()
            return result

    await _start()
    await _start()

    async with session_factory() as session:
        history = await SqlAlchemyStatusHistoryRepository(session).list_for_appointment(appointment_id)
        in_progress_entries = [h for h in history if h.new_status == "IN_PROGRESS"]
        assert len(in_progress_entries) == 1


async def test_consultation_started_for_cancelled_appointment_rejected(client, session_factory):
    from app.modules.appointments.application.consultation_event_service import ConsultationEventService
    from app.modules.appointments.application.reminder_service import ReminderService
    from app.modules.appointments.infrastructure.repositories import (
        SqlAlchemyAppointmentRepository,
        SqlAlchemyOutboxRepository,
        SqlAlchemyProcessedEventRepository,
        SqlAlchemyReminderRepository,
        SqlAlchemyStatusHistoryRepository,
    )

    appointment, provider, patient_id, headers = await _book_confirmed_appointment(client, session_factory)
    appointment_id = appointment["appointmentId"]

    cancel = await client.post(
        f"/api/v1/appointments/{appointment_id}/cancel", json={"reasonCode": "PATIENT_UNAVAILABLE"}, headers=headers
    )
    assert cancel.status_code == 200, cancel.text

    async with session_factory() as session:
        service = ConsultationEventService(
            SqlAlchemyAppointmentRepository(session),
            SqlAlchemyStatusHistoryRepository(session),
            SqlAlchemyProcessedEventRepository(session),
            ReminderService(SqlAlchemyReminderRepository(session), SqlAlchemyOutboxRepository(session)),
            SqlAlchemyOutboxRepository(session),
        )
        try:
            await service.handle_consultation_started(
                appointment_id=uuid.UUID(appointment_id), event_id=uuid.uuid4(), now=datetime.datetime.now(datetime.UTC)
            )
            raised = False
        except Exception as exc:
            raised = getattr(exc, "code", None) == "APPOINTMENT_STATE_INVALID"
    assert raised

    async with session_factory() as session:
        reloaded = await SqlAlchemyAppointmentRepository(session).get_by_id(uuid.UUID(appointment_id))
        assert reloaded.status == "CANCELLED_BY_PATIENT"  # unchanged by the rejected event.


async def test_patient_no_show_after_grace_period(client, session_factory):
    from app.modules.appointments.application.no_show_service import NoShowService
    from app.modules.appointments.application.reminder_service import ReminderService
    from app.modules.appointments.infrastructure.repositories import (
        SqlAlchemyAppointmentRepository,
        SqlAlchemyOutboxRepository,
        SqlAlchemyParticipantRepository,
        SqlAlchemyReminderRepository,
        SqlAlchemyStatusHistoryRepository,
    )

    appointment, provider, patient_id, headers = await _book_confirmed_appointment(client, session_factory)
    appointment_id = uuid.UUID(appointment["appointmentId"])
    grace_minutes = get_settings().appointment_patient_no_show_grace_minutes
    later = datetime.datetime.now(datetime.UTC) + datetime.timedelta(minutes=30 + grace_minutes + 1)

    async with session_factory() as session:
        service = NoShowService(
            SqlAlchemyAppointmentRepository(session),
            SqlAlchemyParticipantRepository(session),
            SqlAlchemyStatusHistoryRepository(session),
            ReminderService(SqlAlchemyReminderRepository(session), SqlAlchemyOutboxRepository(session)),
            SqlAlchemyOutboxRepository(session),
            get_settings(),
        )
        appointment_obj = await SqlAlchemyAppointmentRepository(session).get_by_id(appointment_id)
        result = await service.mark_patient_no_show(appointment_obj, marked_by=None, now=later)
        await session.commit()
    assert result.status == "NO_SHOW_PATIENT"

    async with session_factory() as session:
        participants = await SqlAlchemyParticipantRepository(session).list_for_appointment(appointment_id)
        assert all(p.attendance_status == "NO_SHOW" for p in participants if p.participant_type == "PATIENT")


async def test_provider_no_show_gives_full_refund(session_factory):
    from app.modules.appointments.application.no_show_service import NoShowService
    from app.modules.appointments.application.reminder_service import ReminderService
    from app.modules.appointments.domain.models import Appointment
    from app.modules.appointments.infrastructure.repositories import (
        SqlAlchemyAppointmentRepository,
        SqlAlchemyOutboxRepository,
        SqlAlchemyParticipantRepository,
        SqlAlchemyReminderRepository,
        SqlAlchemyStatusHistoryRepository,
    )

    provider = await make_bookable_provider(session_factory, price=1500.0, currency="MZN")
    patient_id = await make_user_with_role(session_factory, "PATIENT")
    start_at = datetime.datetime.now(datetime.UTC) - datetime.timedelta(minutes=40)

    async with session_factory() as session:
        appointment = Appointment(
            appointment_number="APT-TEST-NOSHOW-1",
            provider_id=provider.provider_id,
            service_id=provider.service_id,
            booked_by_user_id=patient_id,
            delivery_mode="VIDEO",
            start_at=start_at,
            end_at=start_at + datetime.timedelta(minutes=30),
            provider_timezone="Africa/Maputo",
            status="CONFIRMED",
            payment_status="PAID",
            price_amount=1500.0,
            price_currency="MZN",
            payment_reference="PAY-APT-TEST-NOSHOW-1",
            cancellation_policy_snapshot={"noShowFeePercentage": 100.0},
            service_snapshot={},
            provider_snapshot={},
        )
        await SqlAlchemyAppointmentRepository(session).add(appointment)
        await session.commit()
        appointment_id = appointment.id

    async with session_factory() as session:
        service = NoShowService(
            SqlAlchemyAppointmentRepository(session),
            SqlAlchemyParticipantRepository(session),
            SqlAlchemyStatusHistoryRepository(session),
            ReminderService(SqlAlchemyReminderRepository(session), SqlAlchemyOutboxRepository(session)),
            SqlAlchemyOutboxRepository(session),
            get_settings(),
        )
        appointment_obj = await SqlAlchemyAppointmentRepository(session).get_by_id(appointment_id)
        result = await service.mark_provider_no_show(
            appointment_obj, marked_by=None, now=datetime.datetime.now(datetime.UTC), override=True
        )
        await session.commit()
    assert result.status == "NO_SHOW_PROVIDER"
    assert result.payment_status == "REFUNDED"


async def test_no_show_before_grace_period_rejected(client, session_factory):
    from app.modules.appointments.application.no_show_service import NoShowService
    from app.modules.appointments.application.reminder_service import ReminderService
    from app.modules.appointments.infrastructure.repositories import (
        SqlAlchemyAppointmentRepository,
        SqlAlchemyOutboxRepository,
        SqlAlchemyParticipantRepository,
        SqlAlchemyReminderRepository,
        SqlAlchemyStatusHistoryRepository,
    )

    appointment, provider, patient_id, headers = await _book_confirmed_appointment(client, session_factory)
    appointment_id = uuid.UUID(appointment["appointmentId"])

    async with session_factory() as session:
        service = NoShowService(
            SqlAlchemyAppointmentRepository(session),
            SqlAlchemyParticipantRepository(session),
            SqlAlchemyStatusHistoryRepository(session),
            ReminderService(SqlAlchemyReminderRepository(session), SqlAlchemyOutboxRepository(session)),
            SqlAlchemyOutboxRepository(session),
            get_settings(),
        )
        appointment_obj = await SqlAlchemyAppointmentRepository(session).get_by_id(appointment_id)
        try:
            await service.mark_patient_no_show(appointment_obj, marked_by=None, now=datetime.datetime.now(datetime.UTC))
            raised_code = None
        except Exception as exc:
            raised_code = getattr(exc, "code", None)
    assert raised_code == "APPOINTMENT_STATE_INVALID"
