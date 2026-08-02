"""Back-office operations (spec section 26)."""

from __future__ import annotations

import datetime

from tests.conftest import (
    APPOINTMENT_BACKOFFICE_PERMISSIONS,
    APPOINTMENT_PATIENT_PERMISSIONS,
    auth_header,
    make_bookable_provider,
    make_slot,
    make_user_with_role,
    token_for,
)


async def _backoffice_headers(session_factory):
    user_id = await make_user_with_role(session_factory, "PLATFORM_ADMIN")
    return auth_header(await token_for(user_id, ["PLATFORM_ADMIN"], APPOINTMENT_BACKOFFICE_PERMISSIONS))


async def _book_paid_appointment(client, session_factory):
    provider = await make_bookable_provider(session_factory, price=1500.0, currency="MZN")
    start_at = datetime.datetime.now(datetime.UTC) + datetime.timedelta(days=3)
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
    return book.json()["data"], provider, patient_id, slot_id


async def test_search_appointments(client, session_factory):
    appointment, provider, patient_id, slot_id = await _book_paid_appointment(client, session_factory)
    bo_headers = await _backoffice_headers(session_factory)

    r = await client.get(
        "/api/v1/back-office/appointments",
        params={"appointmentNumber": appointment["appointmentNumber"]},
        headers=bo_headers,
    )
    assert r.status_code == 200, r.text
    body = r.json()["data"]
    assert body["totalElements"] == 1
    assert body["content"][0]["id"] == appointment["appointmentId"]


async def test_get_appointment_detail(client, session_factory):
    appointment, provider, patient_id, slot_id = await _book_paid_appointment(client, session_factory)
    bo_headers = await _backoffice_headers(session_factory)

    r = await client.get(f"/api/v1/back-office/appointments/{appointment['appointmentId']}", headers=bo_headers)
    assert r.status_code == 200, r.text
    body = r.json()["data"]
    assert body["appointmentNumber"] == appointment["appointmentNumber"]
    assert len(body["participants"]) == 1


async def test_manually_confirm_appointment(client, session_factory):
    appointment, provider, patient_id, slot_id = await _book_paid_appointment(client, session_factory)
    bo_headers = await _backoffice_headers(session_factory)

    r = await client.post(
        f"/api/v1/back-office/appointments/{appointment['appointmentId']}/confirm",
        json={"reason": "Payment confirmed via bank transfer, outside the normal gateway."},
        headers=bo_headers,
    )
    assert r.status_code == 200, r.text
    assert r.json()["data"]["status"] == "CONFIRMED"


async def test_create_manual_appointment(client, session_factory):
    provider = await make_bookable_provider(session_factory, pro_bono=True, price=None, currency=None)
    start_at = datetime.datetime.now(datetime.UTC) + datetime.timedelta(days=3)
    slot_id = await make_slot(
        session_factory,
        provider.provider_id,
        provider.service_id,
        start_at=start_at,
        end_at=start_at + datetime.timedelta(minutes=30),
    )
    patient_id = await make_user_with_role(session_factory, "PATIENT")
    bo_headers = await _backoffice_headers(session_factory)

    r = await client.post(
        "/api/v1/back-office/appointments",
        json={"slotId": str(slot_id), "patientId": str(patient_id), "reason": "Phone booking taken by support agent."},
        headers=bo_headers,
    )
    assert r.status_code == 200, r.text
    assert r.json()["data"]["status"] == "CONFIRMED"

    from app.modules.appointments.infrastructure.repositories import SqlAlchemyStatusHistoryRepository

    async with session_factory() as session:
        history = await SqlAlchemyStatusHistoryRepository(session).list_for_appointment(r.json()["data"]["id"])
        assert any(h.source_type == "BACK_OFFICE_MANUAL" for h in history)


async def test_block_provider_time(client, session_factory):
    provider = await make_bookable_provider(session_factory)
    bo_headers = await _backoffice_headers(session_factory)
    start_at = datetime.datetime.now(datetime.UTC) + datetime.timedelta(days=1)

    r = await client.post(
        f"/api/v1/back-office/providers/{provider.provider_id}/block-time",
        json={
            "startAt": start_at.isoformat(),
            "endAt": (start_at + datetime.timedelta(hours=2)).isoformat(),
            "timezone": "Africa/Maputo",
            "reasonCode": "MAINTENANCE",
        },
        headers=bo_headers,
    )
    assert r.status_code == 200, r.text

    from app.modules.appointments.infrastructure.repositories import SqlAlchemyAvailabilityExceptionRepository

    async with session_factory() as session:
        exceptions = await SqlAlchemyAvailabilityExceptionRepository(session).list_for_provider(provider.provider_id)
        assert any(e.exception_type == "ADMINISTRATIVE_BLOCK" for e in exceptions)


async def test_correct_status_preserves_history(client, session_factory):
    appointment, provider, patient_id, slot_id = await _book_paid_appointment(client, session_factory)
    bo_headers = await _backoffice_headers(session_factory)

    r = await client.post(
        f"/api/v1/back-office/appointments/{appointment['appointmentId']}/correct-status",
        json={
            "newStatus": "CANCELLED_BY_PLATFORM",
            "reason": "Duplicate booking caused by a client retry bug.",
            "evidence": "support ticket #4821",
        },
        headers=bo_headers,
    )
    assert r.status_code == 200, r.text
    assert r.json()["data"]["status"] == "CANCELLED_BY_PLATFORM"

    from app.modules.appointments.infrastructure.repositories import SqlAlchemyStatusHistoryRepository

    async with session_factory() as session:
        history = await SqlAlchemyStatusHistoryRepository(session).list_for_appointment(appointment["appointmentId"])
        assert any(h.source_type == "ADMIN_CORRECTION" for h in history)
        # Original booking history entry is still there — corrections don't erase history.
        assert any(h.source_type == "BOOKING" for h in history)


async def test_backoffice_endpoints_require_permission(client, session_factory):
    appointment, provider, patient_id, slot_id = await _book_paid_appointment(client, session_factory)
    patient_headers = auth_header(await token_for(patient_id, ["PATIENT"], APPOINTMENT_PATIENT_PERMISSIONS))

    r = await client.get("/api/v1/back-office/appointments", headers=patient_headers)
    assert r.status_code == 403

    r2 = await client.get(f"/api/v1/back-office/appointments/{appointment['appointmentId']}", headers=patient_headers)
    assert r2.status_code == 403


async def test_mark_no_show_via_backoffice(client, session_factory):
    appointment, provider, patient_id, slot_id = await _book_paid_appointment(client, session_factory)
    bo_headers = await _backoffice_headers(session_factory)

    # Confirm it first so it's in a no-show-eligible state.
    await client.post(
        f"/api/v1/back-office/appointments/{appointment['appointmentId']}/confirm",
        json={"reason": "test setup"},
        headers=bo_headers,
    )

    r = await client.post(
        f"/api/v1/back-office/appointments/{appointment['appointmentId']}/no-show",
        params={"partyType": "PATIENT"},
        headers=bo_headers,
    )
    assert r.status_code == 200, r.text
    assert r.json()["data"]["status"] == "NO_SHOW_PATIENT"
