"""SQLAlchemy ORM models for every table owned by the Screening
Definitions module (agent-1 spec section 15).

Transcribed as closely to the given DDL as the ORM allows, same approach
`app.modules.appointments.domain.models` already documents taking for its
own spec. Deliberate deviations, each called out at the column/table:

- The spec's own "owned tables" list (section 3.1) names this module's
  outbox table plainly as `event_outbox` — but Identity already owns a
  table with that exact name, and every module since has had to rename
  its own for the same reason. This module's is
  `screening_definitions_event_outbox`, following that precedent.
- `screening_definition_processed_events` has no DDL given anywhere in
  section 15 (only named in the 3.1 ownership list) — modelled with the
  same minimal shape as `app.modules.appointments.domain.models.AppointmentProcessedEvent`
  (event_id PK, event_type, processed_at), the established shape for
  idempotent external-event handling. Unlike Appointments, this module's
  spec describes no inbound event this agent actually consumes yet, so
  the table exists per ownership but has no current writer — a
  documented gap, not an oversight.
- `screening_templates.current_published_version_id` references
  `screening_template_versions`, which is itself created after
  `screening_templates` and references it back — the spec's own section
  15.2 handles this with a deferred `ALTER TABLE ... ADD CONSTRAINT`
  after both tables exist. Modelled here with `use_alter=True` so
  Alembic emits the same two-step DDL.
- A handful of lookup indexes not spelled out as explicit `CREATE INDEX`
  statements anywhere in section 15 (e.g. `ix_screening_sections_version`)
  are added anyway — Postgres does not auto-index a bare foreign-key
  column, and every other module's `models.py` already adds this class of
  supporting index beyond its own spec's literal DDL (e.g. Providers'
  `ix_provider_qualifications_provider`).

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
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.core.model_helpers import uuid_pk

_TEMPLATE_TYPE_VALUES = (
    "'PRE_CONSULTATION','POST_BOOKING','NUTRITION_ASSESSMENT','HEALTH_CAMPAIGN','FOLLOW_UP','GENERAL_ASSESSMENT'"
)
_VERSION_STATUS_VALUES = "'DRAFT','IN_REVIEW','APPROVED','PUBLISHED','RETIRED','REJECTED'"
_QUESTION_TYPE_VALUES = (
    "'SINGLE_CHOICE','MULTIPLE_CHOICE','YES_NO','SHORT_TEXT','LONG_TEXT','INTEGER','DECIMAL','DATE','TIME',"
    "'DATETIME','SCALE','HEIGHT','WEIGHT','TEMPERATURE','BLOOD_PRESSURE','HEART_RATE','OXYGEN_SATURATION',"
    "'FILE_UPLOAD','IMAGE_UPLOAD','MEDICATION_LIST','CONDITION_LIST','ALLERGY_LIST'"
)


class ScreeningTemplate(Base):
    __tablename__ = "screening_templates"

    id: Mapped[uuid.UUID] = uuid_pk()

    code: Mapped[str] = mapped_column(String(120), nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)

    template_type: Mapped[str] = mapped_column(String(50), nullable=False)

    owner_type: Mapped[str] = mapped_column(String(40), nullable=False)
    owner_provider_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    owner_institution_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))

    applicable_provider_types: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    applicable_speciality_ids: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)

    default_language: Mapped[str] = mapped_column(String(20), nullable=False)
    supported_languages: Mapped[list[str]] = mapped_column(JSONB, nullable=False)

    requires_clinical_approval: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    current_published_version_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("screening_template_versions.id", use_alter=True, name="fk_screening_current_published_version"),
    )

    created_by: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now(), onupdate=func.now())
    deleted_at: Mapped[datetime.datetime | None] = mapped_column()

    version: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)

    __mapper_args__ = {"version_id_col": version}

    __table_args__ = (
        CheckConstraint(f"template_type IN ({_TEMPLATE_TYPE_VALUES})", name="screening_template_type_check"),
        CheckConstraint("owner_type IN ('PLATFORM','PROVIDER','INSTITUTION')", name="screening_template_owner_check"),
        CheckConstraint(
            "(owner_type = 'PLATFORM' AND owner_provider_id IS NULL AND owner_institution_id IS NULL) "
            "OR (owner_type = 'PROVIDER' AND owner_provider_id IS NOT NULL) "
            "OR (owner_type = 'INSTITUTION' AND owner_institution_id IS NOT NULL)",
            name="screening_template_owner_reference_check",
        ),
        Index("ux_screening_templates_code", "code", unique=True, postgresql_where=text("deleted_at IS NULL")),
        Index("ix_screening_templates_owner", "owner_type", "owner_provider_id", "owner_institution_id"),
    )


class ScreeningTemplateVersion(Base):
    __tablename__ = "screening_template_versions"

    id: Mapped[uuid.UUID] = uuid_pk()
    template_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("screening_templates.id"), nullable=False
    )

    version_number: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(30), nullable=False, default="DRAFT")

    change_summary: Mapped[str | None] = mapped_column(Text)
    clinical_rationale: Mapped[str | None] = mapped_column(Text)

    introduction_content: Mapped[dict | None] = mapped_column(JSONB)
    completion_content: Mapped[dict | None] = mapped_column(JSONB)
    emergency_disclaimer_content: Mapped[dict | None] = mapped_column(JSONB)

    estimated_completion_minutes: Mapped[int | None] = mapped_column(Integer)

    effective_from: Mapped[datetime.datetime | None] = mapped_column()
    effective_until: Mapped[datetime.datetime | None] = mapped_column()

    immutable: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    submitted_at: Mapped[datetime.datetime | None] = mapped_column()
    approved_at: Mapped[datetime.datetime | None] = mapped_column()
    published_at: Mapped[datetime.datetime | None] = mapped_column()
    retired_at: Mapped[datetime.datetime | None] = mapped_column()

    created_by: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now(), onupdate=func.now())

    version: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)

    __mapper_args__ = {"version_id_col": version}

    __table_args__ = (
        CheckConstraint(f"status IN ({_VERSION_STATUS_VALUES})", name="screening_version_status_check"),
        CheckConstraint("version_number > 0", name="screening_version_number_check"),
        CheckConstraint(
            "effective_until IS NULL OR effective_from IS NULL OR effective_until >= effective_from",
            name="screening_version_effective_dates_check",
        ),
        UniqueConstraint("template_id", "version_number", name="ux_screening_template_version"),
        Index("ix_screening_versions_template", "template_id", "status"),
    )


class ScreeningSection(Base):
    __tablename__ = "screening_sections"

    id: Mapped[uuid.UUID] = uuid_pk()
    version_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("screening_template_versions.id"), nullable=False
    )

    code: Mapped[str] = mapped_column(String(120), nullable=False)
    title: Mapped[dict] = mapped_column(JSONB, nullable=False)
    description: Mapped[dict | None] = mapped_column(JSONB)

    display_order: Mapped[int] = mapped_column(Integer, nullable=False)
    optional: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now(), onupdate=func.now())

    version: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)

    __mapper_args__ = {"version_id_col": version}

    __table_args__ = (
        UniqueConstraint("version_id", "code", name="ux_screening_section_code"),
        UniqueConstraint("version_id", "display_order", name="ux_screening_section_order"),
    )


class ScreeningQuestion(Base):
    __tablename__ = "screening_questions"

    id: Mapped[uuid.UUID] = uuid_pk()
    version_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("screening_template_versions.id"), nullable=False
    )
    section_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("screening_sections.id"), nullable=False
    )

    code: Mapped[str] = mapped_column(String(120), nullable=False)
    question_type: Mapped[str] = mapped_column(String(50), nullable=False)
    prompt: Mapped[dict] = mapped_column(JSONB, nullable=False)
    help_text: Mapped[dict | None] = mapped_column(JSONB)

    required: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    display_order: Mapped[int] = mapped_column(Integer, nullable=False)

    clinical_data_code: Mapped[str | None] = mapped_column(String(150))
    answer_configuration: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)

    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now(), onupdate=func.now())

    version: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)

    __mapper_args__ = {"version_id_col": version}

    __table_args__ = (
        CheckConstraint(f"question_type IN ({_QUESTION_TYPE_VALUES})", name="screening_question_type_check"),
        UniqueConstraint("version_id", "code", name="ux_screening_question_code"),
        UniqueConstraint("section_id", "display_order", name="ux_screening_question_order"),
        Index("ix_screening_questions_version", "version_id"),
    )


class ScreeningQuestionOption(Base):
    __tablename__ = "screening_question_options"

    id: Mapped[uuid.UUID] = uuid_pk()
    question_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("screening_questions.id"), nullable=False
    )

    value_code: Mapped[str] = mapped_column(String(120), nullable=False)
    label: Mapped[dict] = mapped_column(JSONB, nullable=False)
    display_order: Mapped[int] = mapped_column(Integer, nullable=False)

    score_value: Mapped[float | None] = mapped_column(Numeric(12, 4))
    metadata_: Mapped[dict] = mapped_column("metadata", JSONB, nullable=False, default=dict)

    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now(), onupdate=func.now())

    __table_args__ = (
        UniqueConstraint("question_id", "value_code", name="ux_screening_option_value"),
        UniqueConstraint("question_id", "display_order", name="ux_screening_option_order"),
    )


class ScreeningVisibilityRule(Base):
    __tablename__ = "screening_visibility_rules"

    id: Mapped[uuid.UUID] = uuid_pk()
    version_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("screening_template_versions.id"), nullable=False
    )

    # Polymorphic reference to either `screening_sections.id` or
    # `screening_questions.id` depending on `target_type` — no FK
    # constraint is possible against two different tables, matching spec
    # 15.6 exactly (no REFERENCES clause given for target_id either).
    target_type: Mapped[str] = mapped_column(String(30), nullable=False)
    target_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)

    expression: Mapped[dict] = mapped_column(JSONB, nullable=False)

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now(), onupdate=func.now())

    __table_args__ = (
        CheckConstraint("target_type IN ('SECTION','QUESTION')", name="screening_visibility_target_type_check"),
        Index("ix_screening_visibility_rules_version", "version_id"),
        Index("ix_screening_visibility_rules_target", "target_type", "target_id"),
    )


class ScreeningScoringDimension(Base):
    __tablename__ = "screening_scoring_dimensions"

    id: Mapped[uuid.UUID] = uuid_pk()
    version_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("screening_template_versions.id"), nullable=False
    )

    code: Mapped[str] = mapped_column(String(120), nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)

    minimum_score: Mapped[float | None] = mapped_column(Numeric(12, 4))
    maximum_score: Mapped[float | None] = mapped_column(Numeric(12, 4))
    aggregation_method: Mapped[str] = mapped_column(String(30), nullable=False, default="SUM")

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())

    __table_args__ = (
        CheckConstraint(
            "aggregation_method IN ('SUM','MAX','MIN','AVERAGE','COUNT')", name="screening_scoring_aggregation_check"
        ),
        UniqueConstraint("version_id", "code", name="ux_screening_dimension_code"),
    )


class ScreeningScoringRule(Base):
    __tablename__ = "screening_scoring_rules"

    id: Mapped[uuid.UUID] = uuid_pk()
    dimension_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("screening_scoring_dimensions.id"), nullable=False
    )

    # References a question by its stable `code`, not its row id — same
    # convention every rule type in this module uses (see module
    # docstring in `application/version_service.py` re: cloning).
    question_code: Mapped[str] = mapped_column(String(120), nullable=False)
    answer_matcher: Mapped[dict] = mapped_column(JSONB, nullable=False)
    score: Mapped[float] = mapped_column(Numeric(12, 4), nullable=False)

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())

    __table_args__ = (Index("ix_screening_scoring_rules_dimension", "dimension_id"),)


class ScreeningEvaluationRule(Base):
    __tablename__ = "screening_evaluation_rules"

    id: Mapped[uuid.UUID] = uuid_pk()
    version_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("screening_template_versions.id"), nullable=False
    )

    code: Mapped[str] = mapped_column(String(120), nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    priority: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    rule_category: Mapped[str] = mapped_column(String(30), nullable=False)
    stop_processing_on_match: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now(), onupdate=func.now())

    __table_args__ = (
        CheckConstraint(
            "rule_category IN ('EMERGENCY','URGENT','STANDARD','ADMINISTRATIVE','ELIGIBILITY','SCORING','FOLLOW_UP')",
            name="screening_rule_category_check",
        ),
        UniqueConstraint("version_id", "code", name="ux_screening_evaluation_rule_code"),
    )


class ScreeningRuleCondition(Base):
    """Exactly one row per `screening_evaluation_rules` row in practice —
    the whole AND/OR/NOT condition tree is stored as a single JSONB blob
    (matching spec 13.1's single `conditions` key), enforced by
    application code rather than a DB uniqueness constraint (the spec's
    own DDL declares none), same discretion used elsewhere in this
    codebase when DDL doesn't spell out an invariant it clearly implies.
    """

    __tablename__ = "screening_rule_conditions"

    id: Mapped[uuid.UUID] = uuid_pk()
    rule_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("screening_evaluation_rules.id"), nullable=False
    )

    condition_expression: Mapped[dict] = mapped_column(JSONB, nullable=False)

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())

    __table_args__ = (Index("ix_screening_rule_conditions_rule", "rule_id"),)


class ScreeningRuleAction(Base):
    __tablename__ = "screening_rule_actions"

    id: Mapped[uuid.UUID] = uuid_pk()
    rule_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("screening_evaluation_rules.id"), nullable=False
    )

    action_type: Mapped[str] = mapped_column(String(60), nullable=False)
    configuration: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    display_order: Mapped[int] = mapped_column(Integer, nullable=False)

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())

    __table_args__ = (
        CheckConstraint(
            "action_type IN ('SET_PRIORITY','ADD_FLAG','ADD_RECOMMENDATION','REQUIRE_PROVIDER_REVIEW',"
            "'BLOCK_BOOKING','ALLOW_BOOKING','REQUIRE_EMERGENCY_ACKNOWLEDGEMENT','REQUEST_FOLLOW_UP_QUESTIONNAIRE')",
            name="screening_rule_action_type_check",
        ),
        Index("ix_screening_rule_actions_rule", "rule_id", "display_order"),
    )


class ScreeningTemplateApproval(Base):
    __tablename__ = "screening_template_approvals"

    id: Mapped[uuid.UUID] = uuid_pk()
    version_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("screening_template_versions.id"), nullable=False
    )

    reviewer_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    decision: Mapped[str | None] = mapped_column(String(30))
    checklist_results: Mapped[dict | None] = mapped_column(JSONB)
    comments: Mapped[str | None] = mapped_column(Text)

    assigned_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())
    decided_at: Mapped[datetime.datetime | None] = mapped_column()

    __table_args__ = (
        CheckConstraint(
            "decision IS NULL OR decision IN ('APPROVED','REJECTED','CHANGES_REQUIRED')",
            name="screening_approval_decision_check",
        ),
        Index("ix_screening_approvals_version", "version_id"),
    )


class ScreeningTemplateStatusHistory(Base):
    __tablename__ = "screening_template_status_history"

    id: Mapped[uuid.UUID] = uuid_pk()
    version_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("screening_template_versions.id"), nullable=False
    )

    previous_status: Mapped[str | None] = mapped_column(String(30))
    new_status: Mapped[str] = mapped_column(String(30), nullable=False)

    changed_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    reason_code: Mapped[str | None] = mapped_column(String(100))
    comments: Mapped[str | None] = mapped_column(Text)

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())

    __table_args__ = (Index("ix_screening_status_history_version", "version_id", "created_at"),)


class ScreeningDefinitionProcessedEvent(Base):
    """Idempotent handling of inbound external events — see module
    docstring. No current writer.
    """

    __tablename__ = "screening_definition_processed_events"

    event_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)

    event_type: Mapped[str] = mapped_column(String(150), nullable=False)
    processed_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())


class EventOutbox(Base):
    """Screening Definitions module's own transactional outbox (spec 3.1,
    17). Same shape and rationale as every other module's `event_outbox`
    — see `app.modules.providers.domain.models.EventOutbox`'s docstring
    for why this table isn't literally named `event_outbox`.
    """

    __tablename__ = "screening_definitions_event_outbox"

    id: Mapped[uuid.UUID] = uuid_pk()

    event_type: Mapped[str] = mapped_column(String(100), nullable=False)
    aggregate_type: Mapped[str] = mapped_column(String(100), nullable=False, default="ScreeningTemplate")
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
            name="screening_definitions_event_outbox_status_check",
        ),
        Index(
            "ix_screening_definitions_event_outbox_pending", "created_at", postgresql_where=text("status = 'PENDING'")
        ),
    )
