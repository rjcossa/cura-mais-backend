"""Slot-hold management (spec sections 12, 33.1, 33.3)."""

from __future__ import annotations

import datetime
import hashlib
import hmac
import secrets
import uuid

from app.core.config import Settings
from app.modules.appointments.domain.enums import HoldStatus
from app.modules.appointments.domain.events import AppointmentEvent
from app.modules.appointments.domain.exceptions import AppointmentError
from app.modules.appointments.domain.models import AppointmentSlotHold
from app.modules.appointments.domain.repositories import HoldRepository, OutboxRepository, SlotRepository
from app.modules.appointments.domain.rules import compute_slot_status


def _hash_token(token: str, pepper: str) -> str:
    return hmac.new(pepper.encode(), token.encode(), hashlib.sha256).hexdigest()


def verify_hold_token(hold: AppointmentSlotHold, token: str, pepper: str) -> bool:
    return hmac.compare_digest(hold.hold_token_hash, _hash_token(token, pepper))


class SlotHoldService:
    def __init__(
        self, hold_repo: HoldRepository, slot_repo: SlotRepository, outbox_repo: OutboxRepository, settings: Settings
    ) -> None:
        self._holds = hold_repo
        self._slots = slot_repo
        self._outbox = outbox_repo
        self._settings = settings

    async def create_hold(
        self,
        *,
        slot_id: uuid.UUID,
        booking_user_id: uuid.UUID,
        patient_id: uuid.UUID,
        participant_count: int,
        idempotency_key: str | None,
        now: datetime.datetime,
    ) -> tuple[AppointmentSlotHold, str | None]:
        if idempotency_key:
            existing = await self._holds.find_by_idempotency_key(booking_user_id, idempotency_key)
            if existing is not None and existing.status == HoldStatus.ACTIVE.value and existing.expires_at > now:
                # Route-level Idempotency-Key handling (`app.core.idempotency`)
                # already replays the *exact* original HTTP response —
                # including the one-time token — for a genuine retry. This
                # is a defensive backstop for direct callers of this
                # service; the raw token can't be recovered here since only
                # its hash is persisted (spec 12.3: "hold tokens must be
                # stored as hashes").
                return existing, None

        active_count = await self._holds.count_active_for_user(booking_user_id, now=now)
        if active_count >= self._settings.appointment_max_active_holds_per_user:
            raise AppointmentError.for_code("APPOINTMENT_ACTIVE_HOLD_LIMIT_REACHED")

        slot = await self._slots.get_by_id_for_update(slot_id)
        if slot is None:
            raise AppointmentError.for_code("APPOINTMENT_SLOT_NOT_FOUND")
        if slot.status == "EXPIRED":
            raise AppointmentError.for_code("APPOINTMENT_SLOT_EXPIRED")
        if slot.status in {"CANCELLED", "BLOCKED"}:
            raise AppointmentError.for_code("APPOINTMENT_SLOT_NOT_AVAILABLE")
        if slot.booking_closes_at is not None and slot.booking_closes_at <= now:
            raise AppointmentError.for_code("APPOINTMENT_SLOT_EXPIRED")

        available = slot.capacity - slot.held_capacity - slot.booked_capacity
        if available < participant_count:
            raise AppointmentError.for_code("APPOINTMENT_SLOT_FULL")

        slot.held_capacity += participant_count
        slot.status = compute_slot_status(
            capacity=slot.capacity,
            held_capacity=slot.held_capacity,
            booked_capacity=slot.booked_capacity,
            current_status=slot.status,
        )
        await self._slots.flush()

        token = secrets.token_urlsafe(32)
        expires_at = now + datetime.timedelta(minutes=self._settings.appointment_hold_duration_minutes)
        hold = AppointmentSlotHold(
            slot_id=slot.id,
            booking_user_id=booking_user_id,
            patient_id=patient_id,
            participant_count=participant_count,
            hold_token_hash=_hash_token(token, self._settings.token_hash_pepper),
            idempotency_key=idempotency_key,
            status=HoldStatus.ACTIVE.value,
            expires_at=expires_at,
        )
        await self._holds.add(hold)

        await self._outbox.enqueue(
            AppointmentEvent.SLOT_HELD,
            {"holdId": str(hold.id), "slotId": str(slot.id), "bookingUserId": str(booking_user_id)},
            aggregate_id=hold.id,
            aggregate_type="AppointmentSlotHold",
        )
        return hold, token

    async def release_hold(
        self, hold: AppointmentSlotHold, *, requested_by: uuid.UUID, now: datetime.datetime
    ) -> AppointmentSlotHold:
        if hold.booking_user_id != requested_by:
            raise AppointmentError.for_code("APPOINTMENT_HOLD_OWNERSHIP_INVALID")
        if hold.status != HoldStatus.ACTIVE.value:
            return hold  # already released/consumed/expired — idempotent no-op.

        slot = await self._slots.get_by_id_for_update(hold.slot_id)
        hold.status = HoldStatus.RELEASED.value
        hold.released_at = now
        if slot is not None:
            slot.held_capacity = max(0, slot.held_capacity - hold.participant_count)
            slot.status = compute_slot_status(
                capacity=slot.capacity,
                held_capacity=slot.held_capacity,
                booked_capacity=slot.booked_capacity,
                current_status=slot.status,
            )
            await self._slots.flush()
        return hold

    async def get_hold(self, hold_id: uuid.UUID) -> AppointmentSlotHold:
        hold = await self._holds.get_by_id(hold_id)
        if hold is None:
            raise AppointmentError.for_code("APPOINTMENT_HOLD_NOT_FOUND")
        return hold

    async def process_expired_holds(self, *, now: datetime.datetime) -> int:
        """Spec 33.3 expiry processor."""
        expired = await self._holds.list_expired(now=now)
        count = 0
        for hold in expired:
            slot = await self._slots.get_by_id_for_update(hold.slot_id)
            hold.status = HoldStatus.EXPIRED.value
            if slot is not None:
                slot.held_capacity = max(0, slot.held_capacity - hold.participant_count)
                slot.status = compute_slot_status(
                    capacity=slot.capacity,
                    held_capacity=slot.held_capacity,
                    booked_capacity=slot.booked_capacity,
                    current_status=slot.status,
                )
                await self._slots.flush()
            await self._outbox.enqueue(
                AppointmentEvent.SLOT_HOLD_EXPIRED,
                {"holdId": str(hold.id), "slotId": str(hold.slot_id)},
                aggregate_id=hold.id,
                aggregate_type="AppointmentSlotHold",
            )
            count += 1
        return count
