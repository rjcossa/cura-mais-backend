"""Payment events (spec 15.2-15.5) and provider booking decisions (spec 17)."""

from __future__ import annotations

import datetime
import uuid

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


async def _book_paid_appointment(client, session_factory, provider=None):
    provider = provider or await make_bookable_provider(session_factory, price=1500.00, currency="MZN")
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


async def _backoffice_headers(session_factory):
    user_id = await make_user_with_role(session_factory, "PLATFORM_ADMIN")
    token = await token_for(user_id, ["PLATFORM_ADMIN"], APPOINTMENT_BACKOFFICE_PERMISSIONS)
    return auth_header(token)


async def test_payment_success_confirms_appointment(client, session_factory):
    appointment, provider, patient_id, headers = await _book_paid_appointment(client, session_factory)
    bo_headers = await _backoffice_headers(session_factory)

    r = await client.post(
        f"/api/v1/back-office/appointments/{appointment['appointmentId']}/simulate-payment",
        json={
            "outcome": "COMPLETED",
            "paymentReference": appointment["paymentReference"],
            "amount": 1500.00,
            "currency": "MZN",
        },
        headers=bo_headers,
    )
    assert r.status_code == 200, r.text
    assert r.json()["data"]["status"] == "CONFIRMED"
    assert r.json()["data"]["paymentStatus"] == "PAID"

    from app.modules.appointments.infrastructure.repositories import SqlAlchemyReminderRepository

    async with session_factory() as session:
        reminders = await SqlAlchemyReminderRepository(session).list_for_appointment(appointment["appointmentId"])
        assert len(reminders) == 3  # scheduled only on confirmation, per spec 15.2 step 8.


async def test_duplicate_payment_event_is_idempotent(client, session_factory):
    from app.modules.appointments.application.payment_event_service import PaymentEventService
    from app.modules.appointments.application.reminder_service import ReminderService
    from app.modules.appointments.infrastructure.repositories import (
        SqlAlchemyAppointmentRepository,
        SqlAlchemyOutboxRepository,
        SqlAlchemyProcessedEventRepository,
        SqlAlchemyReminderRepository,
        SqlAlchemySlotRepository,
        SqlAlchemyStatusHistoryRepository,
    )

    appointment, provider, patient_id, headers = await _book_paid_appointment(client, session_factory)
    event_id = uuid.uuid4()

    async def _apply():
        async with session_factory() as session:
            service = PaymentEventService(
                SqlAlchemyAppointmentRepository(session),
                SqlAlchemyStatusHistoryRepository(session),
                SqlAlchemySlotRepository(session),
                SqlAlchemyProcessedEventRepository(session),
                ReminderService(SqlAlchemyReminderRepository(session), SqlAlchemyOutboxRepository(session)),
                SqlAlchemyOutboxRepository(session),
            )
            result = await service.handle_payment_completed(
                appointment_id=uuid.UUID(appointment["appointmentId"]),
                payment_reference=appointment["paymentReference"],
                amount=1500.00,
                currency="MZN",
                event_id=event_id,
                now=datetime.datetime.now(datetime.UTC),
            )
            await session.commit()
            return result

    first = await _apply()
    second = await _apply()
    assert first.status == "CONFIRMED"
    assert second.status == "CONFIRMED"

    async with session_factory() as session:
        history = await SqlAlchemyStatusHistoryRepository(session).list_for_appointment(
            uuid.UUID(appointment["appointmentId"])
        )
        confirmations = [h for h in history if h.new_status == "CONFIRMED"]
        assert len(confirmations) == 1  # not duplicated by the replayed event.


async def test_payment_amount_mismatch_rejected(client, session_factory):
    appointment, provider, patient_id, headers = await _book_paid_appointment(client, session_factory)
    bo_headers = await _backoffice_headers(session_factory)

    r = await client.post(
        f"/api/v1/back-office/appointments/{appointment['appointmentId']}/simulate-payment",
        json={
            "outcome": "COMPLETED",
            "paymentReference": appointment["paymentReference"],
            "amount": 999.00,
            "currency": "MZN",
        },
        headers=bo_headers,
    )
    assert r.status_code == 409, r.text
    assert r.json()["error"]["code"] == "APPOINTMENT_PAYMENT_AMOUNT_MISMATCH"


async def test_payment_failure_before_deadline_leaves_appointment_pending(client, session_factory):
    appointment, provider, patient_id, headers = await _book_paid_appointment(client, session_factory)
    bo_headers = await _backoffice_headers(session_factory)

    r = await client.post(
        f"/api/v1/back-office/appointments/{appointment['appointmentId']}/simulate-payment",
        json={"outcome": "FAILED", "paymentReference": appointment["paymentReference"], "reason": "card declined"},
        headers=bo_headers,
    )
    assert r.status_code == 200, r.text
    assert r.json()["data"]["status"] == "PENDING_PAYMENT"
    assert r.json()["data"]["paymentStatus"] == "FAILED"


async def test_payment_deadline_expiry_releases_slot(session_factory):
    from app.modules.appointments.application.booking_service import BookingService
    from app.modules.appointments.application.payment_event_service import PaymentEventService
    from app.modules.appointments.application.reminder_service import ReminderService
    from app.modules.appointments.application.slot_hold_service import SlotHoldService
    from app.modules.appointments.infrastructure.identity_adapter import IdentityAdapter
    from app.modules.appointments.infrastructure.providers_adapter import ProvidersAdapter
    from app.modules.appointments.infrastructure.repositories import (
        SqlAlchemyAppointmentRepository,
        SqlAlchemyHoldRepository,
        SqlAlchemyOutboxRepository,
        SqlAlchemyParticipantRepository,
        SqlAlchemyProcessedEventRepository,
        SqlAlchemyReminderRepository,
        SqlAlchemySlotRepository,
        SqlAlchemyStatusHistoryRepository,
    )
    from app.modules.appointments.infrastructure.screening_adapter import AppointmentsScreeningAdapter
    from app.modules.identity.application.identity_ports import IdentityQueryService
    from app.modules.identity.infrastructure.repositories import (
        SqlAlchemyRoleRepository,
        SqlAlchemyUserRepository,
    )

    provider = await make_bookable_provider(session_factory, price=1500.00, currency="MZN")
    start_at = datetime.datetime.now(datetime.UTC) + datetime.timedelta(days=2)
    slot_id = await make_slot(
        session_factory,
        provider.provider_id,
        provider.service_id,
        start_at=start_at,
        end_at=start_at + datetime.timedelta(minutes=30),
    )
    patient_id = await make_user_with_role(session_factory, "PATIENT")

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
        deadline = appointment.payment_deadline

    later = deadline + datetime.timedelta(minutes=1)
    async with session_factory() as session:
        payment_service = PaymentEventService(
            SqlAlchemyAppointmentRepository(session),
            SqlAlchemyStatusHistoryRepository(session),
            SqlAlchemySlotRepository(session),
            SqlAlchemyProcessedEventRepository(session),
            ReminderService(SqlAlchemyReminderRepository(session), SqlAlchemyOutboxRepository(session)),
            SqlAlchemyOutboxRepository(session),
        )
        expired_count = await payment_service.handle_payment_expiry(now=later)
        await session.commit()
    assert expired_count == 1

    async with session_factory() as session:
        appointment = await SqlAlchemyAppointmentRepository(session).get_by_id(appointment_id)
        assert appointment.status == "EXPIRED"
        assert appointment.payment_status == "CANCELLED"
        slot = await SqlAlchemySlotRepository(session).get_by_id(slot_id)
        assert slot.booked_capacity == 0


async def test_provider_accepts_pending_confirmation_appointment(client, session_factory):
    from app.modules.appointments.domain.models import Appointment
    from app.modules.appointments.infrastructure.repositories import SqlAlchemyAppointmentRepository

    provider = await make_bookable_provider(session_factory)
    start_at = datetime.datetime.now(datetime.UTC) + datetime.timedelta(days=2)
    patient_id = await make_user_with_role(session_factory, "PATIENT")

    async with session_factory() as session:
        appointment = Appointment(
            appointment_number="APT-TEST-PC-1",
            provider_id=provider.provider_id,
            service_id=provider.service_id,
            booked_by_user_id=patient_id,
            delivery_mode="VIDEO",
            start_at=start_at,
            end_at=start_at + datetime.timedelta(minutes=30),
            provider_timezone="Africa/Maputo",
            status="PENDING_CONFIRMATION",
            payment_status="NOT_REQUIRED",
            pro_bono=True,
            provider_confirmation_required=True,
            cancellation_policy_snapshot={},
            service_snapshot={},
            provider_snapshot={},
        )
        await SqlAlchemyAppointmentRepository(session).add(appointment)
        await session.commit()
        appointment_id = appointment.id

    provider_headers = auth_header(await token_for(provider.user_id, ["DOCTOR"], PROVIDER_APPOINTMENT_PERMISSIONS))
    r = await client.post(f"/api/v1/appointments/provider/{appointment_id}/accept", headers=provider_headers)
    assert r.status_code == 200, r.text
    assert r.json()["data"]["status"] == "CONFIRMED"


async def test_provider_declines_releases_slot_and_refunds(client, session_factory):
    from app.modules.appointments.domain.models import Appointment
    from app.modules.appointments.infrastructure.repositories import (
        SqlAlchemyAppointmentRepository,
        SqlAlchemySlotRepository,
    )

    provider = await make_bookable_provider(session_factory, price=1500.0, currency="MZN")
    start_at = datetime.datetime.now(datetime.UTC) + datetime.timedelta(days=2)
    slot_id = await make_slot(
        session_factory,
        provider.provider_id,
        provider.service_id,
        start_at=start_at,
        end_at=start_at + datetime.timedelta(minutes=30),
        status="BOOKED",
    )
    patient_id = await make_user_with_role(session_factory, "PATIENT")

    async with session_factory() as session:
        slot_repo = SqlAlchemySlotRepository(session)
        slot = await slot_repo.get_by_id(slot_id)
        slot.booked_capacity = 1
        await slot_repo.flush()
        appointment = Appointment(
            appointment_number="APT-TEST-PC-2",
            slot_id=slot_id,
            provider_id=provider.provider_id,
            service_id=provider.service_id,
            booked_by_user_id=patient_id,
            delivery_mode="VIDEO",
            start_at=start_at,
            end_at=start_at + datetime.timedelta(minutes=30),
            provider_timezone="Africa/Maputo",
            status="PENDING_CONFIRMATION",
            payment_status="PAID",
            price_amount=1500.0,
            price_currency="MZN",
            payment_reference="PAY-APT-TEST-PC-2",
            provider_confirmation_required=True,
            cancellation_policy_snapshot={},
            service_snapshot={},
            provider_snapshot={},
        )
        await SqlAlchemyAppointmentRepository(session).add(appointment)
        await session.commit()
        appointment_id = appointment.id

    provider_headers = auth_header(await token_for(provider.user_id, ["DOCTOR"], PROVIDER_APPOINTMENT_PERMISSIONS))
    r = await client.post(
        f"/api/v1/appointments/provider/{appointment_id}/decline",
        json={"reasonCode": "SERVICE_NOT_APPROPRIATE", "comments": "Please see another department."},
        headers=provider_headers,
    )
    assert r.status_code == 200, r.text
    assert r.json()["data"]["status"] == "CANCELLED_BY_PROVIDER"

    async with session_factory() as session:
        slot = await SqlAlchemySlotRepository(session).get_by_id(slot_id)
        assert slot.booked_capacity == 0
        appointment = await SqlAlchemyAppointmentRepository(session).get_by_id(appointment_id)
        assert appointment.payment_status == "REFUNDED"


async def test_unauthorised_provider_cannot_accept(client, session_factory):
    from app.modules.appointments.domain.models import Appointment
    from app.modules.appointments.infrastructure.repositories import SqlAlchemyAppointmentRepository

    provider = await make_bookable_provider(session_factory)
    other_provider = await make_bookable_provider(session_factory)
    start_at = datetime.datetime.now(datetime.UTC) + datetime.timedelta(days=2)
    patient_id = await make_user_with_role(session_factory, "PATIENT")

    async with session_factory() as session:
        appointment = Appointment(
            appointment_number="APT-TEST-PC-3",
            provider_id=provider.provider_id,
            service_id=provider.service_id,
            booked_by_user_id=patient_id,
            delivery_mode="VIDEO",
            start_at=start_at,
            end_at=start_at + datetime.timedelta(minutes=30),
            provider_timezone="Africa/Maputo",
            status="PENDING_CONFIRMATION",
            payment_status="NOT_REQUIRED",
            pro_bono=True,
            provider_confirmation_required=True,
            cancellation_policy_snapshot={},
            service_snapshot={},
            provider_snapshot={},
        )
        await SqlAlchemyAppointmentRepository(session).add(appointment)
        await session.commit()
        appointment_id = appointment.id

    other_headers = auth_header(await token_for(other_provider.user_id, ["DOCTOR"], PROVIDER_APPOINTMENT_PERMISSIONS))
    r = await client.post(f"/api/v1/appointments/provider/{appointment_id}/accept", headers=other_headers)
    assert r.status_code == 404, r.text
    assert r.json()["error"]["code"] == "APPOINTMENT_NOT_FOUND"
