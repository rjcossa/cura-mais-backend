"""Appointments module's outbox dispatcher (spec section 30). Thin
wrapper around the shared `OutboxDispatcher` (`app/core/outbox.py`), same
shape as every other module's — but with more delivery responsibility
than most: this module is the *caller* into the Payments and Consultation
ports as well as the notification adapters. Payments is still mocked;
Consultation is now backed by the real `app.modules.consultations` module
(`app.shared.consultation.port.get_consultation_adapter` used to hand back
an in-memory mock — see that file's own docstring) — same "the caller's
own outbox dispatcher calls the real/mocked callee" pattern Onboarding
already established for Provider/Institution before Providers existed for
real.

External-calendar sync is deliberately **not** wired in here — spec
section 25 frames it as opt-in ("the module *may* integrate") and needs
an account reference this event payload never carries; pushing/updating
calendar events is triggered explicitly (`external_calendar_service.py`,
invoked from routes or the scheduled retry job), not automatically on
every confirm/reschedule/cancel.
"""

from __future__ import annotations

import datetime
import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_session_factory
from app.core.notifications import get_email_adapter, get_sms_adapter
from app.core.outbox import OutboxDispatcher
from app.modules.appointments.application.waitlist_service import WaitlistService
from app.modules.appointments.domain.enums import VIRTUAL_DELIVERY_MODES
from app.modules.appointments.domain.events import AppointmentEvent
from app.modules.appointments.domain.models import Appointment, EventOutbox
from app.modules.appointments.infrastructure.repositories import (
    SqlAlchemyOutboxRepository,
    SqlAlchemyWaitlistRepository,
)
from app.modules.identity.infrastructure.repositories import SqlAlchemyUserRepository
from app.shared.consultation.port import get_consultation_adapter
from app.shared.payments.port import get_payment_adapter

_dispatcher: OutboxDispatcher | None = None

_CANCELLATION_EVENTS = frozenset(
    {
        AppointmentEvent.CANCELLED_BY_PATIENT,
        AppointmentEvent.CANCELLED_BY_PROVIDER,
        AppointmentEvent.CANCELLED_BY_PLATFORM,
        AppointmentEvent.EXPIRED,
    }
)


async def _get_appointment(session: AsyncSession, appointment_id: str) -> Appointment | None:
    stmt = select(Appointment).where(Appointment.id == uuid.UUID(appointment_id))
    return (await session.execute(stmt)).scalar_one_or_none()


async def _resolve_destination(session: AsyncSession, payload: dict) -> tuple[str, str] | None:
    channel = payload.get("channel")
    if not channel:
        return None

    recipient_user_id = payload.get("recipientUserId")
    if recipient_user_id is None:
        appointment_id = payload.get("appointmentId")
        if appointment_id is None:
            return None
        appointment = await _get_appointment(session, appointment_id)
        if appointment is None:
            return None
        recipient_user_id = str(appointment.booked_by_user_id)

    user = await SqlAlchemyUserRepository(session).get_by_id(uuid.UUID(recipient_user_id))
    if user is None:
        return None
    if channel == "SMS" and user.mobile_number:
        return "SMS", user.mobile_number
    if user.email:
        return "EMAIL", user.email
    return None


async def _deliver_notification(session: AsyncSession, payload: dict) -> None:
    command = payload.get("notificationCommand")
    if not command:
        return  # Pure audit/event row — nothing patient/provider-facing to deliver.
    resolved = await _resolve_destination(session, payload)
    if resolved is None:
        return
    channel, destination = resolved
    parameters = {k: v for k, v in payload.items() if k not in {"notificationCommand", "channel", "recipientUserId"}}
    if channel == "SMS":
        await get_sms_adapter().send(destination=destination, template_code=command, parameters=parameters)
    else:
        await get_email_adapter().send(destination=destination, template_code=command, parameters=parameters)


async def _deliver_payment_request(session: AsyncSession, payload: dict) -> None:
    appointment = await _get_appointment(session, payload["appointmentId"])
    if appointment is None or appointment.payment_reference is None:
        return
    await get_payment_adapter().request_payment(
        appointment_id=appointment.id,
        payer_user_id=uuid.UUID(payload["payerUserId"]),
        amount=payload.get("amount") or 0.0,
        currency=payload.get("currency") or "MZN",
        deadline=appointment.payment_deadline or datetime.datetime.now(datetime.UTC),
        idempotency_reference=appointment.appointment_number,
    )
    await _deliver_notification(
        session,
        {
            **payload,
            "notificationCommand": "APPOINTMENT_PENDING_PAYMENT",
            "channel": "EMAIL",
            "recipientUserId": payload["payerUserId"],
        },
    )


async def _deliver_consultation_session_request(session: AsyncSession, payload: dict) -> None:
    appointment = await _get_appointment(session, payload["appointmentId"])
    if (
        appointment is None
        or appointment.delivery_mode not in VIRTUAL_DELIVERY_MODES
        or appointment.consultation_session_id is not None
    ):
        return
    result = await get_consultation_adapter(session).request_consultation_session(
        appointment_id=appointment.id, delivery_mode=appointment.delivery_mode, scheduled_start_at=appointment.start_at
    )
    appointment.consultation_session_id = result.session_id


async def _deliver_consultation_session_reschedule(session: AsyncSession, payload: dict) -> None:
    appointment = await _get_appointment(session, payload["appointmentId"])
    if appointment is None or appointment.consultation_session_id is None:
        return
    await get_consultation_adapter(session).reschedule_consultation_session(
        appointment.consultation_session_id,
        delivery_mode=appointment.delivery_mode,
        scheduled_start_at=appointment.start_at,
        scheduled_end_at=appointment.end_at,
    )


async def _deliver_consultation_session_cancel(session: AsyncSession, payload: dict) -> None:
    appointment = await _get_appointment(session, payload["appointmentId"])
    if appointment is None or appointment.consultation_session_id is None:
        return
    await get_consultation_adapter(session).cancel_consultation_session(appointment.consultation_session_id)


async def _notify_waitlist_of_new_capacity(session: AsyncSession, payload: dict) -> None:
    """Spec 27.3 — the moment a cancellation/expiry frees capacity is
    exactly "when capacity becomes available," so this is triggered
    directly from delivering the cancellation/expiry event itself rather
    than a separate periodic sweep (this module has no query for "slots
    that recently became available" to sweep over).
    """
    appointment = await _get_appointment(session, payload["appointmentId"])
    if appointment is None:
        return
    waitlist = WaitlistService(SqlAlchemyWaitlistRepository(session), SqlAlchemyOutboxRepository(session))
    await waitlist.notify_matches_for_slot(
        provider_id=appointment.provider_id,
        service_id=appointment.service_id,
        slot_start_at=appointment.start_at,
        now=datetime.datetime.now(datetime.UTC),
    )


async def _deliver(row: EventOutbox, session: AsyncSession) -> None:
    payload = row.payload or {}

    if row.event_type == AppointmentEvent.PAYMENT_REQUESTED and not payload.get("adjustment"):
        await _deliver_payment_request(session, payload)
    elif row.event_type == AppointmentEvent.CONFIRMED:
        await _deliver_consultation_session_request(session, payload)
        await _deliver_notification(
            session,
            {
                **payload,
                "notificationCommand": payload.get("notificationCommand", "APPOINTMENT_CONFIRMED"),
                "channel": payload.get("channel", "EMAIL"),
            },
        )
    elif row.event_type == AppointmentEvent.RESCHEDULED:
        await _deliver_consultation_session_reschedule(session, payload)
        await _deliver_notification(session, payload)
    elif row.event_type in _CANCELLATION_EVENTS:
        await _deliver_consultation_session_cancel(session, payload)
        await _notify_waitlist_of_new_capacity(session, payload)
        await _deliver_notification(session, payload)
    else:
        await _deliver_notification(session, payload)


def _get_dispatcher() -> OutboxDispatcher:
    global _dispatcher
    if _dispatcher is None:
        _dispatcher = OutboxDispatcher(
            name="appointments", session_factory=get_session_factory(), model=EventOutbox, deliver=_deliver
        )
    return _dispatcher


async def dispatch_once() -> int:
    return await _get_dispatcher().dispatch_once()


async def run_polling_loop(interval_seconds: float = 2.0, stop_event=None) -> None:
    await _get_dispatcher().run_polling_loop(interval_seconds, stop_event)
