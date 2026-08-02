"""Appointment-slot generation (spec section 10).

`AvailabilityRuleService.create_rule` requires a concrete `service_id` and
`delivery_mode` even though the DDL allows both to be NULL — a rule
without either has no well-defined slot duration/booking target to
generate against (`appointment_slots.service_id`/`delivery_mode` are both
`NOT NULL`), so this service always generates against one concrete
service+mode, never fanning a single rule out across a service's several
supported delivery modes. Documented in `availability_rule_service.py`.
"""

from __future__ import annotations

import datetime

from app.modules.appointments.domain.enums import ACTIVE_APPOINTMENT_STATUSES
from app.modules.appointments.domain.events import AppointmentEvent
from app.modules.appointments.domain.exceptions import AppointmentError
from app.modules.appointments.domain.models import (
    AppointmentSlot,
    ProviderAvailabilityException,
    ProviderAvailabilityRule,
)
from app.modules.appointments.domain.repositories import (
    AppointmentRepository,
    AvailabilityExceptionRepository,
    AvailabilityRuleRepository,
    OutboxRepository,
    SlotRepository,
)
from app.modules.appointments.infrastructure.timezone_utils import local_to_utc, resolve_timezone

_WEEKDAY_NAMES = ["MONDAY", "TUESDAY", "WEDNESDAY", "THURSDAY", "FRIDAY", "SATURDAY", "SUNDAY"]
_BLOCKING_EXCEPTION_TYPES = frozenset(
    {"UNAVAILABLE", "LEAVE", "PUBLIC_HOLIDAY", "INSTITUTION_CLOSURE", "ADMINISTRATIVE_BLOCK", "EXTERNAL_CALENDAR_BUSY"}
)


class SlotGenerationService:
    def __init__(
        self,
        slot_repo: SlotRepository,
        rule_repo: AvailabilityRuleRepository,
        exception_repo: AvailabilityExceptionRepository,
        appointment_repo: AppointmentRepository,
        outbox_repo: OutboxRepository,
    ) -> None:
        self._slots = slot_repo
        self._rules = rule_repo
        self._exceptions = exception_repo
        self._appointments = appointment_repo
        self._outbox = outbox_repo

    async def generate_for_rule(
        self, rule: ProviderAvailabilityRule, *, now: datetime.datetime, window_days: int
    ) -> int:
        if rule.status != "ACTIVE" or rule.service_id is None or rule.delivery_mode is None:
            return 0

        zone = resolve_timezone(rule.timezone)
        today_local = now.astimezone(zone).date()

        window_end = today_local + datetime.timedelta(days=window_days)
        if rule.effective_until is not None:
            window_end = min(window_end, rule.effective_until)
        start_date = max(today_local, rule.effective_from)
        if start_date > window_end:
            rule.slots_generated_until = start_date
            return 0

        exceptions = await self._exceptions.list_active_overlapping(
            rule.provider_id,
            datetime.datetime.combine(start_date, datetime.time.min, tzinfo=datetime.UTC),
            datetime.datetime.combine(window_end + datetime.timedelta(days=1), datetime.time.min, tzinfo=datetime.UTC),
        )

        range_start = datetime.datetime.combine(start_date, datetime.time.min, tzinfo=datetime.UTC)
        range_end = datetime.datetime.combine(
            window_end + datetime.timedelta(days=1), datetime.time.min, tzinfo=datetime.UTC
        )
        existing_slots = await self._slots.search(
            provider_id=rule.provider_id,
            service_id=rule.service_id,
            date_from=range_start,
            date_to=range_end,
            delivery_mode=rule.delivery_mode,
            location_id=rule.location_id,
        )
        existing_keys = {(s.start_at, s.end_at) for s in existing_slots if s.location_id == rule.location_id}

        conflicting_appointments = await self._appointments.list_for_provider(
            rule.provider_id, date_from=range_start, date_to=range_end, status=list(ACTIVE_APPOINTMENT_STATUSES)
        )

        created = 0
        day = start_date
        while day <= window_end:
            if _WEEKDAY_NAMES[day.weekday()] in rule.days_of_week:
                created += await self._generate_day(
                    rule, day, zone, now, exceptions, existing_keys, conflicting_appointments
                )
            day += datetime.timedelta(days=1)

        rule.slots_generated_until = window_end
        if created:
            await self._outbox.enqueue(
                AppointmentEvent.SLOTS_GENERATED,
                {"ruleId": str(rule.id), "providerId": str(rule.provider_id), "slotsCreated": created},
                aggregate_id=rule.id,
            )
        return created

    async def _generate_day(
        self,
        rule: ProviderAvailabilityRule,
        day: datetime.date,
        zone,
        now: datetime.datetime,
        exceptions: list[ProviderAvailabilityException],
        existing_keys: set[tuple[datetime.datetime, datetime.datetime]],
        conflicting_appointments: list,
    ) -> int:
        created = 0
        cursor_local = datetime.datetime.combine(day, rule.local_start_time)
        end_local = datetime.datetime.combine(day, rule.local_end_time)
        step = datetime.timedelta(
            minutes=rule.slot_duration_minutes + rule.buffer_before_minutes + rule.buffer_after_minutes
        )
        slot_span = datetime.timedelta(minutes=rule.slot_duration_minutes)
        max_advance = now + datetime.timedelta(days=rule.maximum_advance_booking_days)

        while cursor_local + datetime.timedelta(minutes=rule.buffer_before_minutes) + slot_span <= end_local:
            slot_start_local = cursor_local + datetime.timedelta(minutes=rule.buffer_before_minutes)
            slot_end_local = slot_start_local + slot_span
            try:
                slot_start_utc = local_to_utc(slot_start_local, rule.timezone)
                slot_end_utc = local_to_utc(slot_end_local, rule.timezone)
            except AppointmentError:
                cursor_local += step
                continue  # ambiguous/nonexistent local time for this one slot — skip it, don't fail the batch.

            if (slot_start_utc, slot_end_utc) in existing_keys:
                cursor_local += step
                continue

            if self._is_blocked(rule, slot_start_utc, slot_end_utc, exceptions):
                cursor_local += step
                continue

            booking_closes_at = slot_start_utc - datetime.timedelta(minutes=rule.minimum_booking_notice_minutes)
            if booking_closes_at <= now or slot_start_utc > max_advance:
                cursor_local += step
                continue

            if any(a.start_at < slot_end_utc and a.end_at > slot_start_utc for a in conflicting_appointments):
                cursor_local += step
                continue

            slot = AppointmentSlot(
                provider_id=rule.provider_id,
                service_id=rule.service_id,
                location_id=rule.location_id,
                delivery_mode=rule.delivery_mode,
                availability_rule_id=rule.id,
                start_at=slot_start_utc,
                end_at=slot_end_utc,
                provider_timezone=rule.timezone,
                capacity=rule.capacity,
                booking_closes_at=booking_closes_at,
                status="AVAILABLE",
            )
            await self._slots.add(slot)
            existing_keys.add((slot_start_utc, slot_end_utc))
            created += 1
            cursor_local += step
        return created

    def _is_blocked(
        self,
        rule: ProviderAvailabilityRule,
        slot_start_utc: datetime.datetime,
        slot_end_utc: datetime.datetime,
        exceptions: list[ProviderAvailabilityException],
    ) -> bool:
        for exc in exceptions:
            if exc.exception_type not in _BLOCKING_EXCEPTION_TYPES:
                continue
            if exc.service_id is not None and exc.service_id != rule.service_id:
                continue
            if exc.delivery_mode is not None and exc.delivery_mode != rule.delivery_mode:
                continue
            if exc.location_id is not None and exc.location_id != rule.location_id:
                continue
            if exc.start_at < slot_end_utc and exc.end_at > slot_start_utc:
                return True
        return False

    async def generate_for_exception(self, exception: ProviderAvailabilityException) -> int:
        """Spec 9.1's "additional availability" — an `AVAILABLE_OVERRIDE`
        exception generates its own slots directly (no local-time
        conversion needed; `start_at`/`end_at` are already UTC).
        """
        if exception.exception_type != "AVAILABLE_OVERRIDE" or not exception.active:
            return 0
        if exception.service_id is None or exception.delivery_mode is None:
            return 0

        duration = exception.slot_duration_minutes or 30
        capacity = exception.capacity or 1
        step = datetime.timedelta(minutes=duration)

        created = 0
        cursor = exception.start_at
        while cursor + step <= exception.end_at:
            slot_end = cursor + step
            existing = await self._slots.find_by_identity(
                provider_id=exception.provider_id,
                service_id=exception.service_id,
                delivery_mode=exception.delivery_mode,
                location_id=exception.location_id,
                start_at=cursor,
                end_at=slot_end,
            )
            if existing is None:
                slot = AppointmentSlot(
                    provider_id=exception.provider_id,
                    service_id=exception.service_id,
                    location_id=exception.location_id,
                    delivery_mode=exception.delivery_mode,
                    availability_exception_id=exception.id,
                    start_at=cursor,
                    end_at=slot_end,
                    provider_timezone=exception.timezone,
                    capacity=capacity,
                    status="AVAILABLE",
                )
                await self._slots.add(slot)
                created += 1
            cursor += step

        if created:
            await self._outbox.enqueue(
                AppointmentEvent.SLOTS_GENERATED,
                {"exceptionId": str(exception.id), "providerId": str(exception.provider_id), "slotsCreated": created},
                aggregate_id=exception.id,
            )
        return created

    async def ensure_generated_for_provider(
        self, provider_id, *, through_date: datetime.date, now: datetime.datetime
    ) -> None:
        """Spec 10.1 — on-demand generation when a search reaches beyond
        the currently-generated window.
        """
        rules = await self._rules.list_for_provider(provider_id, status="ACTIVE")
        for rule in rules:
            if rule.slots_generated_until is None or rule.slots_generated_until < through_date:
                window_days = max((through_date - now.date()).days + 1, 1)
                await self.generate_for_rule(rule, now=now, window_days=window_days)

    async def run_rolling_generation(self, *, now: datetime.datetime, window_days: int) -> int:
        """Spec 10.1's scheduled background process — refreshes every
        active rule's window daily.
        """
        target = now.date() + datetime.timedelta(days=window_days)
        rules = await self._rules.list_active_needing_generation(target)
        total = 0
        for rule in rules:
            total += await self.generate_for_rule(rule, now=now, window_days=window_days)
        return total
