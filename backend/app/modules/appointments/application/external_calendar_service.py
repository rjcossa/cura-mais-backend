"""External calendar synchronisation (spec section 25)."""

from __future__ import annotations

import datetime

from app.modules.appointments.domain.models import Appointment, AppointmentExternalCalendarLink
from app.modules.appointments.domain.repositories import AppointmentRepository, ExternalCalendarRepository
from app.modules.appointments.infrastructure.calendar_adapter import CalendarProviderPort

_RETRY_BACKOFF_MINUTES = (5, 15, 60)
_EVENT_TITLE = "Health Platform Appointment"  # spec 25.2 — never clinical content


class ExternalCalendarService:
    def __init__(
        self,
        calendar_repo: ExternalCalendarRepository,
        appointment_repo: AppointmentRepository,
        calendar_adapter: CalendarProviderPort,
    ) -> None:
        self._links = calendar_repo
        self._appointments = appointment_repo
        self._calendar = calendar_adapter

    async def push_confirmed_appointment(
        self, appointment: Appointment, *, calendar_provider: str, account_reference: str | None, now: datetime.datetime
    ) -> AppointmentExternalCalendarLink:
        link = await self._links.get_for_appointment(appointment.id, calendar_provider)
        if link is None:
            link = AppointmentExternalCalendarLink(
                appointment_id=appointment.id,
                calendar_provider=calendar_provider,
                calendar_account_reference=account_reference,
                sync_status="PENDING",
            )
            await self._links.add(link)

        try:
            result = await self._calendar.create_event(
                calendar_provider=calendar_provider,
                account_reference=account_reference,
                title=_EVENT_TITLE,
                start_at=appointment.start_at,
                end_at=appointment.end_at,
            )
            link.external_event_id = result.external_event_id
            link.sync_status = "SYNCED"
            link.last_synced_at = now
            link.retry_count = 0
            link.next_retry_at = None
        except Exception as exc:  # noqa: BLE001 - sync failures must never affect the appointment itself
            self._record_failure(link, exc, now=now)
        return link

    async def update_after_reschedule(
        self, appointment: Appointment, *, now: datetime.datetime
    ) -> list[AppointmentExternalCalendarLink]:
        links = await self._links.list_for_appointment(appointment.id)
        for link in links:
            if link.sync_status != "SYNCED" or not link.external_event_id:
                continue
            try:
                await self._calendar.update_event(
                    external_event_id=link.external_event_id, start_at=appointment.start_at, end_at=appointment.end_at
                )
                link.last_synced_at = now
            except Exception as exc:  # noqa: BLE001
                self._record_failure(link, exc, now=now)
        return links

    async def cancel_after_cancellation(
        self, appointment: Appointment, *, now: datetime.datetime
    ) -> list[AppointmentExternalCalendarLink]:
        links = await self._links.list_for_appointment(appointment.id)
        for link in links:
            if not link.external_event_id:
                continue
            try:
                await self._calendar.cancel_event(external_event_id=link.external_event_id)
                link.sync_status = "CANCELLED"
                link.last_synced_at = now
            except Exception as exc:  # noqa: BLE001
                self._record_failure(link, exc, now=now)
        return links

    async def retry_failed(self, *, now: datetime.datetime) -> int:
        pending = await self._links.list_pending_retry(now=now)
        count = 0
        for link in pending:
            appointment = await self._appointments.get_by_id(link.appointment_id)
            if appointment is None:
                continue
            try:
                result = await self._calendar.create_event(
                    calendar_provider=link.calendar_provider,
                    account_reference=link.calendar_account_reference,
                    title=_EVENT_TITLE,
                    start_at=appointment.start_at,
                    end_at=appointment.end_at,
                )
                link.external_event_id = result.external_event_id
                link.sync_status = "SYNCED"
                link.last_synced_at = now
                link.retry_count = 0
                link.next_retry_at = None
                count += 1
            except Exception as exc:  # noqa: BLE001
                self._record_failure(link, exc, now=now)
        return count

    def _record_failure(self, link: AppointmentExternalCalendarLink, exc: Exception, *, now: datetime.datetime) -> None:
        link.sync_status = "FAILED"
        link.last_error_message = str(exc)[:500]
        link.retry_count += 1
        backoff = _RETRY_BACKOFF_MINUTES[min(link.retry_count - 1, len(_RETRY_BACKOFF_MINUTES) - 1)]
        link.next_retry_at = now + datetime.timedelta(minutes=backoff)
