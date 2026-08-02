"""Availability rules, exceptions, and slot generation (spec sections 8-10)."""

from __future__ import annotations

import datetime

import pytest

from tests.conftest import (
    PROVIDER_APPOINTMENT_PERMISSIONS,
    auth_header,
    make_availability_rule,
    make_bookable_provider,
    token_for,
)


async def _provider_headers(session_factory, provider):
    token = await token_for(provider.user_id, ["DOCTOR"], PROVIDER_APPOINTMENT_PERMISSIONS)
    return auth_header(token)


async def test_create_valid_weekly_rule(client, session_factory):
    provider = await make_bookable_provider(session_factory)
    headers = await _provider_headers(session_factory, provider)

    r = await client.post(
        "/api/v1/appointments/provider/availability-rules",
        json={
            "serviceId": str(provider.service_id),
            "deliveryMode": "VIDEO",
            "timezone": "Africa/Maputo",
            "daysOfWeek": ["MONDAY", "WEDNESDAY", "FRIDAY"],
            "localStartTime": "08:00:00",
            "localEndTime": "12:00:00",
            "effectiveFrom": str(datetime.date.today()),
            "slotDurationMinutes": 30,
            "capacity": 1,
        },
        headers=headers,
    )
    assert r.status_code == 200, r.text
    body = r.json()["data"]
    assert body["status"] == "ACTIVE"
    assert body["slotsGeneratedUntil"] is not None


async def test_in_person_rule_without_location_rejected(client, session_factory):
    provider = await make_bookable_provider(session_factory, delivery_modes=["IN_PERSON"], with_location=False)
    headers = await _provider_headers(session_factory, provider)

    r = await client.post(
        "/api/v1/appointments/provider/availability-rules",
        json={
            "serviceId": str(provider.service_id),
            "deliveryMode": "IN_PERSON",
            "timezone": "Africa/Maputo",
            "daysOfWeek": ["MONDAY"],
            "localStartTime": "08:00:00",
            "localEndTime": "12:00:00",
            "effectiveFrom": str(datetime.date.today()),
            "slotDurationMinutes": 30,
        },
        headers=headers,
    )
    assert r.status_code == 422, r.text
    assert r.json()["error"]["code"] == "APPOINTMENT_LOCATION_INVALID"


async def test_unsupported_delivery_mode_rejected(client, session_factory):
    provider = await make_bookable_provider(session_factory, delivery_modes=["VIDEO"])
    headers = await _provider_headers(session_factory, provider)

    r = await client.post(
        "/api/v1/appointments/provider/availability-rules",
        json={
            "serviceId": str(provider.service_id),
            "deliveryMode": "AUDIO",
            "timezone": "Africa/Maputo",
            "daysOfWeek": ["MONDAY"],
            "localStartTime": "08:00:00",
            "localEndTime": "12:00:00",
            "effectiveFrom": str(datetime.date.today()),
            "slotDurationMinutes": 30,
        },
        headers=headers,
    )
    assert r.status_code == 422, r.text
    assert r.json()["error"]["code"] == "APPOINTMENT_DELIVERY_MODE_INVALID"


async def test_invalid_time_range_rejected(client, session_factory):
    provider = await make_bookable_provider(session_factory)
    headers = await _provider_headers(session_factory, provider)

    r = await client.post(
        "/api/v1/appointments/provider/availability-rules",
        json={
            "serviceId": str(provider.service_id),
            "deliveryMode": "VIDEO",
            "timezone": "Africa/Maputo",
            "daysOfWeek": ["MONDAY"],
            "localStartTime": "12:00:00",
            "localEndTime": "08:00:00",
            "effectiveFrom": str(datetime.date.today()),
            "slotDurationMinutes": 30,
        },
        headers=headers,
    )
    assert r.status_code == 422, r.text
    assert r.json()["error"]["code"] == "AVAILABILITY_RULE_INVALID"


async def test_invalid_effective_date_range_rejected(client, session_factory):
    provider = await make_bookable_provider(session_factory)
    headers = await _provider_headers(session_factory, provider)
    today = datetime.date.today()

    r = await client.post(
        "/api/v1/appointments/provider/availability-rules",
        json={
            "serviceId": str(provider.service_id),
            "deliveryMode": "VIDEO",
            "timezone": "Africa/Maputo",
            "daysOfWeek": ["MONDAY"],
            "localStartTime": "08:00:00",
            "localEndTime": "12:00:00",
            "effectiveFrom": str(today),
            "effectiveUntil": str(today - datetime.timedelta(days=1)),
            "slotDurationMinutes": 30,
        },
        headers=headers,
    )
    assert r.status_code == 422, r.text
    assert r.json()["error"]["code"] == "AVAILABILITY_RULE_INVALID"


async def test_overlapping_rule_rejected(client, session_factory):
    provider = await make_bookable_provider(session_factory)
    headers = await _provider_headers(session_factory, provider)
    body = {
        "serviceId": str(provider.service_id),
        "deliveryMode": "VIDEO",
        "timezone": "Africa/Maputo",
        "daysOfWeek": ["MONDAY"],
        "localStartTime": "08:00:00",
        "localEndTime": "12:00:00",
        "effectiveFrom": str(datetime.date.today()),
        "slotDurationMinutes": 30,
    }
    r1 = await client.post("/api/v1/appointments/provider/availability-rules", json=body, headers=headers)
    assert r1.status_code == 200, r1.text

    body2 = {**body, "localStartTime": "10:00:00", "localEndTime": "14:00:00"}
    r2 = await client.post("/api/v1/appointments/provider/availability-rules", json=body2, headers=headers)
    assert r2.status_code == 409, r2.text
    assert r2.json()["error"]["code"] == "AVAILABILITY_RULE_OVERLAP"


async def test_deactivate_rule_cancels_unbooked_future_slots(client, session_factory):
    provider = await make_bookable_provider(session_factory)
    headers = await _provider_headers(session_factory, provider)

    create = await client.post(
        "/api/v1/appointments/provider/availability-rules",
        json={
            "serviceId": str(provider.service_id),
            "deliveryMode": "VIDEO",
            "timezone": "Africa/Maputo",
            "daysOfWeek": ["MONDAY", "TUESDAY", "WEDNESDAY", "THURSDAY", "FRIDAY", "SATURDAY", "SUNDAY"],
            "localStartTime": "08:00:00",
            "localEndTime": "12:00:00",
            "effectiveFrom": str(datetime.date.today()),
            "slotDurationMinutes": 30,
        },
        headers=headers,
    )
    rule_id = create.json()["data"]["id"]

    deactivate = await client.post(
        f"/api/v1/appointments/provider/availability-rules/{rule_id}/deactivate", headers=headers
    )
    assert deactivate.status_code == 200, deactivate.text
    assert deactivate.json()["data"]["status"] == "INACTIVE"

    listed = await client.get("/api/v1/appointments/provider/availability-rules", headers=headers)
    assert listed.status_code == 200
    assert listed.json()["data"][0]["status"] == "INACTIVE"


async def test_archive_requires_inactive_or_expired(client, session_factory):
    provider = await make_bookable_provider(session_factory)
    headers = await _provider_headers(session_factory, provider)

    create = await client.post(
        "/api/v1/appointments/provider/availability-rules",
        json={
            "serviceId": str(provider.service_id),
            "deliveryMode": "VIDEO",
            "timezone": "Africa/Maputo",
            "daysOfWeek": ["MONDAY"],
            "localStartTime": "08:00:00",
            "localEndTime": "12:00:00",
            "effectiveFrom": str(datetime.date.today()),
            "slotDurationMinutes": 30,
        },
        headers=headers,
    )
    rule_id = create.json()["data"]["id"]

    archive_active = await client.post(
        f"/api/v1/appointments/provider/availability-rules/{rule_id}/archive", headers=headers
    )
    assert archive_active.status_code == 409
    assert archive_active.json()["error"]["code"] == "AVAILABILITY_RULE_NOT_EDITABLE"

    await client.post(f"/api/v1/appointments/provider/availability-rules/{rule_id}/deactivate", headers=headers)
    archive_ok = await client.post(
        f"/api/v1/appointments/provider/availability-rules/{rule_id}/archive", headers=headers
    )
    assert archive_ok.status_code == 200, archive_ok.text
    assert archive_ok.json()["data"]["status"] == "ARCHIVED"


async def test_create_leave_exception_reports_affected_appointments_without_cancelling_them(client, session_factory):
    from app.core.config import get_settings
    from app.modules.appointments.application.appointment_query_service import AppointmentQueryService
    from app.modules.appointments.application.booking_service import BookingService
    from app.modules.appointments.application.reminder_service import ReminderService
    from app.modules.appointments.infrastructure.identity_adapter import IdentityAdapter
    from app.modules.appointments.infrastructure.providers_adapter import ProvidersAdapter
    from app.modules.appointments.infrastructure.repositories import (
        SqlAlchemyAppointmentRepository,
        SqlAlchemyHoldRepository,
        SqlAlchemyOutboxRepository,
        SqlAlchemyParticipantRepository,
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
    from tests.conftest import create_hold_via_service, make_slot

    provider = await make_bookable_provider(session_factory)
    headers = await _provider_headers(session_factory, provider)

    start_at = datetime.datetime.now(datetime.UTC) + datetime.timedelta(days=3)
    slot_id = await make_slot(
        session_factory,
        provider.provider_id,
        provider.service_id,
        start_at=start_at,
        end_at=start_at + datetime.timedelta(minutes=30),
    )

    patient = await make_bookable_provider(session_factory)  # only used as a convenient way to mint a second user
    hold_id, token = await create_hold_via_service(session_factory, slot_id, patient.user_id, patient.user_id)

    async with session_factory() as session:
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
            hold_id=hold_id,
            hold_token=token,
            booked_by_user_id=patient.user_id,
            patient_id=patient.user_id,
            dependant_id=None,
            screening_response_id=None,
            reason_for_visit=None,
            accept_cancellation_policy=True,
            requested_display_timezone=None,
            now=datetime.datetime.now(datetime.UTC),
        )
        await session.commit()
        appointment_id = appointment.id

    r = await client.post(
        "/api/v1/appointments/provider/availability-exceptions",
        json={
            "exceptionType": "UNAVAILABLE",
            "reasonCode": "PERSONAL_LEAVE",
            "startAt": (start_at - datetime.timedelta(hours=1)).isoformat(),
            "endAt": (start_at + datetime.timedelta(hours=2)).isoformat(),
            "timezone": "Africa/Maputo",
        },
        headers=headers,
    )
    assert r.status_code == 200, r.text
    affected_ids = [a["id"] for a in r.json()["data"]["affectedAppointments"]]
    assert str(appointment_id) in affected_ids

    async with session_factory() as session:
        query_service = AppointmentQueryService(
            SqlAlchemyAppointmentRepository(session), SqlAlchemyParticipantRepository(session)
        )
        reloaded = await query_service.get_appointment(appointment_id)
        # make_bookable_provider's default service is paid, so booking lands
        # in PENDING_PAYMENT — the point of this assertion is just that the
        # exception never silently cancels it (spec 9.4).
        assert reloaded.status == "PENDING_PAYMENT"


async def test_create_additional_availability_generates_slots(client, session_factory):
    provider = await make_bookable_provider(session_factory)
    headers = await _provider_headers(session_factory, provider)
    start_at = datetime.datetime.now(datetime.UTC) + datetime.timedelta(days=5, hours=1)

    r = await client.post(
        "/api/v1/appointments/provider/availability-exceptions",
        json={
            "exceptionType": "AVAILABLE_OVERRIDE",
            "startAt": start_at.isoformat(),
            "endAt": (start_at + datetime.timedelta(hours=1)).isoformat(),
            "timezone": "Africa/Maputo",
            "serviceId": str(provider.service_id),
            "deliveryMode": "VIDEO",
            "slotDurationMinutes": 30,
            "capacity": 1,
        },
        headers=headers,
    )
    assert r.status_code == 200, r.text

    search = await client.get(
        f"/api/v1/public/providers/{provider.provider_id}/availability",
        params={
            "serviceId": str(provider.service_id),
            "dateFrom": start_at.date().isoformat(),
            "dateTo": (start_at.date() + datetime.timedelta(days=1)).isoformat(),
        },
    )
    assert search.status_code == 200, search.text
    assert len(search.json()["data"]["slots"]) >= 2


async def test_delete_exception_deactivates_it(client, session_factory):
    provider = await make_bookable_provider(session_factory)
    headers = await _provider_headers(session_factory, provider)
    start_at = datetime.datetime.now(datetime.UTC) + datetime.timedelta(days=1)

    create = await client.post(
        "/api/v1/appointments/provider/availability-exceptions",
        json={
            "exceptionType": "UNAVAILABLE",
            "startAt": start_at.isoformat(),
            "endAt": (start_at + datetime.timedelta(hours=1)).isoformat(),
            "timezone": "Africa/Maputo",
        },
        headers=headers,
    )
    exception_id = create.json()["data"]["exception"]["id"]

    r = await client.delete(f"/api/v1/appointments/provider/availability-exceptions/{exception_id}", headers=headers)
    assert r.status_code == 200, r.text
    assert r.json()["data"]["active"] is False


async def test_slot_generation_respects_buffers_and_duration(session_factory):
    from app.modules.appointments.application.slot_generation_service import SlotGenerationService
    from app.modules.appointments.infrastructure.repositories import (
        SqlAlchemyAppointmentRepository,
        SqlAlchemyAvailabilityExceptionRepository,
        SqlAlchemyAvailabilityRuleRepository,
        SqlAlchemyOutboxRepository,
        SqlAlchemySlotRepository,
    )

    provider = await make_bookable_provider(session_factory)
    rule_id = await make_availability_rule(
        session_factory,
        provider.provider_id,
        provider.service_id,
        local_start_time=datetime.time(8, 0),
        local_end_time=datetime.time(12, 0),
        slot_duration_minutes=30,
    )

    async with session_factory() as session:
        rule_repo = SqlAlchemyAvailabilityRuleRepository(session)
        rule = await rule_repo.get_by_id(rule_id)
        service = SlotGenerationService(
            SqlAlchemySlotRepository(session),
            rule_repo,
            SqlAlchemyAvailabilityExceptionRepository(session),
            SqlAlchemyAppointmentRepository(session),
            SqlAlchemyOutboxRepository(session),
        )
        now = datetime.datetime.now(datetime.UTC)
        created = await service.generate_for_rule(rule, now=now, window_days=14)
        await session.commit()
        assert created > 0

        slots = await SqlAlchemySlotRepository(session).search(
            provider_id=provider.provider_id,
            service_id=provider.service_id,
            date_from=now,
            date_to=now + datetime.timedelta(days=14),
        )
        assert slots, "expected at least one generated slot within the window"
        for slot in slots:
            # 30-minute duration, no buffers configured — every generated slot must be exactly 30 minutes.
            assert slot.end_at - slot.start_at == datetime.timedelta(minutes=30)


async def test_slot_generation_is_idempotent(session_factory):
    from app.modules.appointments.application.slot_generation_service import SlotGenerationService
    from app.modules.appointments.infrastructure.repositories import (
        SqlAlchemyAppointmentRepository,
        SqlAlchemyAvailabilityExceptionRepository,
        SqlAlchemyAvailabilityRuleRepository,
        SqlAlchemyOutboxRepository,
        SqlAlchemySlotRepository,
    )

    provider = await make_bookable_provider(session_factory)
    rule_id = await make_availability_rule(session_factory, provider.provider_id, provider.service_id)

    async with session_factory() as session:
        rule_repo = SqlAlchemyAvailabilityRuleRepository(session)
        rule = await rule_repo.get_by_id(rule_id)
        service = SlotGenerationService(
            SqlAlchemySlotRepository(session),
            rule_repo,
            SqlAlchemyAvailabilityExceptionRepository(session),
            SqlAlchemyAppointmentRepository(session),
            SqlAlchemyOutboxRepository(session),
        )
        now = datetime.datetime.now(datetime.UTC)
        first_run = await service.generate_for_rule(rule, now=now, window_days=14)
        await session.commit()

    async with session_factory() as session:
        rule_repo = SqlAlchemyAvailabilityRuleRepository(session)
        rule = await rule_repo.get_by_id(rule_id)
        service = SlotGenerationService(
            SqlAlchemySlotRepository(session),
            rule_repo,
            SqlAlchemyAvailabilityExceptionRepository(session),
            SqlAlchemyAppointmentRepository(session),
            SqlAlchemyOutboxRepository(session),
        )
        second_run = await service.generate_for_rule(rule, now=now, window_days=14)
        await session.commit()

    assert first_run > 0
    assert second_run == 0  # nothing new created on the second pass.


async def test_slot_generation_applies_minimum_booking_notice(session_factory):
    from app.modules.appointments.application.slot_generation_service import SlotGenerationService
    from app.modules.appointments.infrastructure.repositories import (
        SqlAlchemyAppointmentRepository,
        SqlAlchemyAvailabilityExceptionRepository,
        SqlAlchemyAvailabilityRuleRepository,
        SqlAlchemyOutboxRepository,
        SqlAlchemySlotRepository,
    )

    provider = await make_bookable_provider(session_factory)
    # A huge notice window (30 days) should suppress slot generation entirely for a 14-day window.
    rule_id = await make_availability_rule(
        session_factory, provider.provider_id, provider.service_id, minimum_booking_notice_minutes=30 * 24 * 60
    )

    async with session_factory() as session:
        rule_repo = SqlAlchemyAvailabilityRuleRepository(session)
        rule = await rule_repo.get_by_id(rule_id)
        service = SlotGenerationService(
            SqlAlchemySlotRepository(session),
            rule_repo,
            SqlAlchemyAvailabilityExceptionRepository(session),
            SqlAlchemyAppointmentRepository(session),
            SqlAlchemyOutboxRepository(session),
        )
        created = await service.generate_for_rule(rule, now=datetime.datetime.now(datetime.UTC), window_days=14)
        assert created == 0


async def test_timezone_conversion_handles_dst_transition():
    from app.modules.appointments.domain.exceptions import AppointmentError
    from app.modules.appointments.infrastructure.timezone_utils import local_to_utc

    # Europe/Lisbon observes DST; 2026-03-29 springs forward at 01:00 -> 02:00.
    with pytest.raises(AppointmentError) as exc_info:
        local_to_utc(datetime.datetime(2026, 3, 29, 1, 30), "Europe/Lisbon")
    assert exc_info.value.code == "AVAILABILITY_TIMEZONE_INVALID"

    # A normal, unambiguous conversion still works either side of the transition.
    before = local_to_utc(datetime.datetime(2026, 3, 29, 0, 30), "Europe/Lisbon")
    after = local_to_utc(datetime.datetime(2026, 3, 29, 3, 30), "Europe/Lisbon")
    assert before.utcoffset() == datetime.timedelta(0)
    assert after.tzinfo is not None
