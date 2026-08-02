"""Waitlist management (spec section 27)."""

from __future__ import annotations

import datetime
import uuid

from app.modules.appointments.domain.events import AppointmentEvent, AppointmentNotification
from app.modules.appointments.domain.exceptions import AppointmentError
from app.modules.appointments.domain.models import AppointmentWaitlistEntry
from app.modules.appointments.domain.repositories import OutboxRepository, WaitlistRepository

_MAX_NOTIFICATIONS_PER_ENTRY = 3
_RENOTIFY_COOLDOWN_HOURS = 6


class WaitlistService:
    def __init__(self, waitlist_repo: WaitlistRepository, outbox_repo: OutboxRepository) -> None:
        self._waitlist = waitlist_repo
        self._outbox = outbox_repo

    async def join(
        self,
        *,
        provider_id: uuid.UUID,
        service_id: uuid.UUID,
        patient_id: uuid.UUID,
        created_by_user_id: uuid.UUID,
        date_from: datetime.date,
        date_to: datetime.date,
        preferred_delivery_modes: list[str] | None,
        preferred_location_ids: list[uuid.UUID] | None,
        preferred_time_periods: list[str] | None,
    ) -> AppointmentWaitlistEntry:
        if date_to < date_from:
            raise AppointmentError.for_code("APPOINTMENT_WAITLIST_ENTRY_INVALID", "dateTo cannot be before dateFrom.")
        entry = AppointmentWaitlistEntry(
            provider_id=provider_id,
            service_id=service_id,
            patient_id=patient_id,
            created_by_user_id=created_by_user_id,
            date_from=date_from,
            date_to=date_to,
            preferred_delivery_modes=preferred_delivery_modes,
            preferred_location_ids=[str(i) for i in preferred_location_ids] if preferred_location_ids else None,
            preferred_time_periods=preferred_time_periods,
            status="ACTIVE",
        )
        await self._waitlist.add(entry)
        return entry

    async def get_entry(self, entry_id: uuid.UUID, requested_by: uuid.UUID) -> AppointmentWaitlistEntry:
        entry = await self._waitlist.get_by_id(entry_id)
        if entry is None or entry.created_by_user_id != requested_by:
            raise AppointmentError.for_code("APPOINTMENT_WAITLIST_ENTRY_NOT_FOUND")
        return entry

    async def leave(self, entry: AppointmentWaitlistEntry) -> AppointmentWaitlistEntry:
        entry.status = "CANCELLED"
        return entry

    async def list_for_patient(self, patient_id: uuid.UUID) -> list[AppointmentWaitlistEntry]:
        return await self._waitlist.list_for_patient(patient_id)

    async def notify_matches_for_slot(
        self, *, provider_id: uuid.UUID, service_id: uuid.UUID, slot_start_at: datetime.datetime, now: datetime.datetime
    ) -> int:
        """Spec 27.3 — called when new capacity becomes available. Never
        auto-books; only notifies, within cooldown/notification limits so
        one recurring vacancy doesn't spam the same patient repeatedly.
        """
        matches = await self._waitlist.list_matching(
            provider_id=provider_id, service_id=service_id, slot_start_at=slot_start_at
        )
        notified = 0
        for entry in matches:
            if entry.notification_count >= _MAX_NOTIFICATIONS_PER_ENTRY:
                continue
            if entry.last_notified_at is not None and now - entry.last_notified_at < datetime.timedelta(
                hours=_RENOTIFY_COOLDOWN_HOURS
            ):
                continue
            entry.status = "NOTIFIED"
            entry.last_notified_at = now
            entry.notification_count += 1
            await self._outbox.enqueue(
                AppointmentEvent.WAITLIST_AVAILABILITY_FOUND,
                {
                    "waitlistEntryId": str(entry.id),
                    "providerId": str(provider_id),
                    "serviceId": str(service_id),
                    "slotStartAt": slot_start_at.isoformat(),
                    "notificationCommand": AppointmentNotification.WAITLIST_AVAILABILITY_FOUND,
                    "channel": "EMAIL",
                    # No Appointment aggregate exists to resolve a recipient
                    # from (see `outbox_dispatcher.py`'s `_deliver`) — a
                    # waitlist entry names its own recipient directly.
                    "recipientUserId": str(entry.created_by_user_id),
                },
                aggregate_id=entry.id,
                aggregate_type="AppointmentWaitlistEntry",
            )
            notified += 1
        return notified
