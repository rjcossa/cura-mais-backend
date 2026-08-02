"""SQLAlchemy ORM models for every table owned by the Screening evaluation
module (spec sections 3.1, 16).

Transcribed as closely to the given DDL as the ORM allows, same approach
`app.modules.appointments.domain.models` documents taking for its own
spec. Two deliberate deviations from the literal DDL, both forced by this
being a *shared* database rather than one schema per module:

- The spec's own "owned tables" list (section 3.1) names this module's
  outbox table plainly as `event_outbox` — but Identity already owns a
  table with that exact name, and Onboarding/Providers/Appointments
  already had to rename theirs for the same reason
  (`onboarding_event_outbox`, `providers_event_outbox`,
  `appointments_event_outbox`). This module's is `screening_event_outbox`,
  following that established precedent.
- `response_snapshot_id`/`template_version_id`/`patient_id`/`provider_id`/
  `service_id`/`appointment_id`/`consultation_id`/etc. are stored as bare
  `UUID` columns with **no** foreign key constraint to another module's
  (or another not-yet-built agent's) tables, per spec section 3.2
  ("logical references to other modules") and this codebase's
  module-boundary rule.

No ORM `relationship()` graph, same reasoning as every other module's
`models.py`: repositories query with explicit `select().join(...)` where
needed, and each model stays a self-contained mapping to its own table.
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
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import INET, JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.core.model_helpers import uuid_pk


class ScreeningEvaluation(Base):
    __tablename__ = "screening_evaluations"

    id: Mapped[uuid.UUID] = uuid_pk()

    response_snapshot_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    template_version_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    patient_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    dependant_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    provider_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    service_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    appointment_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))

    status: Mapped[str] = mapped_column(String(40), nullable=False, default="PENDING")
    overall_priority: Mapped[str] = mapped_column(String(30), nullable=False, default="UNDETERMINED")
    booking_eligibility: Mapped[str] = mapped_column(String(30), nullable=False, default="UNDETERMINED")
    provider_review_required: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    emergency_acknowledgement_required: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    evaluation_engine_version: Mapped[str] = mapped_column(String(60), nullable=False)
    definition_checksum: Mapped[str] = mapped_column(String(255), nullable=False)

    started_at: Mapped[datetime.datetime | None] = mapped_column()
    completed_at: Mapped[datetime.datetime | None] = mapped_column()
    failed_at: Mapped[datetime.datetime | None] = mapped_column()
    failure_code: Mapped[str | None] = mapped_column(String(100))
    failure_message: Mapped[str | None] = mapped_column(String(500))

    supersedes_evaluation_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("screening_evaluations.id")
    )
    current: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now(), onupdate=func.now())

    version: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)

    __mapper_args__ = {"version_id_col": version}

    __table_args__ = (
        CheckConstraint(
            "status IN ('PENDING','PROCESSING','COMPLETED','FAILED','REQUIRES_MANUAL_REVIEW','SUPERSEDED')",
            name="screening_evaluation_status_check",
        ),
        CheckConstraint(
            "overall_priority IN ('EMERGENCY','URGENT','PRIORITY','STANDARD','LOW','UNDETERMINED')",
            name="screening_evaluation_priority_check",
        ),
        CheckConstraint(
            "booking_eligibility IN ('ALLOWED','REVIEW_REQUIRED','BLOCKED','UNDETERMINED')",
            name="screening_booking_eligibility_check",
        ),
        Index(
            "ux_screening_current_evaluation",
            "response_snapshot_id",
            unique=True,
            postgresql_where=text("current = TRUE"),
        ),
        Index(
            "ix_screening_evaluations_review_queue",
            "provider_id",
            "provider_review_required",
            "overall_priority",
            "status",
        ),
        Index(
            "ix_screening_evaluations_appointment",
            "appointment_id",
            postgresql_where=text("appointment_id IS NOT NULL"),
        ),
    )


class ScreeningScoreResult(Base):
    __tablename__ = "screening_score_results"

    id: Mapped[uuid.UUID] = uuid_pk()

    evaluation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("screening_evaluations.id"), nullable=False
    )

    dimension_code: Mapped[str] = mapped_column(String(120), nullable=False)
    raw_score: Mapped[float] = mapped_column(Numeric(14, 4), nullable=False)
    normalised_score: Mapped[float | None] = mapped_column(Numeric(14, 4))
    minimum_score: Mapped[float | None] = mapped_column(Numeric(14, 4))
    maximum_score: Mapped[float | None] = mapped_column(Numeric(14, 4))

    contribution_details: Mapped[list] = mapped_column(JSONB, nullable=False)
    calculation_version: Mapped[str] = mapped_column(String(60), nullable=False)

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())

    __table_args__ = (UniqueConstraint("evaluation_id", "dimension_code", name="ux_screening_score_dimension"),)


class ScreeningRuleMatch(Base):
    __tablename__ = "screening_rule_matches"

    id: Mapped[uuid.UUID] = uuid_pk()

    evaluation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("screening_evaluations.id"), nullable=False
    )

    rule_code: Mapped[str] = mapped_column(String(120), nullable=False)
    rule_category: Mapped[str] = mapped_column(String(30), nullable=False)
    evaluation_order: Mapped[int] = mapped_column(Integer, nullable=False)
    matched: Mapped[bool] = mapped_column(Boolean, nullable=False)
    matched_conditions: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    applied_actions: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())

    __table_args__ = (UniqueConstraint("evaluation_id", "rule_code", name="ux_screening_rule_match"),)


class ScreeningOutcome(Base):
    __tablename__ = "screening_outcomes"

    id: Mapped[uuid.UUID] = uuid_pk()

    evaluation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("screening_evaluations.id"), nullable=False
    )

    outcome_type: Mapped[str] = mapped_column(String(50), nullable=False)
    outcome_code: Mapped[str] = mapped_column(String(120), nullable=False)
    outcome_value: Mapped[dict] = mapped_column(JSONB, nullable=False)
    source_type: Mapped[str] = mapped_column(String(30), nullable=False)
    source_reference: Mapped[str | None] = mapped_column(String(255))
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())

    __table_args__ = (
        CheckConstraint(
            "outcome_type IN ('TRIAGE_PRIORITY','BOOKING_ELIGIBILITY','PROVIDER_REVIEW',"
            "'PATIENT_GUIDANCE','FOLLOW_UP_REQUIREMENT')",
            name="screening_outcome_type_check",
        ),
        CheckConstraint(
            "source_type IN ('AUTOMATED_RULE','PROVIDER_REVIEW','ADMINISTRATIVE')",
            name="screening_outcome_source_check",
        ),
        Index("ix_screening_outcomes_evaluation", "evaluation_id", "outcome_type", "active"),
    )


class ScreeningFlag(Base):
    __tablename__ = "screening_flags"

    id: Mapped[uuid.UUID] = uuid_pk()

    evaluation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("screening_evaluations.id"), nullable=False
    )

    flag_code: Mapped[str] = mapped_column(String(120), nullable=False)
    severity: Mapped[str] = mapped_column(String(20), nullable=False)
    source_rule_code: Mapped[str | None] = mapped_column(String(120))
    status: Mapped[str] = mapped_column(String(30), nullable=False, default="OPEN")
    resolution_comments: Mapped[str | None] = mapped_column(Text)
    resolved_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    resolved_at: Mapped[datetime.datetime | None] = mapped_column()

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())

    __table_args__ = (
        CheckConstraint("severity IN ('INFO','LOW','MEDIUM','HIGH','CRITICAL')", name="screening_flag_severity_check"),
        CheckConstraint("status IN ('OPEN','ACKNOWLEDGED','RESOLVED','DISMISSED')", name="screening_flag_status_check"),
        Index("ix_screening_flags_open", "evaluation_id", "status", "severity"),
    )


class ScreeningRecommendation(Base):
    __tablename__ = "screening_recommendations"

    id: Mapped[uuid.UUID] = uuid_pk()

    evaluation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("screening_evaluations.id"), nullable=False
    )

    recommendation_code: Mapped[str] = mapped_column(String(120), nullable=False)
    audience: Mapped[str] = mapped_column(String(30), nullable=False)
    message_template_code: Mapped[str] = mapped_column(String(150), nullable=False)
    priority: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    source_rule_code: Mapped[str | None] = mapped_column(String(120))
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())

    __table_args__ = (
        CheckConstraint(
            "audience IN ('PATIENT','PROVIDER','BACK_OFFICE')", name="screening_recommendation_audience_check"
        ),
        Index("ix_screening_recommendations_evaluation", "evaluation_id", "audience", "active"),
    )


class ScreeningProviderReview(Base):
    __tablename__ = "screening_provider_reviews"

    id: Mapped[uuid.UUID] = uuid_pk()

    evaluation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("screening_evaluations.id"), nullable=False
    )
    provider_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    assigned_reviewer_user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))

    status: Mapped[str] = mapped_column(String(30), nullable=False, default="PENDING")
    due_at: Mapped[datetime.datetime | None] = mapped_column()
    started_at: Mapped[datetime.datetime | None] = mapped_column()
    completed_at: Mapped[datetime.datetime | None] = mapped_column()

    decision: Mapped[str | None] = mapped_column(String(50))
    final_priority: Mapped[str | None] = mapped_column(String(30))
    booking_eligibility: Mapped[str | None] = mapped_column(String(30))
    comments: Mapped[str | None] = mapped_column(Text)
    patient_message_code: Mapped[str | None] = mapped_column(String(150))

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now(), onupdate=func.now())

    version: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)

    __mapper_args__ = {"version_id_col": version}

    __table_args__ = (
        CheckConstraint(
            "status IN ('PENDING','IN_PROGRESS','COMPLETED','CANCELLED','EXPIRED')",
            name="screening_provider_review_status_check",
        ),
        CheckConstraint(
            "decision IS NULL OR decision IN ("
            "'ACCEPT_AUTOMATED_OUTCOME','UPGRADE_PRIORITY','DOWNGRADE_PRIORITY','REQUEST_MORE_INFORMATION',"
            "'ALLOW_BOOKING','BLOCK_BOOKING','MARK_NOT_CLINICALLY_APPLICABLE','REFER_TO_EMERGENCY_GUIDANCE')",
            name="screening_provider_review_decision_check",
        ),
        Index("ix_screening_provider_review_queue", "provider_id", "status", "due_at"),
    )


class ScreeningProviderReviewHistory(Base):
    __tablename__ = "screening_provider_review_history"

    id: Mapped[uuid.UUID] = uuid_pk()

    review_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("screening_provider_reviews.id"), nullable=False
    )

    action: Mapped[str] = mapped_column(String(50), nullable=False)
    actor_user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    previous_values: Mapped[dict | None] = mapped_column(JSONB)
    new_values: Mapped[dict | None] = mapped_column(JSONB)
    reason: Mapped[str | None] = mapped_column(Text)

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())

    __table_args__ = (Index("ix_screening_provider_review_history", "review_id", "created_at"),)


class ScreeningEmergencyAcknowledgement(Base):
    __tablename__ = "screening_emergency_acknowledgements"

    id: Mapped[uuid.UUID] = uuid_pk()

    evaluation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("screening_evaluations.id"), nullable=False
    )

    acknowledged_by_user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    respondent_type: Mapped[str] = mapped_column(String(40), nullable=False)
    selected_action: Mapped[str | None] = mapped_column(String(100))
    guidance_code: Mapped[str] = mapped_column(String(150), nullable=False)
    guidance_version: Mapped[str] = mapped_column(String(60), nullable=False)

    acknowledged_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())
    ip_address: Mapped[str | None] = mapped_column(INET)
    user_agent: Mapped[str | None] = mapped_column(Text)

    __table_args__ = (Index("ix_screening_emergency_ack", "evaluation_id", "acknowledged_at"),)


class ScreeningEvaluationStatusHistory(Base):
    __tablename__ = "screening_evaluation_status_history"

    id: Mapped[uuid.UUID] = uuid_pk()

    evaluation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("screening_evaluations.id"), nullable=False
    )

    previous_status: Mapped[str | None] = mapped_column(String(40))
    new_status: Mapped[str] = mapped_column(String(40), nullable=False)
    changed_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    reason_code: Mapped[str | None] = mapped_column(String(100))
    comments: Mapped[str | None] = mapped_column(Text)

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())

    __table_args__ = (Index("ix_screening_evaluation_status_history", "evaluation_id", "created_at"),)


class ScreeningEvaluationProcessedEvent(Base):
    """Idempotent handling of inbound `ScreeningResponseSubmitted` events
    (spec section 6) — same shape and rationale as
    `app.modules.appointments.domain.models.AppointmentProcessedEvent`.
    """

    __tablename__ = "screening_evaluation_processed_events"

    event_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)

    event_type: Mapped[str] = mapped_column(String(150), nullable=False)
    processed_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())


class EventOutbox(Base):
    """Screening evaluation module's own transactional outbox (spec 3.1,
    19). See `EventOutbox`'s module docstring above for why this isn't
    literally named `event_outbox` despite that being the spec's literal
    name.
    """

    __tablename__ = "screening_event_outbox"

    id: Mapped[uuid.UUID] = uuid_pk()

    event_type: Mapped[str] = mapped_column(String(100), nullable=False)
    aggregate_type: Mapped[str] = mapped_column(String(100), nullable=False, default="ScreeningEvaluation")
    aggregate_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))

    payload: Mapped[dict] = mapped_column(JSONB, nullable=False)

    status: Mapped[str] = mapped_column(String(20), nullable=False, default="PENDING")
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_error: Mapped[str | None] = mapped_column(Text)

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())
    processed_at: Mapped[datetime.datetime | None] = mapped_column()

    __table_args__ = (
        CheckConstraint(
            "status IN ('PENDING','PROCESSING','PROCESSED','FAILED')", name="screening_event_outbox_status_check"
        ),
        Index("ix_screening_event_outbox_pending", "created_at", postgresql_where=text("status = 'PENDING'")),
    )
