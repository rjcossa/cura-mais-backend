"""Provider availability-rule management (spec section 8)."""

from __future__ import annotations

import datetime
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.core.config import get_settings
from app.core.envelope import ErrorEnvelope, success
from app.core.exceptions import PermissionDeniedError
from app.modules.appointments.api.deps import (
    CurrentAuth,
    CurrentProviderId,
    DbSession,
    flush_and_refresh,
    get_availability_rule_service,
    get_slot_generation_service,
)
from app.modules.appointments.application.availability_rule_service import AvailabilityRuleService
from app.modules.appointments.application.schemas import (
    AvailabilityRuleOut,
    CreateAvailabilityRuleRequest,
    UpdateAvailabilityRuleRequest,
)
from app.modules.appointments.application.slot_generation_service import SlotGenerationService
from app.modules.identity.domain.enums import PermissionCode

router = APIRouter(
    prefix="/appointments/provider/availability-rules",
    tags=["Appointments — Provider Schedule"],
    responses={401: {"model": ErrorEnvelope}, 403: {"model": ErrorEnvelope}},
)


def _require(auth: CurrentAuth, code: str) -> None:
    if code not in auth.claims.permissions:
        raise PermissionDeniedError()


def _out(rule) -> dict:
    return AvailabilityRuleOut.model_validate(rule, from_attributes=True).model_dump(by_alias=True, mode="json")


@router.post("", summary="Create an availability rule")
async def create_rule(
    body: CreateAvailabilityRuleRequest,
    auth: CurrentAuth,
    provider_id: CurrentProviderId,
    db: DbSession,
    service: Annotated[AvailabilityRuleService, Depends(get_availability_rule_service)],
    generation: Annotated[SlotGenerationService, Depends(get_slot_generation_service)],
):
    _require(auth, PermissionCode.PROVIDER_AVAILABILITY_MANAGE_SELF.value)
    rule = await service.create_rule(
        provider_id=provider_id,
        service_id=body.service_id,
        delivery_mode=body.delivery_mode,
        location_id=body.location_id,
        timezone=body.timezone,
        days_of_week=body.days_of_week,
        local_start_time=body.local_start_time,
        local_end_time=body.local_end_time,
        effective_from=body.effective_from,
        effective_until=body.effective_until,
        slot_duration_minutes=body.slot_duration_minutes,
        buffer_before_minutes=body.buffer_before_minutes,
        buffer_after_minutes=body.buffer_after_minutes,
        minimum_booking_notice_minutes=body.minimum_booking_notice_minutes,
        maximum_advance_booking_days=body.maximum_advance_booking_days,
        capacity=body.capacity,
    )
    now = datetime.datetime.now(datetime.UTC)
    await generation.generate_for_rule(
        rule, now=now, window_days=get_settings().appointment_slot_generation_window_days
    )
    await flush_and_refresh(db, rule)
    return success(
        {
            "id": str(rule.id),
            "status": rule.status,
            "slotsGeneratedUntil": rule.slots_generated_until.isoformat() if rule.slots_generated_until else None,
        }
    )


@router.get("", summary="List the current provider's availability rules")
async def list_rules(
    auth: CurrentAuth,
    provider_id: CurrentProviderId,
    service: Annotated[AvailabilityRuleService, Depends(get_availability_rule_service)],
    status: str | None = None,
    service_id: uuid.UUID | None = Query(default=None, alias="serviceId"),
    delivery_mode: str | None = Query(default=None, alias="deliveryMode"),
    location_id: uuid.UUID | None = Query(default=None, alias="locationId"),
    effective_on: datetime.date | None = Query(default=None, alias="effectiveOn"),
):
    _require(auth, PermissionCode.PROVIDER_AVAILABILITY_MANAGE_SELF.value)
    rules = await service.list_rules(
        provider_id,
        status=status,
        service_id=service_id,
        delivery_mode=delivery_mode,
        location_id=location_id,
        effective_on=effective_on,
    )
    return success([_out(r) for r in rules])


@router.get("/{rule_id}", summary="Get an availability rule")
async def get_rule(
    rule_id: uuid.UUID,
    auth: CurrentAuth,
    provider_id: CurrentProviderId,
    service: Annotated[AvailabilityRuleService, Depends(get_availability_rule_service)],
):
    _require(auth, PermissionCode.PROVIDER_AVAILABILITY_MANAGE_SELF.value)
    rule = await service.get_rule(rule_id, provider_id)
    return success(_out(rule))


@router.patch("/{rule_id}", summary="Update an availability rule")
async def update_rule(
    rule_id: uuid.UUID,
    body: UpdateAvailabilityRuleRequest,
    auth: CurrentAuth,
    provider_id: CurrentProviderId,
    db: DbSession,
    service: Annotated[AvailabilityRuleService, Depends(get_availability_rule_service)],
    generation: Annotated[SlotGenerationService, Depends(get_slot_generation_service)],
):
    _require(auth, PermissionCode.PROVIDER_AVAILABILITY_MANAGE_SELF.value)
    rule = await service.get_rule(rule_id, provider_id)
    updates = body.model_dump(exclude={"version"}, exclude_unset=True)
    rule = await service.update_rule(rule, updates=updates, expected_version=body.version)
    now = datetime.datetime.now(datetime.UTC)
    await generation.generate_for_rule(
        rule, now=now, window_days=get_settings().appointment_slot_generation_window_days
    )
    await flush_and_refresh(db, rule)
    return success(_out(rule))


@router.post("/{rule_id}/deactivate", summary="Deactivate an availability rule")
async def deactivate_rule(
    rule_id: uuid.UUID,
    auth: CurrentAuth,
    provider_id: CurrentProviderId,
    db: DbSession,
    service: Annotated[AvailabilityRuleService, Depends(get_availability_rule_service)],
):
    _require(auth, PermissionCode.PROVIDER_AVAILABILITY_MANAGE_SELF.value)
    rule = await service.get_rule(rule_id, provider_id)
    rule = await service.deactivate_rule(rule, now=datetime.datetime.now(datetime.UTC))
    await flush_and_refresh(db, rule)
    return success(_out(rule))


@router.post("/{rule_id}/archive", summary="Archive an availability rule")
async def archive_rule(
    rule_id: uuid.UUID,
    auth: CurrentAuth,
    provider_id: CurrentProviderId,
    db: DbSession,
    service: Annotated[AvailabilityRuleService, Depends(get_availability_rule_service)],
):
    _require(auth, PermissionCode.PROVIDER_AVAILABILITY_MANAGE_SELF.value)
    rule = await service.get_rule(rule_id, provider_id)
    rule = await service.archive_rule(rule)
    await flush_and_refresh(db, rule)
    return success(_out(rule))
