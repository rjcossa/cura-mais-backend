"""Enum value sets for the Appointments module (spec sections 4-5, 15,
28). Plain `str, Enum` classes, same convention as every other module's
`domain/enums.py` — values are transcribed directly from the spec's CHECK
constraints (section 28) so the Python-side and database-side
vocabularies never drift apart.

`DeliveryMode` is intentionally its own copy rather than an import from
`app.modules.providers.domain.enums` — this module's domain layer stays
self-contained and doesn't depend on another module's domain code, the
same boundary discipline Providers/Onboarding already keep.
"""

from __future__ import annotations

from enum import Enum


class DeliveryMode(str, Enum):
    """Spec section 1 / 28.1 `delivery_mode` check."""

    VIDEO = "VIDEO"
    AUDIO = "AUDIO"
    SECURE_CHAT = "SECURE_CHAT"
    IN_PERSON = "IN_PERSON"
    HOME_VISIT = "HOME_VISIT"
    GROUP_SESSION = "GROUP_SESSION"


VIRTUAL_DELIVERY_MODES: frozenset[str] = frozenset(
    {DeliveryMode.VIDEO.value, DeliveryMode.AUDIO.value, DeliveryMode.SECURE_CHAT.value}
)


class AvailabilityRuleStatus(str, Enum):
    """Spec 5.1."""

    DRAFT = "DRAFT"
    ACTIVE = "ACTIVE"
    INACTIVE = "INACTIVE"
    EXPIRED = "EXPIRED"
    ARCHIVED = "ARCHIVED"


class AvailabilityExceptionType(str, Enum):
    """Spec 4.2 / 28.2 `exception_type` check."""

    UNAVAILABLE = "UNAVAILABLE"
    AVAILABLE_OVERRIDE = "AVAILABLE_OVERRIDE"
    LEAVE = "LEAVE"
    PUBLIC_HOLIDAY = "PUBLIC_HOLIDAY"
    INSTITUTION_CLOSURE = "INSTITUTION_CLOSURE"
    ADMINISTRATIVE_BLOCK = "ADMINISTRATIVE_BLOCK"
    EXTERNAL_CALENDAR_BUSY = "EXTERNAL_CALENDAR_BUSY"


# Exception types that add availability rather than remove it (spec 9.1
# generation step 7 "add available overrides" vs step 6 "remove
# unavailable exceptions").
ADDITIVE_EXCEPTION_TYPES: frozenset[str] = frozenset({AvailabilityExceptionType.AVAILABLE_OVERRIDE.value})


class SlotStatus(str, Enum):
    """Spec 5.2. A slot with capacity > 1 may stay AVAILABLE while some of
    its capacity is booked — see `domain/rules.py::compute_slot_status`.
    """

    GENERATED = "GENERATED"
    AVAILABLE = "AVAILABLE"
    HELD = "HELD"
    BOOKED = "BOOKED"
    FULL = "FULL"
    BLOCKED = "BLOCKED"
    EXPIRED = "EXPIRED"
    CANCELLED = "CANCELLED"


class HoldStatus(str, Enum):
    """Spec 5.3."""

    ACTIVE = "ACTIVE"
    CONSUMED = "CONSUMED"
    EXPIRED = "EXPIRED"
    RELEASED = "RELEASED"
    CANCELLED = "CANCELLED"


class AppointmentStatus(str, Enum):
    """Spec 5.4."""

    PENDING_PAYMENT = "PENDING_PAYMENT"
    PENDING_CONFIRMATION = "PENDING_CONFIRMATION"
    CONFIRMED = "CONFIRMED"
    CHECK_IN_OPEN = "CHECK_IN_OPEN"
    CHECKED_IN = "CHECKED_IN"
    IN_PROGRESS = "IN_PROGRESS"
    COMPLETED = "COMPLETED"
    CANCELLED_BY_PATIENT = "CANCELLED_BY_PATIENT"
    CANCELLED_BY_PROVIDER = "CANCELLED_BY_PROVIDER"
    CANCELLED_BY_PLATFORM = "CANCELLED_BY_PLATFORM"
    NO_SHOW_PATIENT = "NO_SHOW_PATIENT"
    NO_SHOW_PROVIDER = "NO_SHOW_PROVIDER"
    EXPIRED = "EXPIRED"


# Statuses that occupy the provider's calendar — matches the WHERE clause
# on `ex_provider_appointment_overlap` (spec 28.5) exactly.
ACTIVE_APPOINTMENT_STATUSES: frozenset[str] = frozenset(
    {
        AppointmentStatus.PENDING_PAYMENT.value,
        AppointmentStatus.PENDING_CONFIRMATION.value,
        AppointmentStatus.CONFIRMED.value,
        AppointmentStatus.CHECK_IN_OPEN.value,
        AppointmentStatus.CHECKED_IN.value,
        AppointmentStatus.IN_PROGRESS.value,
    }
)

CANCELLED_APPOINTMENT_STATUSES: frozenset[str] = frozenset(
    {
        AppointmentStatus.CANCELLED_BY_PATIENT.value,
        AppointmentStatus.CANCELLED_BY_PROVIDER.value,
        AppointmentStatus.CANCELLED_BY_PLATFORM.value,
    }
)

NO_SHOW_APPOINTMENT_STATUSES: frozenset[str] = frozenset(
    {AppointmentStatus.NO_SHOW_PATIENT.value, AppointmentStatus.NO_SHOW_PROVIDER.value}
)

# Allowed transitions per spec section 6.3, applied by every
# `application/*_service.py` before mutating `appointments.status`.
#
# CHECK_IN_OPEN is a target of CONFIRMED in 6.3 but is never given its own
# "Allowed transitions" bullet list there — a gap in the source spec (an
# appointment that reaches CHECK_IN_OPEN must still be able to check in,
# get cancelled, or be marked no-show). Filled in as the same outset as
# CONFIRMED minus the now-redundant CHECK_IN_OPEN target, since 6.1's
# lifecycle diagram shows check-in opening as an annotation on an
# otherwise still-confirmed appointment, not a narrowing of what's
# possible.
APPOINTMENT_STATUS_TRANSITIONS: dict[str, frozenset[str]] = {
    AppointmentStatus.PENDING_PAYMENT.value: frozenset(
        {
            AppointmentStatus.CONFIRMED.value,
            AppointmentStatus.CANCELLED_BY_PATIENT.value,
            AppointmentStatus.CANCELLED_BY_PLATFORM.value,
            AppointmentStatus.EXPIRED.value,
        }
    ),
    AppointmentStatus.PENDING_CONFIRMATION.value: frozenset(
        {
            AppointmentStatus.CONFIRMED.value,
            AppointmentStatus.CANCELLED_BY_PROVIDER.value,
            AppointmentStatus.CANCELLED_BY_PATIENT.value,
            AppointmentStatus.EXPIRED.value,
        }
    ),
    AppointmentStatus.CONFIRMED.value: frozenset(
        {
            AppointmentStatus.CHECK_IN_OPEN.value,
            AppointmentStatus.CHECKED_IN.value,
            AppointmentStatus.IN_PROGRESS.value,
            AppointmentStatus.CANCELLED_BY_PATIENT.value,
            AppointmentStatus.CANCELLED_BY_PROVIDER.value,
            AppointmentStatus.CANCELLED_BY_PLATFORM.value,
            AppointmentStatus.NO_SHOW_PATIENT.value,
            AppointmentStatus.NO_SHOW_PROVIDER.value,
        }
    ),
    AppointmentStatus.CHECK_IN_OPEN.value: frozenset(
        {
            AppointmentStatus.CHECKED_IN.value,
            AppointmentStatus.IN_PROGRESS.value,
            AppointmentStatus.CANCELLED_BY_PATIENT.value,
            AppointmentStatus.CANCELLED_BY_PROVIDER.value,
            AppointmentStatus.CANCELLED_BY_PLATFORM.value,
            AppointmentStatus.NO_SHOW_PATIENT.value,
            AppointmentStatus.NO_SHOW_PROVIDER.value,
        }
    ),
    AppointmentStatus.CHECKED_IN.value: frozenset(
        {
            AppointmentStatus.IN_PROGRESS.value,
            AppointmentStatus.COMPLETED.value,
            AppointmentStatus.NO_SHOW_PROVIDER.value,
            AppointmentStatus.CANCELLED_BY_PLATFORM.value,
        }
    ),
    AppointmentStatus.IN_PROGRESS.value: frozenset(
        {AppointmentStatus.COMPLETED.value, AppointmentStatus.CANCELLED_BY_PLATFORM.value}
    ),
    AppointmentStatus.COMPLETED.value: frozenset(),
    AppointmentStatus.CANCELLED_BY_PATIENT.value: frozenset(),
    AppointmentStatus.CANCELLED_BY_PROVIDER.value: frozenset(),
    AppointmentStatus.CANCELLED_BY_PLATFORM.value: frozenset(),
    AppointmentStatus.NO_SHOW_PATIENT.value: frozenset(),
    AppointmentStatus.NO_SHOW_PROVIDER.value: frozenset(),
    AppointmentStatus.EXPIRED.value: frozenset(),
}


def is_transition_allowed(current: str, target: str) -> bool:
    return target in APPOINTMENT_STATUS_TRANSITIONS.get(current, frozenset())


class PaymentStatus(str, Enum):
    """Spec 5.5."""

    NOT_REQUIRED = "NOT_REQUIRED"
    PENDING = "PENDING"
    AUTHORISED = "AUTHORISED"
    PAID = "PAID"
    PARTIALLY_REFUNDED = "PARTIALLY_REFUNDED"
    REFUNDED = "REFUNDED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"
    PAYMENT_ADJUSTMENT_REQUIRED = "PAYMENT_ADJUSTMENT_REQUIRED"


class ParticipantType(str, Enum):
    """Spec 4.6 / 28.6 `participant_type` check."""

    PATIENT = "PATIENT"
    DEPENDANT = "DEPENDANT"
    GUARDIAN = "GUARDIAN"
    PROVIDER = "PROVIDER"
    ADDITIONAL_PROVIDER = "ADDITIONAL_PROVIDER"
    GROUP_ATTENDEE = "GROUP_ATTENDEE"


class AttendanceStatus(str, Enum):
    """Spec 5.6."""

    EXPECTED = "EXPECTED"
    CHECKED_IN = "CHECKED_IN"
    ATTENDED = "ATTENDED"
    LATE = "LATE"
    NO_SHOW = "NO_SHOW"
    CANCELLED = "CANCELLED"


class ReminderStatus(str, Enum):
    """Spec 5.7."""

    SCHEDULED = "SCHEDULED"
    PROCESSING = "PROCESSING"
    SENT = "SENT"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"
    SKIPPED = "SKIPPED"


class ReminderChannel(str, Enum):
    """Spec 28.10 `channel` check."""

    EMAIL = "EMAIL"
    SMS = "SMS"
    PUSH = "PUSH"
    IN_APP = "IN_APP"
    WHATSAPP = "WHATSAPP"


# Recommended reminder cadence, spec section 24/37.13 (minutes before
# start). 0 means "at start time" (used for the follow-up-after-completion
# case, scheduled separately — see reminder_service.py).
DEFAULT_REMINDER_OFFSETS_MINUTES: tuple[int, ...] = (1440, 120, 15)


class WaitlistStatus(str, Enum):
    """Spec 28.11 `status` check."""

    ACTIVE = "ACTIVE"
    NOTIFIED = "NOTIFIED"
    BOOKED = "BOOKED"
    EXPIRED = "EXPIRED"
    CANCELLED = "CANCELLED"


class CancellerType(str, Enum):
    """Spec 28.9 `canceller_type` check — also reused for reschedule
    history's `requester_type` (28.8), which has the identical value set.
    """

    PATIENT = "PATIENT"
    PROVIDER = "PROVIDER"
    BACK_OFFICE = "BACK_OFFICE"
    SYSTEM = "SYSTEM"


class CalendarProvider(str, Enum):
    """Spec 28.12 `calendar_provider` check."""

    GOOGLE = "GOOGLE"
    MICROSOFT = "MICROSOFT"
    APPLE_ICS = "APPLE_ICS"
    HOSPITAL_SYSTEM = "HOSPITAL_SYSTEM"


class CalendarSyncStatus(str, Enum):
    """Spec 28.12 `sync_status` check."""

    PENDING = "PENDING"
    SYNCED = "SYNCED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"
