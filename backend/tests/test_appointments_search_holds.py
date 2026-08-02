"""Public availability search and slot holds (spec sections 11-12, 33.1, 33.3)."""

from __future__ import annotations

import asyncio
import datetime

from app.core.config import get_settings
from tests.conftest import (
    APPOINTMENT_PATIENT_PERMISSIONS,
    auth_header,
    make_bookable_provider,
    make_slot,
    make_user_with_role,
    token_for,
)


async def test_public_search_returns_available_slots(client, session_factory):
    provider = await make_bookable_provider(session_factory)
    start_at = datetime.datetime.now(datetime.UTC) + datetime.timedelta(days=2)
    await make_slot(
        session_factory,
        provider.provider_id,
        provider.service_id,
        start_at=start_at,
        end_at=start_at + datetime.timedelta(minutes=30),
    )

    r = await client.get(
        f"/api/v1/public/providers/{provider.provider_id}/availability",
        params={
            "serviceId": str(provider.service_id),
            "dateFrom": start_at.date().isoformat(),
            "dateTo": (start_at.date() + datetime.timedelta(days=1)).isoformat(),
        },
    )
    assert r.status_code == 200, r.text
    slots = r.json()["data"]["slots"]
    assert len(slots) == 1
    assert slots[0]["proBono"] is False
    assert slots[0]["price"] == 1500.0


async def test_public_search_excludes_full_slots(client, session_factory):
    provider = await make_bookable_provider(session_factory)
    start_at = datetime.datetime.now(datetime.UTC) + datetime.timedelta(days=2)
    await make_slot(
        session_factory,
        provider.provider_id,
        provider.service_id,
        start_at=start_at,
        end_at=start_at + datetime.timedelta(minutes=30),
        status="BOOKED",
        capacity=1,
    )

    r = await client.get(
        f"/api/v1/public/providers/{provider.provider_id}/availability",
        params={
            "serviceId": str(provider.service_id),
            "dateFrom": start_at.date().isoformat(),
            "dateTo": (start_at.date() + datetime.timedelta(days=1)).isoformat(),
        },
    )
    assert r.status_code == 200
    assert r.json()["data"]["slots"] == []


async def test_create_hold_reserves_capacity(client, session_factory):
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

    r = await client.post(
        "/api/v1/appointments/holds",
        json={"slotId": str(slot_id), "patientId": str(patient_id), "participantCount": 1},
        headers=headers,
    )
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    assert data["holdToken"]
    assert (
        data["pricing"]["paymentRequired"] is False
    )  # this route doesn't resolve service pricing — see schema default

    from app.modules.appointments.infrastructure.repositories import SqlAlchemySlotRepository

    async with session_factory() as session:
        slot = await SqlAlchemySlotRepository(session).get_by_id(slot_id)
        assert slot.held_capacity == 1
        assert slot.status == "HELD"


async def test_hold_full_slot_fails(client, session_factory):
    provider = await make_bookable_provider(session_factory)
    start_at = datetime.datetime.now(datetime.UTC) + datetime.timedelta(days=2)
    slot_id = await make_slot(
        session_factory,
        provider.provider_id,
        provider.service_id,
        start_at=start_at,
        end_at=start_at + datetime.timedelta(minutes=30),
        capacity=1,
    )

    patient_id = await make_user_with_role(session_factory, "PATIENT")
    headers = auth_header(await token_for(patient_id, ["PATIENT"], APPOINTMENT_PATIENT_PERMISSIONS))

    ok = await client.post(
        "/api/v1/appointments/holds", json={"slotId": str(slot_id), "patientId": str(patient_id)}, headers=headers
    )
    assert ok.status_code == 200, ok.text

    other_patient_id = await make_user_with_role(session_factory, "PATIENT")
    other_headers = auth_header(await token_for(other_patient_id, ["PATIENT"], APPOINTMENT_PATIENT_PERMISSIONS))
    full = await client.post(
        "/api/v1/appointments/holds",
        json={"slotId": str(slot_id), "patientId": str(other_patient_id)},
        headers=other_headers,
    )
    assert full.status_code == 409, full.text
    assert full.json()["error"]["code"] == "APPOINTMENT_SLOT_FULL"


async def test_concurrent_holds_on_last_capacity_only_one_succeeds(session_factory):
    """Spec 33.2 / 37.4 — two concurrent hold requests for the final unit
    of capacity must not both succeed.
    """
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
        capacity=1,
    )

    patient_a = await make_user_with_role(session_factory, "PATIENT")
    patient_b = await make_user_with_role(session_factory, "PATIENT")

    async def attempt(patient_id):
        async with session_factory() as session:
            service = SlotHoldService(
                SqlAlchemyHoldRepository(session),
                SqlAlchemySlotRepository(session),
                SqlAlchemyOutboxRepository(session),
                get_settings(),
            )
            try:
                hold, _token = await service.create_hold(
                    slot_id=slot_id,
                    booking_user_id=patient_id,
                    patient_id=patient_id,
                    participant_count=1,
                    idempotency_key=None,
                    now=datetime.datetime.now(datetime.UTC),
                )
                await session.commit()
                return True
            except Exception:
                await session.rollback()
                return False

    results = await asyncio.gather(attempt(patient_a), attempt(patient_b))
    assert sorted(results) == [False, True]

    async with session_factory() as session:
        slot = await SqlAlchemySlotRepository(session).get_by_id(slot_id)
        assert slot.held_capacity == 1  # never exceeded capacity


async def test_release_hold_restores_capacity(client, session_factory):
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

    hold = await client.post(
        "/api/v1/appointments/holds", json={"slotId": str(slot_id), "patientId": str(patient_id)}, headers=headers
    )
    hold_id = hold.json()["data"]["holdId"]

    r = await client.delete(f"/api/v1/appointments/holds/{hold_id}", headers=headers)
    assert r.status_code == 200, r.text
    assert r.json()["data"]["status"] == "RELEASED"

    from app.modules.appointments.infrastructure.repositories import SqlAlchemySlotRepository

    async with session_factory() as session:
        slot = await SqlAlchemySlotRepository(session).get_by_id(slot_id)
        assert slot.held_capacity == 0
        assert slot.status == "AVAILABLE"


async def test_release_hold_by_non_owner_rejected(client, session_factory):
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

    hold = await client.post(
        "/api/v1/appointments/holds", json={"slotId": str(slot_id), "patientId": str(patient_id)}, headers=headers
    )
    hold_id = hold.json()["data"]["holdId"]

    other_id = await make_user_with_role(session_factory, "PATIENT")
    other_headers = auth_header(await token_for(other_id, ["PATIENT"], APPOINTMENT_PATIENT_PERMISSIONS))
    r = await client.delete(f"/api/v1/appointments/holds/{hold_id}", headers=other_headers)
    assert r.status_code == 403, r.text
    assert r.json()["error"]["code"] == "APPOINTMENT_HOLD_OWNERSHIP_INVALID"


async def test_expire_hold_releases_capacity(session_factory):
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

    now = datetime.datetime.now(datetime.UTC)
    async with session_factory() as session:
        service = SlotHoldService(
            SqlAlchemyHoldRepository(session),
            SqlAlchemySlotRepository(session),
            SqlAlchemyOutboxRepository(session),
            get_settings(),
        )
        hold, _token = await service.create_hold(
            slot_id=slot_id,
            booking_user_id=patient_id,
            patient_id=patient_id,
            participant_count=1,
            idempotency_key=None,
            now=now,
        )
        await session.commit()

    # Fast-forward past expiry using a synthetic "later" clock rather than sleeping.
    later = now + datetime.timedelta(minutes=get_settings().appointment_hold_duration_minutes + 1)
    async with session_factory() as session:
        service = SlotHoldService(
            SqlAlchemyHoldRepository(session),
            SqlAlchemySlotRepository(session),
            SqlAlchemyOutboxRepository(session),
            get_settings(),
        )
        expired_count = await service.process_expired_holds(now=later)
        await session.commit()
    assert expired_count == 1

    async with session_factory() as session:
        slot = await SqlAlchemySlotRepository(session).get_by_id(slot_id)
        assert slot.held_capacity == 0
        assert slot.status == "AVAILABLE"
