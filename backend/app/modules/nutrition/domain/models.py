"""SQLAlchemy ORM models for the Nutrition module (Nutrition spec section 23).

Iteration 1 (foundation: engagement/member aggregates), Iteration 2
(assessment/facts, goals, measurements), and all of Iteration 3 — the
calculation engine (`nutrition_calculation_records`) and the recipe layer
(`nutrition_recipe_templates`/`_versions`/`_ingredients`) — from the spec's
own recommended implementation sequence (section 38) are built. See
NUTRITION_MODULE_HANDOFF.md for exactly which tables/columns from the full
spec are still deferred and why — most notably the whole plan aggregate
(Iteration 4) and everything downstream of it.

Deliberate deviations from the literal spec DDL:

- Outbox table is `nutrition_event_outbox`, not the spec's plain
  `event_outbox` — Identity already owns that name; every module since has
  followed the `<module>_event_outbox` convention instead.
- No `nutrition_idempotency_records` table (spec 23.26) — like every
  other module, HTTP-level idempotency uses the single shared
  `idempotency_keys` table (`app.core.idempotency`) instead of a per-module
  one.
- No `nutrition_inbox_events`/`nutrition_processed_events`/
  `nutrition_source_projections` (spec 23.25) — nothing in this build
  consumes a real external event feed yet (Identity/Providers/Consent/
  Screening/Medical-Records/Food-Catalogue events are all listed in spec
  20.2, but no producer of most of those exists as a real, wired event
  source in this codebase yet either). Added once a real consumer is
  built, same reasoning Orders documented for its own trimmed
  `order_processed_events`.
- **One polymorphic `nutrition_status_history` table**, not one per
  aggregate — this matches the spec's own section 4.2 table list (a
  single `nutrition_status_history`, unlike the Orders spec, which named
  three separate history tables). `entity_type` discriminates
  ENGAGEMENT/ASSESSMENT/GOAL; `entity_id` is a bare UUID with no FK since
  it points at different tables depending on `entity_type`.
- `nutrition_assessments` drops the five separate
  `screening_definition_id`/`_version`/`screening_assignment_id`/
  `screening_session_id`/`screening_response_id` columns down to one bare
  `screening_response_id` — validated for existence and patient ownership
  against the real `screening_runtime` module at assessment-creation time
  (`app.modules.nutrition.infrastructure.screening_adapter.ScreeningAdapter`),
  but the finer-grained per-definition/assignment/session columns
  themselves aren't reintroduced, since nothing in this build reads them
  back. Also drops `response_snapshot_hash`,
  `safety_context_*` (no safety-context adapter yet — Iteration 4),
  `reviewed_by_*` (no separate professional-review step distinct from
  authoring is built), and `superseded_by_assessment_id`/`void_reason_code`
  (no supersede/void endpoint is built — `SUPERSEDED`/`VOIDED` stay
  declared-but-unreachable `AssessmentStatus` values).
- `nutrition_assessment_facts` drops `fact_sequence` (this build's
  `PUT .../facts/{factCode}` always upserts in place, so
  `(assessment_id, fact_category, fact_code)` alone is the natural key —
  the multi-sequence-per-code case isn't exercised), `value_encrypted`,
  `source_reference_type`/`source_version`, `sensitivity`,
  `effective_from`/`effective_until`, and `supersedes_fact_id`/
  `superseded_at` (drafts are mutated in place; only a *completed*
  assessment's facts become immutable, enforced by the DB trigger in the
  migration, not a supersede chain).
- `nutrition_goals` drops `progress_method_code`/`_version` (no progress-
  tracking method framework yet — Iteration 7),
  `reviewed_by_provider_id`/`reviewed_at` (no separate goal-review step),
  and `supersedes_goal_id`/`superseded_by_goal_id` (no supersede endpoint
  — spec section 13 has no such API; `SUPERSEDED` stays a declared-but-
  unreachable `GoalStatus`). `baseline_measurement_id` is a bare UUID with
  no FK (not a cross-module reference, an exception to the rule above) —
  a real FK would form an unresolvable cycle with
  `nutrition_measurements.goal_id` (autogenerate/SQLAlchemy can't
  topologically sort DDL for two tables with mutual FKs); see the column's
  own comment.
- `nutrition_measurements` drops `plan_assignment_id` (no assignments yet
  — Iteration 5), `measurement_site_code`, `source_system`/
  `external_event_id`/`device_connection_id` (no device integration yet —
  spec's own Device Integration port, Iteration 6+), `validation_flags`
  (no validation engine writes here yet), `formula_code`/`formula_version`/
  `calculation_record_id` (no calculation engine yet — Iteration 3),
  `supersedes_measurement_id`/`superseded_by_measurement_id`/
  `superseded_at`/`correction_reason_code` (spec section 13's public API
  list has no measurement-correction endpoint — only create and list), and
  `document_id` (no photo-attachment endpoint this session).
- `nutrition_audit_events` drops `subject_version`, `actor_role`,
  `dependant_id`, `session_id`, `ip_address`, `user_agent_hash`,
  `before_hash`/`after_hash` — a leaner forensic record for this session;
  add back once a real audit-detail consumer needs them.
- Columns the spec marks `_encrypted` (`closure_comments_encrypted`,
  `interpreted_summary_encrypted`, `description_encrypted`) are
  `LargeBinary` and really are encrypted, via
  `infrastructure/crypto.NutritionContentCipher` (Fernet, keyed by
  `settings.nutrition_content_encryption_key`). Until 2026-08-01 they
  were plain `Text` holding plaintext — carrying a name that promised
  protection the data did not have. Encrypt on write and decrypt on read
  in the application layer; never read these columns raw.
- Cross-module IDs (patient/dependant/institution/nutritionist-provider/
  nutritionist-user/appointment/consultation user IDs) are bare UUID
  columns with no foreign key, per spec section 4.3 and this codebase's
  module-boundary rule. IDs referencing another row in *this* module
  (`nutrition_engagement_members.engagement_id`,
  `nutrition_assessment_facts.assessment_id`,
  `nutrition_goals.source_assessment_id`/`baseline_measurement_id`, ...)
  are real foreign keys.
- The spec's optional configurable `ux_nutrition_open_engagement_scope`
  partial unique index (COALESCE-based, section 23.2) is created by hand
  in the migration rather than declared here — SQLAlchemy's declarative
  `Index()` can't express a `COALESCE(...)` expression index cleanly, and
  autogenerate can't detect it either way (same reasoning Orders' own
  migration hand-adds sequences/triggers outside the ORM model).

No ORM `relationship()` graph — repositories query with explicit
`select()`/`join()`, matching every other module's `domain/models.py`.
"""

from __future__ import annotations

import datetime
import uuid

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    Numeric,
    SmallInteger,
    String,
    Text,
    Time,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.core.model_helpers import uuid_pk

_QTY = Numeric(18, 6)

_ENGAGEMENT_TYPE_VALUES = (
    "'GENERAL_WELLNESS','CLINICAL_NUTRITION','SPORTS_NUTRITION','PAEDIATRIC','MATERNAL',"
    "'WEIGHT_MANAGEMENT','CHRONIC_CONDITION_SUPPORT','OTHER'"
)
_ENGAGEMENT_STATUS_VALUES = (
    "'PROPOSED','PENDING_CONSENT','PENDING_INTAKE','ACTIVE','PAUSED','COMPLETED','TERMINATED','EXPIRED'"
)
_MEMBER_TYPE_VALUES = "'PROVIDER','PATIENT','DEPENDANT','GUARDIAN','INSTITUTION_USER','CARE_TEAM_USER'"
_MEMBER_ROLE_VALUES = (
    "'PRIMARY_NUTRITIONIST','SUPERVISING_NUTRITIONIST','ASSISTANT','PATIENT','GUARDIAN',"
    "'CARE_TEAM_VIEWER','CARE_COORDINATOR'"
)
_MEMBER_STATUS_VALUES = "'PENDING','ACTIVE','REJECTED','REVOKED','EXPIRED'"
_ASSESSMENT_TYPE_VALUES = (
    "'INITIAL_INTAKE','DIETARY_RECALL','FOOD_FREQUENCY','SPORTS_PERFORMANCE','HYDRATION','FOLLOW_UP',"
    "'PAEDIATRIC','MATERNAL','CONDITION_SUPPORT','CUSTOM'"
)
_ASSESSMENT_STATUS_VALUES = "'DRAFT','IN_PROGRESS','COMPLETED','SUPERSEDED','VOIDED'"
_FACT_CATEGORY_VALUES = (
    "'FOOD_ALLERGY','FOOD_INTOLERANCE','DIETARY_PATTERN','RELIGIOUS_RESTRICTION','ETHICAL_RESTRICTION',"
    "'DISLIKED_FOOD','PREFERRED_FOOD','ACTIVITY_LEVEL','TRAINING_LOAD','HYDRATION_PATTERN','FOOD_BUDGET',"
    "'FOOD_ACCESS','COOKING_ACCESS','MEAL_TIMING','SUPPLEMENT_USE','SLEEP_RECOVERY','REPORTED_SYMPTOM','OTHER'"
)
_FACT_VALUE_TYPE_VALUES = "'BOOLEAN','NUMBER','TEXT','CODE','DATE','QUANTITY','RANGE','CODE_LIST','OBJECT'"
_FACT_SOURCE_VALUES = (
    "'PATIENT_DECLARED','GUARDIAN_DECLARED','NUTRITIONIST_OBSERVED','SCREENING_RESPONSE','MEDICAL_RECORD',"
    "'DEVICE','INSTITUTION_IMPORT'"
)
_FACT_VERIFICATION_VALUES = (
    "'UNVERIFIED','PATIENT_CONFIRMED','PROFESSIONALLY_REVIEWED','CLINICALLY_VERIFIED','DISPUTED','SUPERSEDED'"
)
_GOAL_TYPE_VALUES = (
    "'WEIGHT_CHANGE','BODY_COMPOSITION','PERFORMANCE','ENDURANCE','STRENGTH','RECOVERY','HYDRATION',"
    "'MEAL_REGULARITY','DIETARY_DIVERSITY','MEDICAL_NUTRITION_SUPPORT','GENERAL_WELLNESS','CUSTOM'"
)
_GOAL_STATUS_VALUES = "'DRAFT','PROPOSED','ACTIVE','PAUSED','ACHIEVED','NOT_ACHIEVED','CANCELLED','SUPERSEDED'"
_MEASUREMENT_TYPE_VALUES = (
    "'WEIGHT','HEIGHT','WAIST_CIRCUMFERENCE','HIP_CIRCUMFERENCE','BODY_FAT_PERCENTAGE','LEAN_MASS',"
    "'MUSCLE_MASS','HYDRATION_MARKER','RESTING_ENERGY_ESTIMATE','TRAINING_DURATION','PERFORMANCE_METRIC',"
    "'BMI','CUSTOM'"
)
_MEASUREMENT_SOURCE_VALUES = (
    "'CLIENT_REPORTED','GUARDIAN_REPORTED','NUTRITIONIST_MEASURED','CLINICAL_RECORD_REFERENCE',"
    "'DEVICE_IMPORTED','INSTITUTION_IMPORTED','CALCULATED'"
)
_MEASUREMENT_VERIFICATION_VALUES = "'UNVERIFIED','PENDING_REVIEW','VERIFIED','FLAGGED','REJECTED','SUPERSEDED'"
_ACTOR_TYPE_VALUES = "'PATIENT','PROVIDER','BACK_OFFICE','SYSTEM'"
_ENTITY_TYPE_VALUES = "'ENGAGEMENT','ASSESSMENT','GOAL','PLAN'"
_AUDIT_OUTCOME_VALUES = "'SUCCESS','FAILURE','DENIED'"
_CALCULATION_TYPE_VALUES = (
    "'BMI','BMR','TDEE','ENERGY_TARGET','PROTEIN_TARGET','CARBOHYDRATE_TARGET','FAT_TARGET',"
    "'HYDRATION_TARGET','RECIPE_NUTRIENTS','MEAL_NUTRIENTS','PLAN_NUTRIENTS','GOAL_PROGRESS',"
    "'ADHERENCE_SUMMARY','CUSTOM'"
)
_CALCULATION_STATUS_VALUES = "'COMPLETED','NOT_CALCULABLE','FAILED','SUPERSEDED'"
_CALCULATION_REVIEW_VALUES = "'NOT_REQUIRED','PENDING','ACCEPTED','OVERRIDDEN','REJECTED'"
_RECIPE_STATUS_VALUES = "'ACTIVE','ARCHIVED'"
_RECIPE_VISIBILITY_VALUES = "'PRIVATE','ORGANISATION','PLATFORM'"
_RECIPE_VERSION_STATUS_VALUES = "'DRAFT','PENDING_MODERATION','REJECTED','PUBLISHED','SUPERSEDED','ARCHIVED'"
_PLAN_STATUS_VALUES = "'ACTIVE','ARCHIVED'"
_PLAN_TYPE_VALUES = "'MEAL_PLAN','THERAPEUTIC','SPORTS','WEIGHT_MANAGEMENT','MATERNAL','PAEDIATRIC','OTHER'"
_PLAN_VERSION_STATUS_VALUES = "'DRAFT','PENDING_REVIEW','REJECTED','PUBLISHED','SUPERSEDED','WITHDRAWN'"
_PLAN_VALIDATION_STATUS_VALUES = "'NOT_RUN','PASSED','PASSED_WITH_WARNINGS','FAILED'"
_PLAN_TARGET_SOURCE_VALUES = "'CALCULATION','MANUAL'"
_PLAN_ITEM_TYPE_VALUES = "'RECIPE','FOOD','FREE_TEXT'"
_PLAN_MEAL_CODE_VALUES = (
    "'BREAKFAST','MORNING_SNACK','LUNCH','AFTERNOON_SNACK','DINNER','EVENING_SNACK',"
    "'PRE_WORKOUT','POST_WORKOUT','OTHER'"
)
_PLAN_FINDING_SEVERITY_VALUES = "'INFO','WARNING','ERROR'"


# --- 23.2 — nutrition engagements -------------------------------------------


class NutritionEngagement(Base):
    __tablename__ = "nutrition_engagements"

    id: Mapped[uuid.UUID] = uuid_pk()

    engagement_number: Mapped[str] = mapped_column(String(60), nullable=False, unique=True)

    patient_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    dependant_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))

    primary_nutritionist_provider_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    primary_nutritionist_user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    institution_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))

    engagement_type: Mapped[str] = mapped_column(String(50), nullable=False)
    programme_code: Mapped[str | None] = mapped_column(String(100))
    purpose_code: Mapped[str] = mapped_column(String(100), nullable=False)

    originating_appointment_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    originating_consultation_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))

    patient_timezone: Mapped[str] = mapped_column(String(80), nullable=False)

    status: Mapped[str] = mapped_column(String(40), nullable=False, default="PROPOSED")

    consent_reference_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))

    start_date: Mapped[datetime.date | None] = mapped_column(Date)
    expected_end_date: Mapped[datetime.date | None] = mapped_column(Date)
    ended_at: Mapped[datetime.datetime | None] = mapped_column()
    closure_reason_code: Mapped[str | None] = mapped_column(String(100))
    closure_comments_encrypted: Mapped[bytes | None] = mapped_column(LargeBinary)

    created_by: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now(), onupdate=func.now())

    version: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)

    __mapper_args__ = {"version_id_col": version}

    __table_args__ = (
        CheckConstraint(
            "dependant_id IS NULL OR dependant_id <> patient_id", name="nutrition_engagement_subject_check"
        ),
        CheckConstraint(f"engagement_type IN ({_ENGAGEMENT_TYPE_VALUES})", name="nutrition_engagement_type_check"),
        CheckConstraint(f"status IN ({_ENGAGEMENT_STATUS_VALUES})", name="nutrition_engagement_status_check"),
        CheckConstraint(
            "expected_end_date IS NULL OR start_date IS NULL OR expected_end_date >= start_date",
            name="nutrition_engagement_date_check",
        ),
        Index("ix_nutrition_engagement_patient", "patient_id", "status", "created_at"),
        Index("ix_nutrition_engagement_provider", "primary_nutritionist_provider_id", "status", "created_at"),
    )


class NutritionEngagementMember(Base):
    __tablename__ = "nutrition_engagement_members"

    id: Mapped[uuid.UUID] = uuid_pk()

    engagement_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("nutrition_engagements.id"), nullable=False
    )

    member_type: Mapped[str] = mapped_column(String(40), nullable=False)
    role_code: Mapped[str] = mapped_column(String(60), nullable=False)

    user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    provider_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    patient_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    dependant_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    institution_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))

    access_scopes: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)

    status: Mapped[str] = mapped_column(String(30), nullable=False, default="PENDING")
    valid_from: Mapped[datetime.datetime] = mapped_column(server_default=func.now())
    valid_until: Mapped[datetime.datetime | None] = mapped_column()

    invited_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    accepted_at: Mapped[datetime.datetime | None] = mapped_column()
    revoked_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    revoked_at: Mapped[datetime.datetime | None] = mapped_column()
    revoke_reason_code: Mapped[str | None] = mapped_column(String(100))

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now(), onupdate=func.now())

    version: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)

    __mapper_args__ = {"version_id_col": version}

    __table_args__ = (
        CheckConstraint(f"member_type IN ({_MEMBER_TYPE_VALUES})", name="nutrition_member_type_check"),
        CheckConstraint(f"role_code IN ({_MEMBER_ROLE_VALUES})", name="nutrition_member_role_check"),
        CheckConstraint(
            "num_nonnulls(user_id, provider_id, patient_id, dependant_id, institution_id) >= 1",
            name="nutrition_member_identity_check",
        ),
        CheckConstraint(f"status IN ({_MEMBER_STATUS_VALUES})", name="nutrition_member_status_check"),
        CheckConstraint("valid_until IS NULL OR valid_until > valid_from", name="nutrition_member_validity_check"),
        Index("ix_nutrition_members_engagement", "engagement_id", "status", "role_code"),
        Index("ix_nutrition_members_user", "user_id", "status"),
        Index(
            "ux_nutrition_primary_member",
            "engagement_id",
            unique=True,
            postgresql_where=text("role_code = 'PRIMARY_NUTRITIONIST' AND status = 'ACTIVE'"),
        ),
    )


# --- 4.2 — polymorphic status history ---------------------------------------


class NutritionStatusHistory(Base):
    __tablename__ = "nutrition_status_history"

    id: Mapped[uuid.UUID] = uuid_pk()

    entity_type: Mapped[str] = mapped_column(String(30), nullable=False)
    entity_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)

    previous_status: Mapped[str | None] = mapped_column(String(50))
    new_status: Mapped[str] = mapped_column(String(50), nullable=False)

    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    actor_type: Mapped[str] = mapped_column(String(30), nullable=False)
    reason_code: Mapped[str | None] = mapped_column(String(120))

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())

    __table_args__ = (
        CheckConstraint(f"entity_type IN ({_ENTITY_TYPE_VALUES})", name="nutrition_status_history_entity_check"),
        CheckConstraint(f"actor_type IN ({_ACTOR_TYPE_VALUES})", name="nutrition_status_history_actor_type_check"),
        Index("ix_nutrition_status_history_entity", "entity_type", "entity_id", "created_at"),
    )


# --- 23.4 / 23.5 — assessments and facts ------------------------------------


class NutritionAssessment(Base):
    __tablename__ = "nutrition_assessments"

    id: Mapped[uuid.UUID] = uuid_pk()

    engagement_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("nutrition_engagements.id"), nullable=False
    )

    assessment_number: Mapped[str] = mapped_column(String(60), nullable=False, unique=True)
    assessment_type: Mapped[str] = mapped_column(String(50), nullable=False)

    screening_response_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    consultation_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))

    status: Mapped[str] = mapped_column(String(30), nullable=False, default="DRAFT")

    interpreted_summary_encrypted: Mapped[bytes | None] = mapped_column(LargeBinary)

    authored_by_provider_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    authored_by_user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)

    assessment_date: Mapped[datetime.date] = mapped_column(Date, nullable=False)
    completed_at: Mapped[datetime.datetime | None] = mapped_column()

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now(), onupdate=func.now())

    version: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)

    __mapper_args__ = {"version_id_col": version}

    __table_args__ = (
        CheckConstraint(f"assessment_type IN ({_ASSESSMENT_TYPE_VALUES})", name="nutrition_assessment_type_check"),
        CheckConstraint(f"status IN ({_ASSESSMENT_STATUS_VALUES})", name="nutrition_assessment_status_check"),
        Index("ix_nutrition_assessment_engagement", "engagement_id", "assessment_date", "status"),
    )


class NutritionAssessmentFact(Base):
    __tablename__ = "nutrition_assessment_facts"

    id: Mapped[uuid.UUID] = uuid_pk()

    assessment_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("nutrition_assessments.id"), nullable=False
    )

    fact_category: Mapped[str] = mapped_column(String(60), nullable=False)
    fact_code: Mapped[str] = mapped_column(String(120), nullable=False)

    value_type: Mapped[str] = mapped_column(String(30), nullable=False)
    value_json: Mapped[dict] = mapped_column(JSONB, nullable=False)
    unit_code: Mapped[str | None] = mapped_column(String(30))

    source_type: Mapped[str] = mapped_column(String(40), nullable=False)
    source_reference: Mapped[str | None] = mapped_column(String(255))

    verification_status: Mapped[str] = mapped_column(String(40), nullable=False, default="UNVERIFIED")
    safety_critical: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    recorded_by: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    recorded_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now(), onupdate=func.now())

    __table_args__ = (
        CheckConstraint(f"fact_category IN ({_FACT_CATEGORY_VALUES})", name="nutrition_fact_category_check"),
        CheckConstraint(f"value_type IN ({_FACT_VALUE_TYPE_VALUES})", name="nutrition_fact_value_type_check"),
        CheckConstraint(f"source_type IN ({_FACT_SOURCE_VALUES})", name="nutrition_fact_source_check"),
        CheckConstraint(
            f"verification_status IN ({_FACT_VERIFICATION_VALUES})", name="nutrition_fact_verification_check"
        ),
        UniqueConstraint("assessment_id", "fact_category", "fact_code", name="ux_nutrition_assessment_fact"),
        Index("ix_nutrition_facts_assessment", "assessment_id", "fact_category"),
    )


# --- 23.6 — goals -------------------------------------------------------------


class NutritionGoal(Base):
    __tablename__ = "nutrition_goals"

    id: Mapped[uuid.UUID] = uuid_pk()

    engagement_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("nutrition_engagements.id"), nullable=False
    )
    source_assessment_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("nutrition_assessments.id")
    )

    goal_type: Mapped[str] = mapped_column(String(50), nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    description_encrypted: Mapped[bytes | None] = mapped_column(LargeBinary)

    baseline_value: Mapped[float | None] = mapped_column(_QTY)
    baseline_unit_code: Mapped[str | None] = mapped_column(String(30))
    # Bare UUID, no FK: a real FK here would form a cycle with
    # `nutrition_measurements.goal_id` (a measurement can reference the
    # goal it's tracking progress against, and a goal can reference the
    # measurement that established its baseline) — SQLAlchemy warns this
    # can't be topologically sorted for DDL/insert ordering. Neither
    # direction is populated by a write path that needs the other to
    # exist first in this build, so a real FK bought no integrity benefit
    # worth the ordering hazard.
    baseline_measurement_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))

    target_min_value: Mapped[float | None] = mapped_column(_QTY)
    target_preferred_value: Mapped[float | None] = mapped_column(_QTY)
    target_max_value: Mapped[float | None] = mapped_column(_QTY)
    target_unit_code: Mapped[str | None] = mapped_column(String(30))
    target_direction: Mapped[str | None] = mapped_column(String(30))

    priority: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=3)
    safety_classification: Mapped[str] = mapped_column(String(30), nullable=False, default="STANDARD")
    status: Mapped[str] = mapped_column(String(30), nullable=False, default="DRAFT")

    start_date: Mapped[datetime.date | None] = mapped_column(Date)
    target_date: Mapped[datetime.date | None] = mapped_column(Date)

    patient_agreed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    patient_agreed_at: Mapped[datetime.datetime | None] = mapped_column()

    created_by: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now(), onupdate=func.now())

    version: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)

    __mapper_args__ = {"version_id_col": version}

    __table_args__ = (
        CheckConstraint(f"goal_type IN ({_GOAL_TYPE_VALUES})", name="nutrition_goal_type_check"),
        CheckConstraint(f"status IN ({_GOAL_STATUS_VALUES})", name="nutrition_goal_status_check"),
        CheckConstraint("priority BETWEEN 1 AND 5", name="nutrition_goal_priority_check"),
        CheckConstraint(
            "target_min_value IS NULL OR target_preferred_value IS NULL OR target_min_value <= target_preferred_value",
            name="nutrition_goal_target_order_check",
        ),
        CheckConstraint(
            "target_max_value IS NULL OR target_preferred_value IS NULL OR target_preferred_value <= target_max_value",
            name="nutrition_goal_target_max_check",
        ),
        CheckConstraint(
            "target_date IS NULL OR start_date IS NULL OR target_date >= start_date", name="nutrition_goal_date_check"
        ),
        Index("ix_nutrition_goals_engagement", "engagement_id", "status", "priority", "target_date"),
    )


# --- 23.7 — measurements -------------------------------------------------------


class NutritionMeasurement(Base):
    __tablename__ = "nutrition_measurements"

    id: Mapped[uuid.UUID] = uuid_pk()

    engagement_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("nutrition_engagements.id"), nullable=False
    )
    patient_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    dependant_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    goal_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("nutrition_goals.id"))

    measurement_type: Mapped[str] = mapped_column(String(60), nullable=False)

    original_value: Mapped[float] = mapped_column(_QTY, nullable=False)
    original_unit_code: Mapped[str] = mapped_column(String(30), nullable=False)
    canonical_value: Mapped[float] = mapped_column(_QTY, nullable=False)
    canonical_unit_code: Mapped[str] = mapped_column(String(30), nullable=False)

    method_code: Mapped[str | None] = mapped_column(String(100))

    source_type: Mapped[str] = mapped_column(String(40), nullable=False)
    verification_status: Mapped[str] = mapped_column(String(30), nullable=False, default="UNVERIFIED")

    measured_at: Mapped[datetime.datetime] = mapped_column(nullable=False)
    measured_timezone: Mapped[str] = mapped_column(String(80), nullable=False)

    recorded_by_user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    recorded_by_provider_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    recorded_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())
    version: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)

    __mapper_args__ = {"version_id_col": version}

    __table_args__ = (
        CheckConstraint(f"measurement_type IN ({_MEASUREMENT_TYPE_VALUES})", name="nutrition_measurement_type_check"),
        CheckConstraint(f"source_type IN ({_MEASUREMENT_SOURCE_VALUES})", name="nutrition_measurement_source_check"),
        CheckConstraint(
            f"verification_status IN ({_MEASUREMENT_VERIFICATION_VALUES})",
            name="nutrition_measurement_verification_check",
        ),
        CheckConstraint("measurement_type = 'CUSTOM' OR original_value >= 0", name="nutrition_measurement_value_check"),
        Index("ix_nutrition_measurement_engagement", "engagement_id", "measurement_type", "measured_at"),
        Index("ix_nutrition_measurement_patient", "patient_id", "measured_at"),
    )


# --- 23.28 — audit events (trimmed) --------------------------------------------


class NutritionAuditEvent(Base):
    """Trimmed forensic record — see module docstring for dropped columns."""

    __tablename__ = "nutrition_audit_events"

    id: Mapped[uuid.UUID] = uuid_pk()

    event_type: Mapped[str] = mapped_column(String(120), nullable=False)
    action: Mapped[str] = mapped_column(String(120), nullable=False)

    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    actor_provider_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))

    engagement_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    patient_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))

    subject_type: Mapped[str | None] = mapped_column(String(100))
    subject_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))

    outcome: Mapped[str] = mapped_column(String(30), nullable=False)
    reason_code: Mapped[str | None] = mapped_column(String(100))

    audit_metadata: Mapped[dict] = mapped_column("metadata", JSONB, nullable=False, default=dict)

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())

    __table_args__ = (
        CheckConstraint(f"outcome IN ({_AUDIT_OUTCOME_VALUES})", name="nutrition_audit_outcome_check"),
        Index("ix_nutrition_audit_actor", "actor_user_id", "created_at"),
        Index("ix_nutrition_audit_engagement", "engagement_id", "created_at"),
    )


# --- 23.27 — event outbox ------------------------------------------------------


class NutritionEventOutbox(Base):
    """Named `nutrition_event_outbox`, not the spec's plain `event_outbox` —
    Identity already owns that table name; every module since has renamed
    its own the same way (`orders_event_outbox`, etc.).
    """

    __tablename__ = "nutrition_event_outbox"

    id: Mapped[uuid.UUID] = uuid_pk()

    event_type: Mapped[str] = mapped_column(String(150), nullable=False)
    aggregate_type: Mapped[str] = mapped_column(String(100), nullable=False)
    aggregate_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))

    payload: Mapped[dict] = mapped_column(JSONB, nullable=False)

    status: Mapped[str] = mapped_column(String(30), nullable=False, default="PENDING")
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_error: Mapped[str | None] = mapped_column(Text)

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())
    processed_at: Mapped[datetime.datetime | None] = mapped_column()

    __table_args__ = (
        CheckConstraint(
            "status IN ('PENDING','PROCESSING','PROCESSED','FAILED')", name="nutrition_outbox_status_check"
        ),
        Index("ix_nutrition_outbox_due", "status", "created_at"),
    )


# --- 23.8 — calculation records ------------------------------------------------


class NutritionCalculationRecord(Base):
    """One immutable-in-practice record per calculation run (spec 23.8).

    Built to the spec's DDL with two deviations, both consistent with the
    rest of this module:

    - `override_rationale_encrypted` is a plain `Text` column — no
      field-level encryption key is provisioned for Nutrition yet, the same
      documented gap `closure_comments_encrypted` and
      `interpreted_summary_encrypted` already carry.
    - `override_evidence_document_id` is a bare UUID with no FK: Documents
      exists only as a shared mock port (`app.shared.documents.port`), and
      nothing in this build populates the column.

    Not versioned with an optimistic-lock `version` column, unlike most
    aggregates here — and the spec's DDL doesn't give it one either. A
    record is written once and then only ever *closed out* by a review
    (which is guarded by a `review_status` state check) or superseded by a
    new record pointing back via `supersedes_calculation_id`. There is no
    edit path for the calculated values themselves, which is what makes
    "configuration changes do not alter historical results" (spec 21.6)
    hold structurally rather than by convention.
    """

    __tablename__ = "nutrition_calculation_records"

    id: Mapped[uuid.UUID] = uuid_pk()

    engagement_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("nutrition_engagements.id"), nullable=False
    )

    subject_type: Mapped[str] = mapped_column(String(50), nullable=False)
    subject_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))

    calculation_type: Mapped[str] = mapped_column(String(60), nullable=False)
    formula_code: Mapped[str] = mapped_column(String(120), nullable=False)
    formula_version: Mapped[str] = mapped_column(String(50), nullable=False)
    policy_version: Mapped[str] = mapped_column(String(50), nullable=False)

    input_snapshot: Mapped[dict] = mapped_column(JSONB, nullable=False)
    input_hash: Mapped[str] = mapped_column(String(128), nullable=False)
    assumptions_snapshot: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)

    raw_result_value: Mapped[float | None] = mapped_column(_QTY)
    final_result_value: Mapped[float | None] = mapped_column(_QTY)
    result_unit_code: Mapped[str | None] = mapped_column(String(30))
    result_snapshot: Mapped[dict] = mapped_column(JSONB, nullable=False)
    rounding_strategy: Mapped[str | None] = mapped_column(String(50))

    calculation_status: Mapped[str] = mapped_column(String(30), nullable=False)
    warnings: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    safety_clamped: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    review_status: Mapped[str] = mapped_column(String(30), nullable=False, default="NOT_REQUIRED")
    reviewed_by_provider_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    reviewed_by_user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    reviewed_at: Mapped[datetime.datetime | None] = mapped_column()

    override_value: Mapped[float | None] = mapped_column(_QTY)
    override_unit_code: Mapped[str | None] = mapped_column(String(30))
    override_reason_code: Mapped[str | None] = mapped_column(String(100))
    override_rationale_encrypted: Mapped[str | None] = mapped_column(Text)
    override_evidence_document_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    overridden_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    overridden_at: Mapped[datetime.datetime | None] = mapped_column()

    calculated_by_type: Mapped[str] = mapped_column(String(30), nullable=False)
    calculated_by_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    calculated_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())

    supersedes_calculation_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("nutrition_calculation_records.id")
    )

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())

    __table_args__ = (
        CheckConstraint(f"calculation_type IN ({_CALCULATION_TYPE_VALUES})", name="nutrition_calculation_type_check"),
        CheckConstraint(
            f"calculation_status IN ({_CALCULATION_STATUS_VALUES})", name="nutrition_calculation_status_check"
        ),
        CheckConstraint(f"review_status IN ({_CALCULATION_REVIEW_VALUES})", name="nutrition_calculation_review_check"),
        CheckConstraint(f"calculated_by_type IN ({_ACTOR_TYPE_VALUES})", name="nutrition_calculation_actor_check"),
        # A clamped result must keep both numbers — spec 21.6's "store raw
        # and final values when a safety clamp is applied", enforced rather
        # than merely intended.
        CheckConstraint(
            "NOT safety_clamped OR (raw_result_value IS NOT NULL AND final_result_value IS NOT NULL)",
            name="nutrition_calculation_clamp_values_check",
        ),
        # An override is only meaningful with a value and a reason, and only
        # in the OVERRIDDEN state.
        CheckConstraint(
            "review_status <> 'OVERRIDDEN' OR (override_value IS NOT NULL AND override_reason_code IS NOT NULL)",
            name="nutrition_calculation_override_check",
        ),
        Index("ix_nutrition_calculation_engagement", "engagement_id", "calculation_type", text("calculated_at DESC")),
        Index("ix_nutrition_calculation_subject", "subject_type", "subject_id", text("calculated_at DESC")),
    )


# --- 23.9 — recipe templates, versions, and ingredients ----------------------


class NutritionRecipeTemplate(Base):
    """The stable identity of a recipe (spec 15, 23.9).

    Deliberately thin: a template holds *who owns this recipe, what it is
    called, and who may see it*, and nothing that can change without being
    a new version. Everything a nutritionist could edit — ingredients,
    servings, method — lives on `NutritionRecipeVersion`, which is what
    makes "the nutrients on a published recipe are the nutrients of the
    recipe somebody was actually given" true rather than aspirational.

    `current_version_id` is a bare UUID with no FK, an exception to
    "same-module references get a real FK" for the same reason
    `nutrition_goals.baseline_measurement_id` is one: a real FK here would
    form an unresolvable cycle with `nutrition_recipe_versions.recipe_id`
    (each table's row has to exist before the other's can point at it).
    """

    __tablename__ = "nutrition_recipe_templates"

    id: Mapped[uuid.UUID] = uuid_pk()

    recipe_number: Mapped[str] = mapped_column(String(60), nullable=False, unique=True)

    owner_provider_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    owner_user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)

    title: Mapped[str] = mapped_column(String(300), nullable=False)
    summary: Mapped[str | None] = mapped_column(Text)
    cuisine_code: Mapped[str | None] = mapped_column(String(80))
    tags: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)

    status: Mapped[str] = mapped_column(String(30), nullable=False, default="ACTIVE")
    visibility_scope: Mapped[str] = mapped_column(String(30), nullable=False, default="PRIVATE")

    current_version_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    published_version_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))

    created_by: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now(), onupdate=func.now())
    archived_at: Mapped[datetime.datetime | None] = mapped_column()

    version: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)

    __mapper_args__ = {"version_id_col": version}

    __table_args__ = (
        CheckConstraint(f"status IN ({_RECIPE_STATUS_VALUES})", name="nutrition_recipe_status_check"),
        CheckConstraint(f"visibility_scope IN ({_RECIPE_VISIBILITY_VALUES})", name="nutrition_recipe_visibility_check"),
        Index("ix_nutrition_recipes_owner", "owner_provider_id", "status", text("created_at DESC")),
        Index(
            "ix_nutrition_recipes_published",
            "visibility_scope",
            text("updated_at DESC"),
            postgresql_where=text("published_version_id IS NOT NULL AND status = 'ACTIVE'"),
        ),
    )


class NutritionRecipeVersion(Base):
    """One immutable-once-published revision of a recipe (spec 15).

    `nutrient_summary` and `computation_snapshot` are recomputed on every
    ingredient or serving change while the version is `DRAFT`, and frozen
    from the moment it leaves `DRAFT`. `computation_snapshot` holds the
    per-ingredient contributions and the food-catalogue versions they came
    from, which is what stops a later catalogue revision silently
    reinterpreting a recipe somebody already published — the same reason
    `nutrition_calculation_records` keeps its `input_snapshot`.

    No `calculation_record_id`: recipe nutrients deliberately do **not**
    live in `nutrition_calculation_records` (engagement-scoped, single-
    valued). See `domain/recipe_nutrients.py`'s docstring.
    """

    __tablename__ = "nutrition_recipe_versions"

    id: Mapped[uuid.UUID] = uuid_pk()

    recipe_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("nutrition_recipe_templates.id"), nullable=False
    )
    version_number: Mapped[int] = mapped_column(Integer, nullable=False)

    status: Mapped[str] = mapped_column(String(30), nullable=False, default="DRAFT")

    servings: Mapped[float] = mapped_column(_QTY, nullable=False)
    serving_size_value: Mapped[float | None] = mapped_column(_QTY)
    serving_size_unit_code: Mapped[str | None] = mapped_column(String(80))

    preparation_time_minutes: Mapped[int | None] = mapped_column(Integer)
    method_steps: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)

    nutrient_summary: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    computation_snapshot: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    allergen_summary: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)

    submitted_at: Mapped[datetime.datetime | None] = mapped_column()
    submitted_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    moderated_at: Mapped[datetime.datetime | None] = mapped_column()
    moderated_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    moderation_reason_code: Mapped[str | None] = mapped_column(String(120))
    moderation_comments: Mapped[str | None] = mapped_column(Text)

    published_at: Mapped[datetime.datetime | None] = mapped_column()
    superseded_by_version_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))

    created_by: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now(), onupdate=func.now())

    version: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)

    __mapper_args__ = {"version_id_col": version}

    __table_args__ = (
        CheckConstraint(f"status IN ({_RECIPE_VERSION_STATUS_VALUES})", name="nutrition_recipe_version_status_check"),
        CheckConstraint("servings > 0", name="nutrition_recipe_version_servings_check"),
        CheckConstraint(
            "serving_size_value IS NULL OR serving_size_value > 0", name="nutrition_recipe_version_serving_size_check"
        ),
        CheckConstraint(
            "preparation_time_minutes IS NULL OR preparation_time_minutes >= 0",
            name="nutrition_recipe_version_prep_time_check",
        ),
        # A published version must carry the numbers it was published with:
        # publishing an empty summary would give a nutritionist a recipe
        # whose nutrients silently read as "{}" to every consumer.
        CheckConstraint(
            "status <> 'PUBLISHED' OR (published_at IS NOT NULL AND nutrient_summary <> '{}'::jsonb)",
            name="nutrition_recipe_version_published_check",
        ),
        CheckConstraint(
            "status <> 'REJECTED' OR moderation_reason_code IS NOT NULL",
            name="nutrition_recipe_version_rejection_check",
        ),
        UniqueConstraint("recipe_id", "version_number", name="ux_nutrition_recipe_version_number"),
        # At most one draft per recipe at a time. Without this, two parallel
        # "start a new draft" calls each produce a draft and the second
        # publish silently discards the first's work.
        Index(
            "ux_nutrition_recipe_open_draft",
            "recipe_id",
            unique=True,
            postgresql_where=text("status IN ('DRAFT', 'PENDING_MODERATION')"),
        ),
        Index("ix_nutrition_recipe_versions_recipe", "recipe_id", text("version_number DESC")),
    )


class NutritionRecipeIngredient(Base):
    """One food line of a recipe version (spec 15, 23.9).

    `food_snapshot` and `nutrient_contribution` are captured at the moment
    the ingredient is added or last recomputed, from the Food Catalogue
    version named in `food_catalogue_version`. Reading them back never
    re-queries the catalogue, which is what keeps a published recipe stable.

    `canonical_quantity_g` is what aggregation actually sums. It is `NULL`
    when the catalogue could not convert the recorded quantity (an unknown
    household measure for that food), and the recipe's nutrients then come
    back `NOT_CALCULABLE` naming this ingredient — never silently zero.
    """

    __tablename__ = "nutrition_recipe_ingredients"

    id: Mapped[uuid.UUID] = uuid_pk()

    recipe_version_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("nutrition_recipe_versions.id"), nullable=False
    )
    sequence_number: Mapped[int] = mapped_column(Integer, nullable=False)

    food_catalogue_item_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    food_catalogue_version: Mapped[int] = mapped_column(BigInteger, nullable=False)
    food_snapshot: Mapped[dict] = mapped_column(JSONB, nullable=False)

    quantity: Mapped[float] = mapped_column(_QTY, nullable=False)
    quantity_unit_code: Mapped[str] = mapped_column(String(80), nullable=False)
    canonical_quantity_g: Mapped[float | None] = mapped_column(_QTY)

    preparation_note: Mapped[str | None] = mapped_column(String(500))
    is_optional: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    nutrient_contribution: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    allergens: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now(), onupdate=func.now())

    version: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)

    __mapper_args__ = {"version_id_col": version}

    __table_args__ = (
        CheckConstraint("quantity > 0", name="nutrition_recipe_ingredient_quantity_check"),
        CheckConstraint(
            "canonical_quantity_g IS NULL OR canonical_quantity_g > 0",
            name="nutrition_recipe_ingredient_canonical_check",
        ),
        CheckConstraint("sequence_number > 0", name="nutrition_recipe_ingredient_sequence_check"),
        UniqueConstraint("recipe_version_id", "sequence_number", name="ux_nutrition_recipe_ingredient_sequence"),
        # One line per food per version: two "200 g rice" lines is an edit
        # mistake, not a recipe, and would double-count silently.
        UniqueConstraint("recipe_version_id", "food_catalogue_item_id", name="ux_nutrition_recipe_ingredient_food"),
        Index("ix_nutrition_recipe_ingredients_version", "recipe_version_id", "sequence_number"),
    )


# --- 23.10 / 23.11 / 23.12 — plans -------------------------------------------


class NutritionPlan(Base):
    """The stable identity of a nutrition plan (spec 14, 23.10).

    Thin for the same reason `NutritionRecipeTemplate` is: a plan holds
    *which engagement it belongs to and what it is called*, and nothing a
    nutritionist could revise. Days, meals, items and targets all live on
    `NutritionPlanVersion`, which is what makes "the plan the patient was
    given is the plan we can still read back" true rather than aspirational.

    Engagement-scoped, not patient-scoped: a plan belongs to one care
    relationship, and `engagement_id` is what every authorization check in
    `application/access.py` keys off. A patient with two nutritionists has
    two engagements and therefore two independent plan histories, which is
    the intended reading of spec 6.4.

    `current_version_id`/`published_version_id` are bare UUIDs with no FK —
    the same unresolvable-cycle exception `NutritionRecipeTemplate` and
    `nutrition_goals.baseline_measurement_id` already take.
    """

    __tablename__ = "nutrition_plans"

    id: Mapped[uuid.UUID] = uuid_pk()

    plan_number: Mapped[str] = mapped_column(String(60), nullable=False, unique=True)

    engagement_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("nutrition_engagements.id"), nullable=False
    )

    title: Mapped[str] = mapped_column(String(300), nullable=False)
    summary: Mapped[str | None] = mapped_column(Text)
    plan_type: Mapped[str] = mapped_column(String(40), nullable=False)

    status: Mapped[str] = mapped_column(String(30), nullable=False, default="ACTIVE")

    current_version_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    published_version_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))

    created_by: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now(), onupdate=func.now())
    archived_at: Mapped[datetime.datetime | None] = mapped_column()

    version: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)

    __mapper_args__ = {"version_id_col": version}

    __table_args__ = (
        CheckConstraint(f"status IN ({_PLAN_STATUS_VALUES})", name="nutrition_plan_status_check"),
        CheckConstraint(f"plan_type IN ({_PLAN_TYPE_VALUES})", name="nutrition_plan_type_check"),
        Index("ix_nutrition_plans_engagement", "engagement_id", "status", text("created_at DESC")),
    )


class NutritionPlanVersion(Base):
    """One revision of a plan, and the unit that is actually published
    (spec 14, 16.1, 23.10).

    Mirrors `NutritionRecipeVersion` deliberately — a future reader who has
    understood one has understood both:

    - **`DRAFT` is the only mutable state.** Days, meals, items,
      alternatives and targets can only be added, changed or removed while
      the version is a draft. That is what makes `nutrient_summary` and
      `validation_status` on a `PUBLISHED` version trustworthy: they are not
      a cache that may be stale, they are the values computed from exactly
      the rows the version froze with.
    - **Publishing supersedes, it does not overwrite.** A patient already
      following version 1 keeps seeing version 1.
    - **`nutrient_summary` is a snapshot.** It sums the *stored*
      `nutrient_summary` of each referenced published recipe version rather
      than re-aggregating from ingredients — the recipe already froze its
      numbers, and re-deriving them would reintroduce exactly the
      catalogue-drift problem that snapshot exists to prevent.

    `validation_status` gates publication: `NOT_RUN` and `FAILED` both block
    it. This is the one place a plan differs meaningfully from a recipe — a
    recipe is a thing; a plan is an instruction given to a specific patient,
    so it must be checked against that patient before it can be given.

    `WITHDRAWN` is distinct from `SUPERSEDED` on purpose: superseded means
    "a newer version replaced this normally", withdrawn means "this was
    pulled back". A safety recall needs to be able to tell those apart.
    """

    __tablename__ = "nutrition_plan_versions"

    id: Mapped[uuid.UUID] = uuid_pk()

    plan_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("nutrition_plans.id"), nullable=False)
    version_number: Mapped[int] = mapped_column(Integer, nullable=False)

    status: Mapped[str] = mapped_column(String(30), nullable=False, default="DRAFT")

    duration_days: Mapped[int] = mapped_column(Integer, nullable=False, default=7)
    notes: Mapped[str | None] = mapped_column(Text)

    nutrient_summary: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    computation_snapshot: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    allergen_summary: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)

    validation_status: Mapped[str] = mapped_column(String(30), nullable=False, default="NOT_RUN")
    last_validation_run_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))

    submitted_at: Mapped[datetime.datetime | None] = mapped_column()
    submitted_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    reviewed_at: Mapped[datetime.datetime | None] = mapped_column()
    reviewed_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    review_reason_code: Mapped[str | None] = mapped_column(String(120))
    review_comments: Mapped[str | None] = mapped_column(Text)

    published_at: Mapped[datetime.datetime | None] = mapped_column()
    superseded_by_version_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    withdrawn_at: Mapped[datetime.datetime | None] = mapped_column()
    withdrawal_reason_code: Mapped[str | None] = mapped_column(String(120))

    created_by: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now(), onupdate=func.now())

    version: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)

    __mapper_args__ = {"version_id_col": version}

    __table_args__ = (
        CheckConstraint(f"status IN ({_PLAN_VERSION_STATUS_VALUES})", name="nutrition_plan_version_status_check"),
        CheckConstraint(
            f"validation_status IN ({_PLAN_VALIDATION_STATUS_VALUES})",
            name="nutrition_plan_version_validation_check",
        ),
        CheckConstraint("duration_days BETWEEN 1 AND 366", name="nutrition_plan_version_duration_check"),
        # A published version must carry both the numbers and the validation
        # verdict it was published on. Publishing with an empty summary would
        # hand every downstream consumer a plan whose nutrients read as "{}";
        # publishing on NOT_RUN/FAILED would defeat the gate entirely.
        CheckConstraint(
            "status <> 'PUBLISHED' OR ("
            "published_at IS NOT NULL AND nutrient_summary <> '{}'::jsonb "
            "AND validation_status IN ('PASSED','PASSED_WITH_WARNINGS'))",
            name="nutrition_plan_version_published_check",
        ),
        CheckConstraint(
            "status <> 'REJECTED' OR review_reason_code IS NOT NULL",
            name="nutrition_plan_version_rejection_check",
        ),
        CheckConstraint(
            "status <> 'WITHDRAWN' OR (withdrawn_at IS NOT NULL AND withdrawal_reason_code IS NOT NULL)",
            name="nutrition_plan_version_withdrawal_check",
        ),
        UniqueConstraint("plan_id", "version_number", name="ux_nutrition_plan_version_number"),
        # At most one open draft per plan. Without this, two parallel "start a
        # new draft" calls each produce one and the second publish silently
        # discards the first's work — the same race `ux_nutrition_recipe_open_draft`
        # closes for recipes.
        Index(
            "ux_nutrition_plan_open_draft",
            "plan_id",
            unique=True,
            postgresql_where=text("status IN ('DRAFT', 'PENDING_REVIEW')"),
        ),
        Index("ix_nutrition_plan_versions_plan", "plan_id", text("version_number DESC")),
    )


class NutritionPlanTarget(Base):
    """One nutrient target a plan version is built against (spec 23.11).

    `calculation_record_id` is a real FK to `nutrition_calculation_records`,
    not a copied number, and that is the whole point: it makes "this plan's
    protein target came from this formula, these inputs, and this
    professional's override" answerable months later. A `MANUAL` target has
    no calculation behind it and carries `NULL` there — enforced by the
    check constraint below, so the two source types cannot be confused.

    Targets are per *version*, not per plan: revising the targets is a
    revision of the plan, and a published version must keep the targets it
    was published against.
    """

    __tablename__ = "nutrition_plan_targets"

    id: Mapped[uuid.UUID] = uuid_pk()

    plan_version_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("nutrition_plan_versions.id"), nullable=False
    )

    target_code: Mapped[str] = mapped_column(String(80), nullable=False)
    source_type: Mapped[str] = mapped_column(String(30), nullable=False)

    calculation_record_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("nutrition_calculation_records.id")
    )

    minimum_value: Mapped[float | None] = mapped_column(_QTY)
    preferred_value: Mapped[float | None] = mapped_column(_QTY)
    maximum_value: Mapped[float | None] = mapped_column(_QTY)
    unit_code: Mapped[str] = mapped_column(String(40), nullable=False)

    created_by: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now(), onupdate=func.now())

    __table_args__ = (
        CheckConstraint(f"source_type IN ({_PLAN_TARGET_SOURCE_VALUES})", name="nutrition_plan_target_source_check"),
        CheckConstraint(
            "(source_type = 'CALCULATION' AND calculation_record_id IS NOT NULL) "
            "OR (source_type = 'MANUAL' AND calculation_record_id IS NULL)",
            name="nutrition_plan_target_provenance_check",
        ),
        # A target that constrains nothing is a data-entry mistake, not a
        # target — it would silently pass every validation check.
        CheckConstraint(
            "num_nonnulls(minimum_value, preferred_value, maximum_value) >= 1",
            name="nutrition_plan_target_value_present_check",
        ),
        CheckConstraint(
            "minimum_value IS NULL OR maximum_value IS NULL OR minimum_value <= maximum_value",
            name="nutrition_plan_target_range_check",
        ),
        UniqueConstraint("plan_version_id", "target_code", name="ux_nutrition_plan_target_code"),
    )


class NutritionPlanDay(Base):
    """One day of a plan version (spec 14, 23.10).

    `day_number` is an offset within the plan (1..`duration_days`), not a
    calendar date: a plan is a repeatable pattern, and the date it maps onto
    is decided at *assignment* time (Iteration 5). Storing a date here would
    make a plan un-reassignable, which is the opposite of what a plan is for.
    """

    __tablename__ = "nutrition_plan_days"

    id: Mapped[uuid.UUID] = uuid_pk()

    plan_version_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("nutrition_plan_versions.id"), nullable=False
    )

    day_number: Mapped[int] = mapped_column(Integer, nullable=False)
    label: Mapped[str | None] = mapped_column(String(200))
    notes: Mapped[str | None] = mapped_column(Text)

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now(), onupdate=func.now())

    __table_args__ = (
        CheckConstraint("day_number > 0", name="nutrition_plan_day_number_check"),
        UniqueConstraint("plan_version_id", "day_number", name="ux_nutrition_plan_day_number"),
        Index("ix_nutrition_plan_days_version", "plan_version_id", "day_number"),
    )


class NutritionPlanMeal(Base):
    """One meal within a plan day (spec 14, 23.10).

    `scheduled_time` is a wall-clock time-of-day, deliberately not a
    timestamp: "breakfast at 07:00" is an instruction about the patient's
    day, not an instant, and attaching a timezone to it would be a false
    precision that breaks the moment the patient travels.
    """

    __tablename__ = "nutrition_plan_meals"

    id: Mapped[uuid.UUID] = uuid_pk()

    plan_day_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("nutrition_plan_days.id"), nullable=False
    )

    meal_code: Mapped[str] = mapped_column(String(40), nullable=False)
    sequence_number: Mapped[int] = mapped_column(Integer, nullable=False)
    scheduled_time: Mapped[datetime.time | None] = mapped_column(Time)
    notes: Mapped[str | None] = mapped_column(Text)

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now(), onupdate=func.now())

    __table_args__ = (
        CheckConstraint(f"meal_code IN ({_PLAN_MEAL_CODE_VALUES})", name="nutrition_plan_meal_code_check"),
        CheckConstraint("sequence_number > 0", name="nutrition_plan_meal_sequence_check"),
        UniqueConstraint("plan_day_id", "sequence_number", name="ux_nutrition_plan_meal_sequence"),
        Index("ix_nutrition_plan_meals_day", "plan_day_id", "sequence_number"),
    )


class NutritionPlanItem(Base):
    """One thing to eat within a meal (spec 14, 23.10).

    `recipe_version_id` points at a **published recipe version**, never at a
    `nutrition_recipe_templates` row. Pointing at the template would mean a
    later edit to the recipe silently restates a plan the patient is already
    following — the exact failure the recipe-versioning design exists to
    prevent. It is a bare UUID rather than an FK for the same
    module-internal-cycle reason as elsewhere in this file, and because the
    validation run re-checks that the version is still published anyway.

    `nutrient_contribution` is snapshotted at write time from the recipe
    version's own frozen `nutrient_summary` (scaled by `servings`) or from
    the Food Catalogue, and never re-read afterwards.

    The check constraint below enforces that each `item_type` carries
    exactly the reference it needs and none it doesn't — a `FREE_TEXT` item
    with a `recipe_version_id` is a contradiction, and one that would make
    the nutrient summary silently wrong.
    """

    __tablename__ = "nutrition_plan_items"

    id: Mapped[uuid.UUID] = uuid_pk()

    plan_meal_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("nutrition_plan_meals.id"), nullable=False
    )

    sequence_number: Mapped[int] = mapped_column(Integer, nullable=False)
    item_type: Mapped[str] = mapped_column(String(30), nullable=False)

    recipe_version_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    food_catalogue_item_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))

    description: Mapped[str | None] = mapped_column(Text)

    servings: Mapped[float | None] = mapped_column(_QTY)
    quantity: Mapped[float | None] = mapped_column(_QTY)
    quantity_unit_code: Mapped[str | None] = mapped_column(String(80))
    canonical_quantity_g: Mapped[float | None] = mapped_column(_QTY)

    source_snapshot: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    nutrient_contribution: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    allergens: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now(), onupdate=func.now())

    __table_args__ = (
        CheckConstraint(f"item_type IN ({_PLAN_ITEM_TYPE_VALUES})", name="nutrition_plan_item_type_check"),
        CheckConstraint("sequence_number > 0", name="nutrition_plan_item_sequence_check"),
        CheckConstraint(
            "(item_type = 'RECIPE' AND recipe_version_id IS NOT NULL AND food_catalogue_item_id IS NULL "
            "AND servings IS NOT NULL) "
            "OR (item_type = 'FOOD' AND food_catalogue_item_id IS NOT NULL AND recipe_version_id IS NULL "
            "AND quantity IS NOT NULL AND quantity_unit_code IS NOT NULL) "
            "OR (item_type = 'FREE_TEXT' AND recipe_version_id IS NULL AND food_catalogue_item_id IS NULL "
            "AND description IS NOT NULL)",
            name="nutrition_plan_item_reference_check",
        ),
        CheckConstraint("servings IS NULL OR servings > 0", name="nutrition_plan_item_servings_check"),
        CheckConstraint("quantity IS NULL OR quantity > 0", name="nutrition_plan_item_quantity_check"),
        UniqueConstraint("plan_meal_id", "sequence_number", name="ux_nutrition_plan_item_sequence"),
        Index("ix_nutrition_plan_items_meal", "plan_meal_id", "sequence_number"),
        # Answers "which plans reference this recipe version?" — the query a
        # recipe withdrawal or food recall has to run.
        Index(
            "ix_nutrition_plan_items_recipe_version",
            "recipe_version_id",
            postgresql_where=text("recipe_version_id IS NOT NULL"),
        ),
    )


class NutritionPlanItemAlternative(Base):
    """A swap a patient may make for a plan item (spec 14).

    Same shape and the same reference rules as `NutritionPlanItem`, and
    deliberately a separate table rather than a self-referencing
    `parent_item_id` on the item: an alternative is never itself
    substitutable, so allowing arbitrary nesting would model a state the
    domain does not have.

    Alternatives do **not** contribute to the version's `nutrient_summary` —
    that summary describes the plan as prescribed. Their nutrients are still
    snapshotted so that a patient who takes the swap can be shown what it
    costs them, and so validation can check an alternative does not
    reintroduce an allergen the primary item avoided.
    """

    __tablename__ = "nutrition_plan_item_alternatives"

    id: Mapped[uuid.UUID] = uuid_pk()

    plan_item_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("nutrition_plan_items.id"), nullable=False
    )

    sequence_number: Mapped[int] = mapped_column(Integer, nullable=False)
    item_type: Mapped[str] = mapped_column(String(30), nullable=False)

    recipe_version_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    food_catalogue_item_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))

    description: Mapped[str | None] = mapped_column(Text)

    servings: Mapped[float | None] = mapped_column(_QTY)
    quantity: Mapped[float | None] = mapped_column(_QTY)
    quantity_unit_code: Mapped[str | None] = mapped_column(String(80))
    canonical_quantity_g: Mapped[float | None] = mapped_column(_QTY)

    source_snapshot: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    nutrient_contribution: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    allergens: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now(), onupdate=func.now())

    __table_args__ = (
        CheckConstraint(f"item_type IN ({_PLAN_ITEM_TYPE_VALUES})", name="nutrition_plan_alternative_type_check"),
        CheckConstraint("sequence_number > 0", name="nutrition_plan_alternative_sequence_check"),
        CheckConstraint(
            "(item_type = 'RECIPE' AND recipe_version_id IS NOT NULL AND food_catalogue_item_id IS NULL "
            "AND servings IS NOT NULL) "
            "OR (item_type = 'FOOD' AND food_catalogue_item_id IS NOT NULL AND recipe_version_id IS NULL "
            "AND quantity IS NOT NULL AND quantity_unit_code IS NOT NULL) "
            "OR (item_type = 'FREE_TEXT' AND recipe_version_id IS NULL AND food_catalogue_item_id IS NULL "
            "AND description IS NOT NULL)",
            name="nutrition_plan_alternative_reference_check",
        ),
        CheckConstraint("servings IS NULL OR servings > 0", name="nutrition_plan_alternative_servings_check"),
        CheckConstraint("quantity IS NULL OR quantity > 0", name="nutrition_plan_alternative_quantity_check"),
        UniqueConstraint("plan_item_id", "sequence_number", name="ux_nutrition_plan_alternative_sequence"),
        Index("ix_nutrition_plan_alternatives_item", "plan_item_id", "sequence_number"),
    )


class NutritionPlanValidationRun(Base):
    """One execution of the plan validation checks (spec 14, 23.12).

    Runs are append-only history, not a mutable "current result": a
    nutritionist needs to be able to show *when* a plan was checked and what
    it said at the time, especially for a plan that later had to be
    withdrawn. `NutritionPlanVersion.last_validation_run_id` points at the
    most recent one, and `validation_status` mirrors its outcome so the
    publication gate is a single column read.

    `context_snapshot` records what the run was checked *against* — the
    patient allergen set, the targets, the recipe versions and their
    publication state at that moment. Without it, a finding is unfalsifiable
    a month later.
    """

    __tablename__ = "nutrition_plan_validation_runs"

    id: Mapped[uuid.UUID] = uuid_pk()

    plan_version_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("nutrition_plan_versions.id"), nullable=False
    )

    run_number: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(30), nullable=False)

    error_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    warning_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    context_snapshot: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)

    triggered_by: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())

    __table_args__ = (
        CheckConstraint(
            f"status IN ({_PLAN_VALIDATION_STATUS_VALUES}) AND status <> 'NOT_RUN'",
            name="nutrition_plan_validation_run_status_check",
        ),
        CheckConstraint("run_number > 0", name="nutrition_plan_validation_run_number_check"),
        CheckConstraint("error_count >= 0 AND warning_count >= 0", name="nutrition_plan_validation_counts_check"),
        # The status must agree with the counts it claims to summarise.
        CheckConstraint(
            "(status = 'FAILED' AND error_count > 0) "
            "OR (status = 'PASSED_WITH_WARNINGS' AND error_count = 0 AND warning_count > 0) "
            "OR (status = 'PASSED' AND error_count = 0 AND warning_count = 0)",
            name="nutrition_plan_validation_consistency_check",
        ),
        UniqueConstraint("plan_version_id", "run_number", name="ux_nutrition_plan_validation_run_number"),
        Index("ix_nutrition_plan_validation_runs_version", "plan_version_id", text("run_number DESC")),
    )


class NutritionPlanValidationFinding(Base):
    """One thing a validation run found (spec 14, 23.12).

    `subject_type`/`subject_id` locate the finding precisely (which item, in
    which meal, on which day) so the UI can point at it rather than making
    the nutritionist hunt. `subject_id` is a bare UUID with no FK because it
    references different tables depending on `subject_type` — the same
    polymorphic-reference exception `nutrition_status_history` already takes.
    """

    __tablename__ = "nutrition_plan_validation_findings"

    id: Mapped[uuid.UUID] = uuid_pk()

    validation_run_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("nutrition_plan_validation_runs.id"), nullable=False
    )

    severity: Mapped[str] = mapped_column(String(20), nullable=False)
    finding_code: Mapped[str] = mapped_column(String(120), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)

    subject_type: Mapped[str | None] = mapped_column(String(40))
    subject_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))

    details: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())

    __table_args__ = (
        CheckConstraint(f"severity IN ({_PLAN_FINDING_SEVERITY_VALUES})", name="nutrition_plan_finding_severity_check"),
        Index("ix_nutrition_plan_findings_run", "validation_run_id", "severity"),
    )
