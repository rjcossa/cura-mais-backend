"""SQLAlchemy ORM models for every table owned by the Screening Runtime
module (Agent 2 spec section 18).

Transcribed as closely to the given DDL as the ORM allows, same approach
`app.modules.appointments.domain.models` documents taking for its own
spec. Two deliberate deviations, both forced by this being a *shared*
database rather than one schema per module:

- Spec section 3.1 names this module's outbox table plainly as
  `event_outbox` — but Identity/Onboarding/Providers/Appointments already
  each own a table with that name (or a renamed variant for the same
  reason), so this module's is `screening_runtime_event_outbox`, following
  that established precedent.
- `template_version_id`/`patient_id`/`provider_id`/etc. are bare `UUID`
  columns with **no** foreign key constraint to another module's (or
  Agent 1's) tables, per spec section 3.2 ("logical references to other
  modules") and this codebase's module-boundary rule.

Spec section 18 gives explicit DDL for assignments/sessions/sections/
answers/answer-files/snapshots/status-history (18.1-18.7) but not for
`screening_runtime_processed_events` or the outbox table, even though
section 3.1 lists both as owned — same gap Appointments' own spec left for
its equivalent tables. Shaped identically to
`app.modules.appointments.domain.models.AppointmentProcessedEvent`/
`EventOutbox`, which already established the pattern for this codebase.

No ORM `relationship()` graph, same reasoning as every other module's
`models.py`: repositories query with explicit `select()` where needed.
"""

from __future__ import annotations

import datetime
import uuid

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.core.model_helpers import uuid_pk


class ScreeningAssignment(Base):
    __tablename__ = "screening_assignments"

    id: Mapped[uuid.UUID] = uuid_pk()

    template_version_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    patient_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    dependant_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))

    source_type: Mapped[str] = mapped_column(String(40), nullable=False)
    source_reference_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))

    provider_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    service_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    institution_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))

    required: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    completion_policy: Mapped[str] = mapped_column(String(50), nullable=False)
    status: Mapped[str] = mapped_column(String(30), nullable=False, default="PENDING")

    due_at: Mapped[datetime.datetime | None] = mapped_column()
    maximum_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    attempts_started: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    completed_session_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))

    # Not part of spec section 18.1's literal DDL — a minimal dedup marker
    # so the scheduled "due soon"/"overdue" reminders (spec section 17)
    # fire exactly once each (spec 25.9: "Reminder events are not
    # duplicated"), the same way `appointment_reminders` gives Appointments
    # a durable row to check instead of re-deriving "already sent" from the
    # outbox. Cheaper here: no per-channel reminder ladder is specified for
    # assignments, just two one-shot notifications.
    due_soon_notified_at: Mapped[datetime.datetime | None] = mapped_column()
    overdue_notified_at: Mapped[datetime.datetime | None] = mapped_column()

    created_by: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now(), onupdate=func.now())
    cancelled_at: Mapped[datetime.datetime | None] = mapped_column()

    version: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)

    __mapper_args__ = {"version_id_col": version}

    __table_args__ = (
        CheckConstraint(
            "source_type IN ('APPOINTMENT','PROVIDER','PATIENT_SELF_SERVICE','HEALTH_CAMPAIGN',"
            "'FOLLOW_UP','BACK_OFFICE','SYSTEM')",
            name="screening_assignment_source_check",
        ),
        CheckConstraint(
            "completion_policy IN ('BEFORE_BOOKING','BEFORE_CONFIRMATION','BEFORE_APPOINTMENT',"
            "'BEFORE_CONSULTATION','OPTIONAL')",
            name="screening_assignment_completion_policy_check",
        ),
        CheckConstraint(
            "status IN ('PENDING','IN_PROGRESS','COMPLETED','EXPIRED','CANCELLED','REPLACED')",
            name="screening_assignment_status_check",
        ),
        CheckConstraint(
            "maximum_attempts > 0 AND attempts_started >= 0 AND attempts_started <= maximum_attempts",
            name="screening_assignment_attempts_check",
        ),
        Index("ix_screening_assignments_patient", "patient_id", "status", "due_at"),
        Index("ix_screening_assignments_source", "source_type", "source_reference_id"),
        Index(
            "ux_screening_assignment_source",
            "source_type",
            "source_reference_id",
            "patient_id",
            "template_version_id",
            unique=True,
            postgresql_where=text(
                "source_reference_id IS NOT NULL AND status IN ('PENDING', 'IN_PROGRESS', 'COMPLETED')"
            ),
        ),
    )


class ScreeningSession(Base):
    __tablename__ = "screening_sessions"

    id: Mapped[uuid.UUID] = uuid_pk()

    assignment_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("screening_assignments.id"), nullable=False
    )
    attempt_number: Mapped[int] = mapped_column(Integer, nullable=False)

    respondent_user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    respondent_type: Mapped[str] = mapped_column(String(40), nullable=False)
    locale: Mapped[str] = mapped_column(String(20), nullable=False)

    status: Mapped[str] = mapped_column(String(30), nullable=False, default="CREATED")
    current_section_code: Mapped[str | None] = mapped_column(String(120))
    progress_percentage: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    definition_checksum: Mapped[str] = mapped_column(String(255), nullable=False)

    started_at: Mapped[datetime.datetime | None] = mapped_column()
    last_activity_at: Mapped[datetime.datetime | None] = mapped_column()
    ready_at: Mapped[datetime.datetime | None] = mapped_column()
    submitted_at: Mapped[datetime.datetime | None] = mapped_column()
    expires_at: Mapped[datetime.datetime | None] = mapped_column()
    abandoned_at: Mapped[datetime.datetime | None] = mapped_column()

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now(), onupdate=func.now())

    version: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)

    __mapper_args__ = {"version_id_col": version}

    __table_args__ = (
        CheckConstraint(
            "respondent_type IN ('PATIENT','GUARDIAN','AUTHORISED_CAREGIVER','PROVIDER_ASSISTED',"
            "'BACK_OFFICE_ASSISTED')",
            name="screening_session_respondent_check",
        ),
        CheckConstraint(
            "status IN ('CREATED','IN_PROGRESS','READY_TO_SUBMIT','SUBMITTED','ABANDONED','EXPIRED','CANCELLED')",
            name="screening_session_status_check",
        ),
        CheckConstraint("progress_percentage BETWEEN 0 AND 100", name="screening_session_progress_check"),
        UniqueConstraint("assignment_id", "attempt_number", name="ux_screening_session_attempt"),
        Index("ix_screening_sessions_assignment", "assignment_id", "status"),
    )


class ScreeningSessionSection(Base):
    __tablename__ = "screening_session_sections"

    id: Mapped[uuid.UUID] = uuid_pk()

    session_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("screening_sessions.id"), nullable=False
    )
    section_code: Mapped[str] = mapped_column(String(120), nullable=False)

    visible: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    completed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    first_viewed_at: Mapped[datetime.datetime | None] = mapped_column()
    completed_at: Mapped[datetime.datetime | None] = mapped_column()
    updated_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now(), onupdate=func.now())

    __table_args__ = (UniqueConstraint("session_id", "section_code", name="ux_screening_session_section"),)


class ScreeningAnswer(Base):
    __tablename__ = "screening_answers"

    id: Mapped[uuid.UUID] = uuid_pk()

    session_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("screening_sessions.id"), nullable=False
    )
    question_code: Mapped[str] = mapped_column(String(120), nullable=False)
    question_type: Mapped[str] = mapped_column(String(50), nullable=False)

    answer_value: Mapped[dict] = mapped_column(JSONB, nullable=False)

    visible_at_last_evaluation: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    excluded_from_submission: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    validation_warnings: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)

    answered_by_user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    answered_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now(), onupdate=func.now())

    version: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)

    __mapper_args__ = {"version_id_col": version}

    __table_args__ = (
        UniqueConstraint("session_id", "question_code", name="ux_screening_answer_question"),
        Index("ix_screening_answers_session", "session_id"),
    )


class ScreeningAnswerFile(Base):
    __tablename__ = "screening_answer_files"

    id: Mapped[uuid.UUID] = uuid_pk()

    session_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("screening_sessions.id"), nullable=False
    )
    question_code: Mapped[str] = mapped_column(String(120), nullable=False)

    document_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)

    file_name: Mapped[str] = mapped_column(String(255), nullable=False)
    mime_type: Mapped[str] = mapped_column(String(120), nullable=False)
    file_size: Mapped[int] = mapped_column(BigInteger, nullable=False)

    processing_status: Mapped[str] = mapped_column(String(30), nullable=False, default="PENDING_UPLOAD")
    current: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now(), onupdate=func.now())
    deleted_at: Mapped[datetime.datetime | None] = mapped_column()

    __table_args__ = (
        CheckConstraint(
            "processing_status IN ('PENDING_UPLOAD','UPLOADED','PROCESSING','AVAILABLE','REJECTED','DELETED')",
            name="screening_answer_file_status_check",
        ),
        Index("ix_screening_answer_files", "session_id", "question_code", "current"),
    )


class ScreeningResponseSnapshot(Base):
    __tablename__ = "screening_response_snapshots"

    id: Mapped[uuid.UUID] = uuid_pk()

    session_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("screening_sessions.id"), nullable=False, unique=True
    )
    assignment_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("screening_assignments.id"), nullable=False
    )
    template_version_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)

    patient_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    dependant_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    provider_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    service_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    appointment_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))

    respondent_user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    respondent_type: Mapped[str] = mapped_column(String(40), nullable=False)
    locale: Mapped[str] = mapped_column(String(20), nullable=False)

    definition_checksum: Mapped[str] = mapped_column(String(255), nullable=False)
    snapshot_payload: Mapped[dict] = mapped_column(JSONB, nullable=False)

    submitted_at: Mapped[datetime.datetime] = mapped_column(nullable=False)
    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())

    __table_args__ = (
        Index("ix_screening_snapshots_patient", "patient_id", "submitted_at"),
        Index(
            "ix_screening_snapshots_appointment",
            "appointment_id",
            postgresql_where=text("appointment_id IS NOT NULL"),
        ),
    )


class ScreeningRuntimeStatusHistory(Base):
    __tablename__ = "screening_runtime_status_history"

    id: Mapped[uuid.UUID] = uuid_pk()

    entity_type: Mapped[str] = mapped_column(String(30), nullable=False)
    entity_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)

    previous_status: Mapped[str | None] = mapped_column(String(30))
    new_status: Mapped[str] = mapped_column(String(30), nullable=False)

    changed_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    reason_code: Mapped[str | None] = mapped_column(String(100))
    comments: Mapped[str | None] = mapped_column(Text)

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())

    __table_args__ = (
        CheckConstraint("entity_type IN ('ASSIGNMENT', 'SESSION')", name="screening_runtime_entity_type_check"),
        Index("ix_screening_runtime_status_history", "entity_type", "entity_id", "created_at"),
    )


class ScreeningRuntimeProcessedEvent(Base):
    """Idempotent handling of external (Appointments lifecycle) events —
    same rationale as `app.modules.appointments.domain.models.
    AppointmentProcessedEvent`'s docstring.
    """

    __tablename__ = "screening_runtime_processed_events"

    event_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)

    event_type: Mapped[str] = mapped_column(String(150), nullable=False)
    processed_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())


class EventOutbox(Base):
    """Screening Runtime module's own transactional outbox (spec section
    3.1). Named `screening_runtime_event_outbox` rather than the spec's
    literal `event_outbox` — see this module's docstring above.
    """

    __tablename__ = "screening_runtime_event_outbox"

    id: Mapped[uuid.UUID] = uuid_pk()

    event_type: Mapped[str] = mapped_column(String(100), nullable=False)
    aggregate_type: Mapped[str] = mapped_column(String(100), nullable=False, default="ScreeningAssignment")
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
            name="screening_runtime_event_outbox_status_check",
        ),
        Index(
            "ix_screening_runtime_event_outbox_pending", "created_at", postgresql_where=text("status = 'PENDING'")
        ),
    )
