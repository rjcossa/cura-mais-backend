"""SQLAlchemy ORM models for every table owned by the Appointments module
(spec section 28).

Transcribed as closely to the given DDL as the ORM allows (same columns,
constraints, indexes), the same approach `app.modules.providers.domain.models`
already documents taking for its own spec. Two deliberate deviations from
the literal DDL, both forced by this being a *shared* database rather than
one schema per module:

- The spec's own "owned tables" list (section 2.2) names this module's
  outbox table plainly as `event_outbox` — but Identity already owns a
  table with that exact name, and Onboarding/Providers already had to
  rename theirs to `onboarding_event_outbox`/`providers_event_outbox` for
  the same reason. This module's is `appointments_event_outbox`,
  following that established precedent.
- `provider_id`/`service_id`/`patient_id`/etc. are stored as bare `UUID`
  columns with **no** foreign key constraint to another module's tables,
  per spec section 2.3 ("logical references to other modules") and this
  codebase's module-boundary rule that no module reaches into another's
  tables directly, not even via a DB-level FK.

No ORM `relationship()` graph, same reasoning as every other module's
`models.py`: repositories query with explicit `select().join(...)` where
needed, and each model stays a self-contained mapping to its own table.
"""

from __future__ import annotations

import datetime
import uuid
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    Time,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID, ExcludeConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.core.model_helpers import uuid_pk

_DELIVERY_MODE_VALUES = "'VIDEO','AUDIO','SECURE_CHAT','IN_PERSON','HOME_VISIT','GROUP_SESSION'"


class ProviderAvailabilityRule(Base):
    __tablename__ = "provider_availability_rules"

    id: Mapped[uuid.UUID] = uuid_pk()

    provider_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    service_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    location_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))

    delivery_mode: Mapped[str | None] = mapped_column(String(30))

    timezone: Mapped[str] = mapped_column(String(80), nullable=False)

    days_of_week: Mapped[list[str]] = mapped_column(JSONB, nullable=False)

    local_start_time: Mapped[datetime.time] = mapped_column(Time, nullable=False)
    local_end_time: Mapped[datetime.time] = mapped_column(Time, nullable=False)

    effective_from: Mapped[datetime.date] = mapped_column(Date, nullable=False)
    effective_until: Mapped[datetime.date | None] = mapped_column(Date)

    slot_duration_minutes: Mapped[int] = mapped_column(Integer, nullable=False)
    buffer_before_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    buffer_after_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    minimum_booking_notice_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    maximum_advance_booking_days: Mapped[int] = mapped_column(Integer, nullable=False, default=60)

    capacity: Mapped[int] = mapped_column(Integer, nullable=False, default=1)

    status: Mapped[str] = mapped_column(String(30), nullable=False, default="ACTIVE")

    slots_generated_until: Mapped[datetime.date | None] = mapped_column(Date)

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now(), onupdate=func.now())
    deleted_at: Mapped[datetime.datetime | None] = mapped_column()

    version: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)

    __mapper_args__ = {"version_id_col": version}

    __table_args__ = (
        CheckConstraint(
            f"delivery_mode IS NULL OR delivery_mode IN ({_DELIVERY_MODE_VALUES})",
            name="availability_rule_delivery_mode_check",
        ),
        CheckConstraint(
            "status IN ('DRAFT','ACTIVE','INACTIVE','EXPIRED','ARCHIVED')",
            name="availability_rule_status_check",
        ),
        CheckConstraint("local_end_time > local_start_time", name="availability_rule_time_check"),
        CheckConstraint(
            "effective_until IS NULL OR effective_until >= effective_from",
            name="availability_rule_date_check",
        ),
        CheckConstraint("slot_duration_minutes BETWEEN 5 AND 480", name="availability_rule_duration_check"),
        CheckConstraint(
            "buffer_before_minutes >= 0 AND buffer_after_minutes >= 0",
            name="availability_rule_buffer_check",
        ),
        CheckConstraint("capacity BETWEEN 1 AND 1000", name="availability_rule_capacity_check"),
        Index("ix_availability_rules_provider", "provider_id", "status"),
        Index("ix_availability_rules_effective", "effective_from", "effective_until"),
    )


class ProviderAvailabilityException(Base):
    __tablename__ = "provider_availability_exceptions"

    id: Mapped[uuid.UUID] = uuid_pk()

    provider_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    service_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    location_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))

    delivery_mode: Mapped[str | None] = mapped_column(String(30))

    exception_type: Mapped[str] = mapped_column(String(40), nullable=False)
    reason_code: Mapped[str | None] = mapped_column(String(100))
    reason: Mapped[str | None] = mapped_column(Text)

    start_at: Mapped[datetime.datetime] = mapped_column(nullable=False)
    end_at: Mapped[datetime.datetime] = mapped_column(nullable=False)
    timezone: Mapped[str] = mapped_column(String(80), nullable=False)

    slot_duration_minutes: Mapped[int | None] = mapped_column(Integer)
    capacity: Mapped[int | None] = mapped_column(Integer)

    source_type: Mapped[str] = mapped_column(String(50), nullable=False, default="PROVIDER")
    source_reference: Mapped[str | None] = mapped_column(String(255))

    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    created_by: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now(), onupdate=func.now())
    cancelled_at: Mapped[datetime.datetime | None] = mapped_column()

    version: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)

    __mapper_args__ = {"version_id_col": version}

    __table_args__ = (
        CheckConstraint(
            "exception_type IN ('UNAVAILABLE','AVAILABLE_OVERRIDE','LEAVE','PUBLIC_HOLIDAY',"
            "'INSTITUTION_CLOSURE','ADMINISTRATIVE_BLOCK','EXTERNAL_CALENDAR_BUSY')",
            name="availability_exception_type_check",
        ),
        CheckConstraint("end_at > start_at", name="availability_exception_time_check"),
        CheckConstraint(
            "capacity IS NULL OR capacity BETWEEN 1 AND 1000", name="availability_exception_capacity_check"
        ),
        Index(
            "ix_availability_exceptions_provider_time",
            "provider_id",
            "start_at",
            "end_at",
            postgresql_where=text("active = TRUE"),
        ),
    )


class AppointmentSlot(Base):
    __tablename__ = "appointment_slots"

    id: Mapped[uuid.UUID] = uuid_pk()

    provider_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    service_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    location_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))

    delivery_mode: Mapped[str] = mapped_column(String(30), nullable=False)

    availability_rule_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("provider_availability_rules.id")
    )
    availability_exception_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("provider_availability_exceptions.id")
    )

    start_at: Mapped[datetime.datetime] = mapped_column(nullable=False)
    end_at: Mapped[datetime.datetime] = mapped_column(nullable=False)

    provider_timezone: Mapped[str] = mapped_column(String(80), nullable=False)

    capacity: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    held_capacity: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    booked_capacity: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    booking_opens_at: Mapped[datetime.datetime | None] = mapped_column()
    booking_closes_at: Mapped[datetime.datetime | None] = mapped_column()

    status: Mapped[str] = mapped_column(String(30), nullable=False, default="GENERATED")

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now(), onupdate=func.now())

    version: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)

    __mapper_args__ = {"version_id_col": version}

    __table_args__ = (
        CheckConstraint(f"delivery_mode IN ({_DELIVERY_MODE_VALUES})", name="appointment_slot_mode_check"),
        CheckConstraint(
            "status IN ('GENERATED','AVAILABLE','HELD','BOOKED','FULL','BLOCKED','EXPIRED','CANCELLED')",
            name="appointment_slot_status_check",
        ),
        CheckConstraint("end_at > start_at", name="appointment_slot_time_check"),
        CheckConstraint(
            "capacity > 0 AND held_capacity >= 0 AND booked_capacity >= 0 "
            "AND held_capacity + booked_capacity <= capacity",
            name="appointment_slot_capacity_check",
        ),
        Index(
            "ux_appointment_slot_identity",
            "provider_id",
            "service_id",
            "delivery_mode",
            text("COALESCE(location_id, '00000000-0000-0000-0000-000000000000'::uuid)"),
            "start_at",
            "end_at",
            unique=True,
        ),
        Index("ix_appointment_slots_search", "provider_id", "service_id", "start_at", "status"),
        Index("ix_appointment_slots_expiry", "booking_closes_at", "status"),
    )


class AppointmentSlotHold(Base):
    __tablename__ = "appointment_slot_holds"

    id: Mapped[uuid.UUID] = uuid_pk()

    slot_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("appointment_slots.id"), nullable=False)

    booking_user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    patient_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)

    participant_count: Mapped[int] = mapped_column(Integer, nullable=False, default=1)

    hold_token_hash: Mapped[str] = mapped_column(String(255), nullable=False)

    idempotency_key: Mapped[str | None] = mapped_column(String(255))

    status: Mapped[str] = mapped_column(String(30), nullable=False, default="ACTIVE")

    expires_at: Mapped[datetime.datetime] = mapped_column(nullable=False)

    consumed_at: Mapped[datetime.datetime | None] = mapped_column()
    released_at: Mapped[datetime.datetime | None] = mapped_column()

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())

    version: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)

    __mapper_args__ = {"version_id_col": version}

    __table_args__ = (
        CheckConstraint(
            "status IN ('ACTIVE','CONSUMED','EXPIRED','RELEASED','CANCELLED')", name="slot_hold_status_check"
        ),
        CheckConstraint("participant_count > 0", name="slot_hold_participant_count_check"),
        Index("ux_slot_hold_token_hash", "hold_token_hash", unique=True),
        Index(
            "ux_slot_hold_idempotency",
            "booking_user_id",
            "idempotency_key",
            unique=True,
            postgresql_where=text("idempotency_key IS NOT NULL"),
        ),
        Index("ix_slot_holds_active", "slot_id", "expires_at", postgresql_where=text("status = 'ACTIVE'")),
    )


class Appointment(Base):
    __tablename__ = "appointments"

    id: Mapped[uuid.UUID] = uuid_pk()

    appointment_number: Mapped[str] = mapped_column(String(60), nullable=False, unique=True)

    slot_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("appointment_slots.id"))

    provider_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    service_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    location_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    institution_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))

    booked_by_user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)

    delivery_mode: Mapped[str] = mapped_column(String(30), nullable=False)

    start_at: Mapped[datetime.datetime] = mapped_column(nullable=False)
    end_at: Mapped[datetime.datetime] = mapped_column(nullable=False)

    provider_timezone: Mapped[str] = mapped_column(String(80), nullable=False)
    requested_display_timezone: Mapped[str | None] = mapped_column(String(80))

    status: Mapped[str] = mapped_column(String(40), nullable=False)
    payment_status: Mapped[str] = mapped_column(String(40), nullable=False)

    price_amount: Mapped[Decimal | None] = mapped_column(Numeric(18, 2))
    price_currency: Mapped[str | None] = mapped_column(String(3))
    pro_bono: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    payment_reference: Mapped[str | None] = mapped_column(String(255))
    payment_deadline: Mapped[datetime.datetime | None] = mapped_column()

    screening_required: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    screening_completed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    screening_response_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))

    provider_confirmation_required: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    cancellation_policy_snapshot: Mapped[dict] = mapped_column(JSONB, nullable=False)
    service_snapshot: Mapped[dict] = mapped_column(JSONB, nullable=False)
    provider_snapshot: Mapped[dict] = mapped_column(JSONB, nullable=False)
    location_snapshot: Mapped[dict | None] = mapped_column(JSONB)

    reschedule_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    check_in_opens_at: Mapped[datetime.datetime | None] = mapped_column()
    patient_checked_in_at: Mapped[datetime.datetime | None] = mapped_column()
    provider_checked_in_at: Mapped[datetime.datetime | None] = mapped_column()

    consultation_session_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))

    booked_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())
    confirmed_at: Mapped[datetime.datetime | None] = mapped_column()
    started_at: Mapped[datetime.datetime | None] = mapped_column()
    completed_at: Mapped[datetime.datetime | None] = mapped_column()
    cancelled_at: Mapped[datetime.datetime | None] = mapped_column()

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now(), onupdate=func.now())

    version: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)

    __mapper_args__ = {"version_id_col": version}

    __table_args__ = (
        CheckConstraint(f"delivery_mode IN ({_DELIVERY_MODE_VALUES})", name="appointment_delivery_mode_check"),
        CheckConstraint(
            "status IN ('PENDING_PAYMENT','PENDING_CONFIRMATION','CONFIRMED','CHECK_IN_OPEN','CHECKED_IN',"
            "'IN_PROGRESS','COMPLETED','CANCELLED_BY_PATIENT','CANCELLED_BY_PROVIDER','CANCELLED_BY_PLATFORM',"
            "'NO_SHOW_PATIENT','NO_SHOW_PROVIDER','EXPIRED')",
            name="appointment_status_check",
        ),
        CheckConstraint(
            "payment_status IN ('NOT_REQUIRED','PENDING','AUTHORISED','PAID','PARTIALLY_REFUNDED','REFUNDED',"
            "'FAILED','CANCELLED','PAYMENT_ADJUSTMENT_REQUIRED')",
            name="appointment_payment_status_check",
        ),
        CheckConstraint("end_at > start_at", name="appointment_time_check"),
        CheckConstraint(
            "pro_bono = TRUE OR price_amount IS NULL OR price_amount >= 0", name="appointment_price_check"
        ),
        CheckConstraint("reschedule_count >= 0", name="appointment_reschedule_count_check"),
        Index("ix_appointments_provider_time", "provider_id", "start_at", "status"),
        Index("ix_appointments_status_time", "status", "start_at"),
        Index(
            "ix_appointments_payment_deadline",
            "payment_status",
            "payment_deadline",
            postgresql_where=text("status = 'PENDING_PAYMENT'"),
        ),
        ExcludeConstraint(
            ("provider_id", "="),
            (text("tstzrange(start_at, end_at, '[)')"), "&&"),
            where=text(
                "status IN ('PENDING_PAYMENT','PENDING_CONFIRMATION','CONFIRMED','CHECK_IN_OPEN',"
                "'CHECKED_IN','IN_PROGRESS')"
            ),
            name="ex_provider_appointment_overlap",
            using="gist",
        ),
    )


class AppointmentParticipant(Base):
    __tablename__ = "appointment_participants"

    id: Mapped[uuid.UUID] = uuid_pk()

    appointment_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("appointments.id"), nullable=False)

    participant_type: Mapped[str] = mapped_column(String(40), nullable=False)

    user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    patient_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    dependant_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))

    display_name: Mapped[str | None] = mapped_column(String(255))

    attendance_status: Mapped[str] = mapped_column(String(30), nullable=False, default="EXPECTED")

    checked_in_at: Mapped[datetime.datetime | None] = mapped_column()
    joined_at: Mapped[datetime.datetime | None] = mapped_column()
    left_at: Mapped[datetime.datetime | None] = mapped_column()

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now(), onupdate=func.now())

    __table_args__ = (
        CheckConstraint(
            "participant_type IN ('PATIENT','DEPENDANT','GUARDIAN','PROVIDER','ADDITIONAL_PROVIDER','GROUP_ATTENDEE')",
            name="appointment_participant_type_check",
        ),
        CheckConstraint(
            "attendance_status IN ('EXPECTED','CHECKED_IN','ATTENDED','LATE','NO_SHOW','CANCELLED')",
            name="appointment_participant_attendance_check",
        ),
        Index("ix_appointment_participants_appointment", "appointment_id"),
        Index("ix_appointment_participants_patient", "patient_id", "appointment_id"),
    )


class AppointmentStatusHistory(Base):
    __tablename__ = "appointment_status_history"

    id: Mapped[uuid.UUID] = uuid_pk()

    appointment_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("appointments.id"), nullable=False)

    previous_status: Mapped[str | None] = mapped_column(String(40))
    new_status: Mapped[str] = mapped_column(String(40), nullable=False)

    changed_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    actor_type: Mapped[str | None] = mapped_column(String(40))

    reason_code: Mapped[str | None] = mapped_column(String(100))
    comments: Mapped[str | None] = mapped_column(Text)

    source_type: Mapped[str | None] = mapped_column(String(60))
    source_reference: Mapped[str | None] = mapped_column(String(255))

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())

    __table_args__ = (Index("ix_appointment_status_history", "appointment_id", "created_at"),)


class AppointmentRescheduleHistory(Base):
    __tablename__ = "appointment_reschedule_history"

    id: Mapped[uuid.UUID] = uuid_pk()

    appointment_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("appointments.id"), nullable=False)

    old_slot_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("appointment_slots.id"))
    new_slot_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("appointment_slots.id"))

    old_start_at: Mapped[datetime.datetime] = mapped_column(nullable=False)
    old_end_at: Mapped[datetime.datetime] = mapped_column(nullable=False)
    new_start_at: Mapped[datetime.datetime] = mapped_column(nullable=False)
    new_end_at: Mapped[datetime.datetime] = mapped_column(nullable=False)

    old_location_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    new_location_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))

    old_delivery_mode: Mapped[str | None] = mapped_column(String(30))
    new_delivery_mode: Mapped[str | None] = mapped_column(String(30))

    requested_by: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    requester_type: Mapped[str] = mapped_column(String(30), nullable=False)

    reason_code: Mapped[str | None] = mapped_column(String(100))
    comments: Mapped[str | None] = mapped_column(Text)

    price_difference: Mapped[Decimal | None] = mapped_column(Numeric(18, 2))
    currency: Mapped[str | None] = mapped_column(String(3))

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())

    __table_args__ = (
        CheckConstraint(
            "requester_type IN ('PATIENT','PROVIDER','BACK_OFFICE','SYSTEM')",
            name="appointment_reschedule_requester_check",
        ),
        Index("ix_appointment_reschedule_history", "appointment_id", "created_at"),
    )


class AppointmentCancellation(Base):
    __tablename__ = "appointment_cancellations"

    id: Mapped[uuid.UUID] = uuid_pk()

    appointment_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("appointments.id"), nullable=False)

    cancelled_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    canceller_type: Mapped[str] = mapped_column(String(30), nullable=False)

    reason_code: Mapped[str] = mapped_column(String(100), nullable=False)
    comments: Mapped[str | None] = mapped_column(Text)

    cancellation_fee: Mapped[Decimal | None] = mapped_column(Numeric(18, 2))
    refund_amount: Mapped[Decimal | None] = mapped_column(Numeric(18, 2))
    currency: Mapped[str | None] = mapped_column(String(3))

    refund_reference: Mapped[str | None] = mapped_column(String(255))

    policy_result: Mapped[dict] = mapped_column(JSONB, nullable=False)

    cancelled_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())

    __table_args__ = (
        CheckConstraint(
            "canceller_type IN ('PATIENT','PROVIDER','BACK_OFFICE','SYSTEM')",
            name="appointment_canceller_type_check",
        ),
        Index("ix_appointment_cancellations", "appointment_id", "cancelled_at"),
    )


class AppointmentReminder(Base):
    __tablename__ = "appointment_reminders"

    id: Mapped[uuid.UUID] = uuid_pk()

    appointment_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("appointments.id"), nullable=False)

    reminder_type: Mapped[str] = mapped_column(String(50), nullable=False)
    channel: Mapped[str] = mapped_column(String(30), nullable=False)

    scheduled_for: Mapped[datetime.datetime] = mapped_column(nullable=False)

    status: Mapped[str] = mapped_column(String(30), nullable=False, default="SCHEDULED")

    notification_reference: Mapped[str | None] = mapped_column(String(255))

    attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    next_attempt_at: Mapped[datetime.datetime | None] = mapped_column()

    sent_at: Mapped[datetime.datetime | None] = mapped_column()
    cancelled_at: Mapped[datetime.datetime | None] = mapped_column()

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())

    __table_args__ = (
        CheckConstraint(
            "status IN ('SCHEDULED','PROCESSING','SENT','FAILED','CANCELLED','SKIPPED')",
            name="appointment_reminder_status_check",
        ),
        CheckConstraint(
            "channel IN ('EMAIL','SMS','PUSH','IN_APP','WHATSAPP')", name="appointment_reminder_channel_check"
        ),
        Index(
            "ix_appointment_reminders_due",
            "status",
            "scheduled_for",
            postgresql_where=text("status IN ('SCHEDULED', 'FAILED')"),
        ),
    )


class AppointmentWaitlistEntry(Base):
    __tablename__ = "appointment_waitlist_entries"

    id: Mapped[uuid.UUID] = uuid_pk()

    provider_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    service_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    patient_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    created_by_user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)

    date_from: Mapped[datetime.date] = mapped_column(Date, nullable=False)
    date_to: Mapped[datetime.date] = mapped_column(Date, nullable=False)

    preferred_delivery_modes: Mapped[list[str] | None] = mapped_column(JSONB)
    preferred_location_ids: Mapped[list[str] | None] = mapped_column(JSONB)
    preferred_time_periods: Mapped[list[str] | None] = mapped_column(JSONB)

    status: Mapped[str] = mapped_column(String(30), nullable=False, default="ACTIVE")

    last_notified_at: Mapped[datetime.datetime | None] = mapped_column()
    notification_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now(), onupdate=func.now())
    expires_at: Mapped[datetime.datetime | None] = mapped_column()

    __table_args__ = (
        CheckConstraint(
            "status IN ('ACTIVE','NOTIFIED','BOOKED','EXPIRED','CANCELLED')", name="waitlist_status_check"
        ),
        CheckConstraint("date_to >= date_from", name="waitlist_date_check"),
        Index("ix_waitlist_matching", "provider_id", "service_id", "status", "date_from", "date_to"),
    )


class AppointmentExternalCalendarLink(Base):
    __tablename__ = "appointment_external_calendar_links"

    id: Mapped[uuid.UUID] = uuid_pk()

    appointment_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("appointments.id"), nullable=False)

    calendar_provider: Mapped[str] = mapped_column(String(40), nullable=False)
    calendar_account_reference: Mapped[str | None] = mapped_column(String(255))
    external_event_id: Mapped[str | None] = mapped_column(String(255))

    sync_status: Mapped[str] = mapped_column(String(30), nullable=False, default="PENDING")

    last_synced_at: Mapped[datetime.datetime | None] = mapped_column()
    last_error_code: Mapped[str | None] = mapped_column(String(100))
    last_error_message: Mapped[str | None] = mapped_column(String(500))

    retry_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    next_retry_at: Mapped[datetime.datetime | None] = mapped_column()

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now(), onupdate=func.now())

    __table_args__ = (
        CheckConstraint(
            "calendar_provider IN ('GOOGLE','MICROSOFT','APPLE_ICS','HOSPITAL_SYSTEM')",
            name="external_calendar_provider_check",
        ),
        CheckConstraint(
            "sync_status IN ('PENDING','SYNCED','FAILED','CANCELLED')", name="external_calendar_sync_status_check"
        ),
        UniqueConstraint(
            "appointment_id", "calendar_provider", "calendar_account_reference", name="ux_appointment_calendar_provider"
        ),
    )


class AppointmentProcessedEvent(Base):
    """Idempotent handling of external (payment / consultation / provider-
    status / institution) events — spec section 28.13's own docstring.
    """

    __tablename__ = "appointment_processed_events"

    event_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)

    event_type: Mapped[str] = mapped_column(String(150), nullable=False)
    processed_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())


class EventOutbox(Base):
    """Appointments module's own transactional outbox (spec 2.2, 30). Same
    shape and rationale as Identity/Onboarding/Providers' `event_outbox` —
    see `app.modules.providers.domain.models.EventOutbox`'s docstring for
    why this table isn't literally named `event_outbox` (spec 2.2's own
    name for it) despite that being the spec's literal name.
    """

    __tablename__ = "appointments_event_outbox"

    id: Mapped[uuid.UUID] = uuid_pk()

    event_type: Mapped[str] = mapped_column(String(100), nullable=False)
    aggregate_type: Mapped[str] = mapped_column(String(100), nullable=False, default="Appointment")
    aggregate_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))

    payload: Mapped[dict] = mapped_column(JSONB, nullable=False)

    status: Mapped[str] = mapped_column(String(20), nullable=False, default="PENDING")
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_error: Mapped[str | None] = mapped_column(Text)

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())
    processed_at: Mapped[datetime.datetime | None] = mapped_column()

    __table_args__ = (
        CheckConstraint(
            "status IN ('PENDING','PROCESSING','PROCESSED','FAILED')",
            name="appointments_event_outbox_status_check",
        ),
        Index("ix_appointments_event_outbox_pending", "created_at", postgresql_where=text("status = 'PENDING'")),
    )
