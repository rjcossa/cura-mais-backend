"""Provider availability-rule management (spec section 8)."""

from __future__ import annotations

import datetime
import uuid

from app.modules.appointments.domain.enums import VIRTUAL_DELIVERY_MODES, AvailabilityRuleStatus
from app.modules.appointments.domain.events import AppointmentEvent
from app.modules.appointments.domain.exceptions import AppointmentError
from app.modules.appointments.domain.models import ProviderAvailabilityRule
from app.modules.appointments.domain.repositories import (
    AvailabilityRuleRepository,
    OutboxRepository,
    SlotRepository,
)
from app.modules.appointments.infrastructure.providers_adapter import ProvidersAdapter
from app.modules.appointments.infrastructure.timezone_utils import resolve_timezone


class AvailabilityRuleService:
    def __init__(
        self,
        rule_repo: AvailabilityRuleRepository,
        slot_repo: SlotRepository,
        providers: ProvidersAdapter,
        outbox_repo: OutboxRepository,
    ) -> None:
        self._rules = rule_repo
        self._slots = slot_repo
        self._providers = providers
        self._outbox = outbox_repo

    async def create_rule(
        self,
        *,
        provider_id: uuid.UUID,
        service_id: uuid.UUID,
        delivery_mode: str | None,
        location_id: uuid.UUID | None,
        timezone: str,
        days_of_week: list[str],
        local_start_time: datetime.time,
        local_end_time: datetime.time,
        effective_from: datetime.date,
        effective_until: datetime.date | None,
        slot_duration_minutes: int,
        buffer_before_minutes: int,
        buffer_after_minutes: int,
        minimum_booking_notice_minutes: int,
        maximum_advance_booking_days: int,
        capacity: int,
    ) -> ProviderAvailabilityRule:
        await self._validate_service_and_location(
            provider_id=provider_id, service_id=service_id, delivery_mode=delivery_mode, location_id=location_id
        )
        resolve_timezone(timezone)

        if local_end_time <= local_start_time:
            raise AppointmentError.for_code("AVAILABILITY_RULE_INVALID", "The end time must be after the start time.")
        if effective_until is not None and effective_until < effective_from:
            raise AppointmentError.for_code(
                "AVAILABILITY_RULE_INVALID", "The effective end date cannot be before the start date."
            )
        if not 5 <= slot_duration_minutes <= 480:
            raise AppointmentError.for_code(
                "AVAILABILITY_RULE_INVALID", "The slot duration must be between 5 and 480 minutes."
            )
        window_minutes = (
            local_end_time.hour * 60 + local_end_time.minute - (local_start_time.hour * 60 + local_start_time.minute)
        )
        if slot_duration_minutes + buffer_before_minutes + buffer_after_minutes > window_minutes:
            raise AppointmentError.for_code(
                "AVAILABILITY_RULE_INVALID",
                "The slot duration and buffers do not fit within the availability interval.",
            )
        if not 1 <= capacity <= 1000:
            raise AppointmentError.for_code("AVAILABILITY_RULE_INVALID", "Capacity must be between 1 and 1000.")
        if not days_of_week:
            raise AppointmentError.for_code("AVAILABILITY_RULE_INVALID", "At least one day of week is required.")

        await self._reject_overlap(
            provider_id=provider_id,
            service_id=service_id,
            delivery_mode=delivery_mode,
            location_id=location_id,
            days_of_week=days_of_week,
            local_start_time=local_start_time,
            local_end_time=local_end_time,
            effective_from=effective_from,
            effective_until=effective_until,
        )

        rule = ProviderAvailabilityRule(
            provider_id=provider_id,
            service_id=service_id,
            location_id=location_id,
            delivery_mode=delivery_mode,
            timezone=timezone,
            days_of_week=days_of_week,
            local_start_time=local_start_time,
            local_end_time=local_end_time,
            effective_from=effective_from,
            effective_until=effective_until,
            slot_duration_minutes=slot_duration_minutes,
            buffer_before_minutes=buffer_before_minutes,
            buffer_after_minutes=buffer_after_minutes,
            minimum_booking_notice_minutes=minimum_booking_notice_minutes,
            maximum_advance_booking_days=maximum_advance_booking_days,
            capacity=capacity,
            status=AvailabilityRuleStatus.ACTIVE.value,
        )
        await self._rules.add(rule)

        await self._outbox.enqueue(
            AppointmentEvent.RULE_CREATED,
            {"ruleId": str(rule.id), "providerId": str(provider_id), "generateSlots": True},
            aggregate_id=rule.id,
        )
        return rule

    async def _validate_service_and_location(
        self, *, provider_id: uuid.UUID, service_id: uuid.UUID, delivery_mode: str | None, location_id: uuid.UUID | None
    ) -> None:
        if not await self._providers.is_provider_bookable(provider_id):
            # A DRAFT provider building out a schedule before publication is
            # normal — only reject if the provider doesn't exist at all.
            provider = await self._providers.get_provider(provider_id)
            if provider is None:
                raise AppointmentError.for_code("APPOINTMENT_PROVIDER_NOT_BOOKABLE", "The provider was not found.")

        service = await self._providers.get_service(service_id)
        if service is None or service.provider_id != provider_id:
            raise AppointmentError.for_code(
                "APPOINTMENT_SERVICE_NOT_ACTIVE", "The service was not found for this provider."
            )
        if delivery_mode is not None and delivery_mode not in service.delivery_modes:
            raise AppointmentError.for_code(
                "APPOINTMENT_DELIVERY_MODE_INVALID", "This delivery mode is not supported by the selected service."
            )

        needs_location = delivery_mode is not None and delivery_mode not in VIRTUAL_DELIVERY_MODES
        if needs_location and location_id is None:
            raise AppointmentError.for_code(
                "APPOINTMENT_LOCATION_INVALID", "A location is required for this delivery mode."
            )
        if location_id is not None:
            locations = await self._providers.get_provider_locations(provider_id)
            if not any(loc.id == location_id for loc in locations):
                raise AppointmentError.for_code(
                    "APPOINTMENT_LOCATION_INVALID", "This location does not belong to the provider."
                )

    async def _reject_overlap(
        self,
        *,
        provider_id: uuid.UUID,
        service_id: uuid.UUID,
        delivery_mode: str | None,
        location_id: uuid.UUID | None,
        days_of_week: list[str],
        local_start_time: datetime.time,
        local_end_time: datetime.time,
        effective_from: datetime.date,
        effective_until: datetime.date | None,
        exclude_rule_id: uuid.UUID | None = None,
    ) -> None:
        existing = await self._rules.list_for_provider(
            provider_id, status=AvailabilityRuleStatus.ACTIVE.value, service_id=service_id, location_id=location_id
        )
        for other in existing:
            if exclude_rule_id is not None and other.id == exclude_rule_id:
                continue
            if delivery_mode is not None and other.delivery_mode not in (None, delivery_mode):
                continue
            if not set(other.days_of_week) & set(days_of_week):
                continue
            if other.local_start_time >= local_end_time or other.local_end_time <= local_start_time:
                continue
            other_until = other.effective_until or datetime.date.max
            this_until = effective_until or datetime.date.max
            if other.effective_from > this_until or other_until < effective_from:
                continue
            raise AppointmentError.for_code(
                "AVAILABILITY_RULE_OVERLAP", "This rule overlaps with an existing availability rule."
            )

    async def list_rules(
        self,
        provider_id: uuid.UUID,
        *,
        status: str | None = None,
        service_id: uuid.UUID | None = None,
        delivery_mode: str | None = None,
        location_id: uuid.UUID | None = None,
        effective_on: datetime.date | None = None,
    ) -> list[ProviderAvailabilityRule]:
        return await self._rules.list_for_provider(
            provider_id,
            status=status,
            service_id=service_id,
            delivery_mode=delivery_mode,
            location_id=location_id,
            effective_on=effective_on,
        )

    async def get_rule(self, rule_id: uuid.UUID, provider_id: uuid.UUID) -> ProviderAvailabilityRule:
        rule = await self._rules.get_by_id(rule_id)
        if rule is None or rule.provider_id != provider_id:
            raise AppointmentError.for_code("AVAILABILITY_RULE_NOT_FOUND")
        return rule

    async def update_rule(
        self, rule: ProviderAvailabilityRule, *, updates: dict, expected_version: int
    ) -> ProviderAvailabilityRule:
        if rule.version != expected_version:
            raise AppointmentError.for_code("APPOINTMENT_VERSION_CONFLICT")
        if rule.status == AvailabilityRuleStatus.ARCHIVED.value:
            raise AppointmentError.for_code("AVAILABILITY_RULE_NOT_EDITABLE")

        for field, value in updates.items():
            setattr(rule, field, value)

        if rule.local_end_time <= rule.local_start_time:
            raise AppointmentError.for_code("AVAILABILITY_RULE_INVALID", "The end time must be after the start time.")
        if rule.effective_until is not None and rule.effective_until < rule.effective_from:
            raise AppointmentError.for_code(
                "AVAILABILITY_RULE_INVALID", "The effective end date cannot be before the start date."
            )

        # Changes affecting future generation require regeneration (spec
        # 8.4) — booked/held slots are untouched (`slot_generation_service`
        # only ever creates/cancels *unbooked* slots), so it's always safe
        # to just re-run generation for this rule's remaining window.
        await self._outbox.enqueue(
            AppointmentEvent.RULE_UPDATED,
            {"ruleId": str(rule.id), "providerId": str(rule.provider_id), "regenerate": True},
            aggregate_id=rule.id,
        )
        return rule

    async def deactivate_rule(
        self, rule: ProviderAvailabilityRule, *, now: datetime.datetime
    ) -> ProviderAvailabilityRule:
        rule.status = AvailabilityRuleStatus.INACTIVE.value

        future_slots = await self._slots.list_unbooked_future_for_rule(rule.id, after=now)
        for slot in future_slots:
            slot.status = "CANCELLED"
        await self._slots.flush()

        await self._outbox.enqueue(
            AppointmentEvent.RULE_DEACTIVATED,
            {"ruleId": str(rule.id), "providerId": str(rule.provider_id), "cancelledSlots": len(future_slots)},
            aggregate_id=rule.id,
        )
        await self._outbox.enqueue(
            AppointmentEvent.AVAILABILITY_CHANGED,
            {"providerId": str(rule.provider_id), "ruleId": str(rule.id)},
            aggregate_id=rule.id,
        )
        return rule

    async def archive_rule(self, rule: ProviderAvailabilityRule) -> ProviderAvailabilityRule:
        if rule.status not in {AvailabilityRuleStatus.INACTIVE.value, AvailabilityRuleStatus.EXPIRED.value}:
            raise AppointmentError.for_code(
                "AVAILABILITY_RULE_NOT_EDITABLE", "Only inactive or expired rules may be archived."
            )
        rule.status = AvailabilityRuleStatus.ARCHIVED.value
        return rule
