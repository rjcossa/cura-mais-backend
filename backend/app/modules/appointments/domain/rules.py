"""Pure business rules — no repository/session/clock dependencies, so
these are trivially unit-testable without a database (spec section 37's
requirement that unit tests isolate domain logic from Postgres etc.).
Application services fetch data through repositories/adapters, then hand
plain values to these functions. Time is always passed in explicitly
(never `datetime.now()` called here) so tests can drive a fixed clock.
"""

from __future__ import annotations

import datetime
from dataclasses import dataclass
from decimal import Decimal

from app.modules.appointments.domain.enums import VIRTUAL_DELIVERY_MODES, SlotStatus

_CENTS = Decimal("0.01")

# --- Slot status derivation (spec 5.2) ---------------------------------------


def compute_slot_status(*, capacity: int, held_capacity: int, booked_capacity: int, current_status: str) -> str:
    """BLOCKED/EXPIRED/CANCELLED are set explicitly by other flows (a
    back-office block, the expiry job, a rule deactivation) and are never
    derived here. Otherwise: a slot with spare capacity is AVAILABLE
    (spec 5.2's own example — "may remain AVAILABLE while some capacity
    has been booked"); once fully consumed, BOOKED/HELD/FULL distinguish
    *how* a single-capacity slot was consumed, since that's the common
    case (most services have capacity=1). For capacity > 1, FULL is the
    catch-all once no capacity remains, since "held vs booked" isn't
    meaningfully different from a searcher's perspective there.
    """
    if current_status in {SlotStatus.BLOCKED.value, SlotStatus.EXPIRED.value, SlotStatus.CANCELLED.value}:
        return current_status

    available = capacity - held_capacity - booked_capacity
    if available > 0:
        return SlotStatus.AVAILABLE.value
    if capacity == 1:
        if booked_capacity >= capacity:
            return SlotStatus.BOOKED.value
        if held_capacity > 0:
            return SlotStatus.HELD.value
    return SlotStatus.FULL.value


# --- Cancellation policy (spec 19.5) -----------------------------------------
#
# Nothing in this codebase — Providers included — models a per-service
# cancellation policy: there's no DDL for it anywhere in the spec, and
# `provider_services` has no such columns. Rather than block booking on a
# policy source that doesn't exist, this models a single platform-wide
# default policy (configurable via `Settings`, see `api/deps.py`),
# snapshotted onto the appointment at booking time exactly as spec 19.5
# requires ("later changes ... must not retroactively alter the booked
# appointment") — a documented assumption, the same kind Providers made
# for institution-existence validation.


@dataclass(frozen=True, slots=True)
class CancellationPolicy:
    free_cancellation_hours_before: int
    late_cancellation_fee_percentage: float
    no_show_fee_percentage: float
    max_reschedule_count: int
    reschedule_notice_hours: int

    def to_snapshot(self) -> dict:
        return {
            "freeCancellationHoursBefore": self.free_cancellation_hours_before,
            "lateCancellationFeePercentage": self.late_cancellation_fee_percentage,
            "noShowFeePercentage": self.no_show_fee_percentage,
            "maxRescheduleCount": self.max_reschedule_count,
            "rescheduleNoticeHours": self.reschedule_notice_hours,
        }


@dataclass(slots=True)
class CancellationOutcome:
    fee: Decimal
    refund_amount: Decimal


def _as_decimal_percentage(value: float | int | str) -> Decimal:
    """`policy_snapshot` round-trips through JSONB, so a percentage like
    `50.0` arrives back as a Python `float` — convert via `str()` rather
    than `Decimal(value)` directly, since the latter would preserve the
    float's binary-imprecise value (e.g. `Decimal(33.3)` is not exactly
    `33.3`) instead of the decimal value it was meant to represent."""
    return Decimal(str(value))


def evaluate_cancellation(
    *,
    now: datetime.datetime,
    appointment_start_at: datetime.datetime,
    price_amount: Decimal | None,
    policy_snapshot: dict,
    canceller_type: str,
) -> CancellationOutcome:
    """Spec 19.4 step 4. Provider- and platform-initiated cancellations
    never charge the patient — spec 21.3's "Provider no-show may trigger:
    Full refund" mirrors the same principle for cancellations, since the
    patient isn't at fault; only a patient's own late cancellation incurs
    a fee.
    """
    amount = price_amount or Decimal("0.00")
    if canceller_type != "PATIENT" or amount <= 0:
        return CancellationOutcome(fee=Decimal("0.00"), refund_amount=amount)

    free_deadline = appointment_start_at - datetime.timedelta(
        hours=policy_snapshot.get("freeCancellationHoursBefore", 24)
    )
    if now <= free_deadline:
        return CancellationOutcome(fee=Decimal("0.00"), refund_amount=amount)

    fee_percentage = _as_decimal_percentage(policy_snapshot.get("lateCancellationFeePercentage", 0))
    fee = (amount * fee_percentage / 100).quantize(_CENTS)
    return CancellationOutcome(fee=fee, refund_amount=(amount - fee).quantize(_CENTS))


def evaluate_no_show_charge(*, price_amount: Decimal | None, policy_snapshot: dict) -> CancellationOutcome:
    amount = price_amount or Decimal("0.00")
    if amount <= 0:
        return CancellationOutcome(fee=Decimal("0.00"), refund_amount=Decimal("0.00"))
    fee_percentage = _as_decimal_percentage(policy_snapshot.get("noShowFeePercentage", 0))
    fee = (amount * fee_percentage / 100).quantize(_CENTS)
    return CancellationOutcome(fee=fee, refund_amount=(amount - fee).quantize(_CENTS))


# --- Patient age eligibility (booking validation list, spec section 13) -----


def is_patient_age_allowed(
    *,
    date_of_birth: datetime.date | None,
    minimum_age: int | None,
    maximum_age: int | None,
    reference_date: datetime.date,
) -> bool:
    if minimum_age is None and maximum_age is None:
        return True
    if date_of_birth is None:
        return False  # can't verify eligibility without a birth date — fail closed, not open.

    age = (
        reference_date.year
        - date_of_birth.year
        - ((reference_date.month, reference_date.day) < (date_of_birth.month, date_of_birth.day))
    )
    if minimum_age is not None and age < minimum_age:
        return False
    if maximum_age is not None and age > maximum_age:
        return False
    return True


# --- Check-in window (spec 20.1) ---------------------------------------------

DEFAULT_VIRTUAL_CHECKIN_MINUTES_BEFORE = 15
DEFAULT_IN_PERSON_CHECKIN_MINUTES_BEFORE = 30


def compute_check_in_opens_at(*, start_at: datetime.datetime, delivery_mode: str) -> datetime.datetime:
    minutes = (
        DEFAULT_VIRTUAL_CHECKIN_MINUTES_BEFORE
        if delivery_mode in VIRTUAL_DELIVERY_MODES
        else DEFAULT_IN_PERSON_CHECKIN_MINUTES_BEFORE
    )
    return start_at - datetime.timedelta(minutes=minutes)


# --- No-show grace period (spec 21.1/21.2) -----------------------------------


def is_no_show_grace_period_elapsed(*, start_at: datetime.datetime, now: datetime.datetime, grace_minutes: int) -> bool:
    return now >= start_at + datetime.timedelta(minutes=grace_minutes)
