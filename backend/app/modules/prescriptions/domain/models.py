"""SQLAlchemy ORM models for every table owned by the Prescriptions module
(spec section 15).

Transcribed as closely to the given DDL as the ORM allows, same approach
`app.modules.consultations.domain.models` documents taking for its own
spec. Two deviations from spec section 15, both consistent with existing
precedent elsewhere in this codebase:

- `prescription_idempotency_records` (spec 15.21) is not created — this
  platform already provides a shared idempotency capability
  (`app.core.idempotency` + `app.core.models.IdempotencyKey`), which spec
  15.21 itself says supersedes a module-local table ("If the platform does
  not provide a shared idempotency capability, the module must persist
  operation results").
- `event_outbox` (spec 15.22) is this module's own table
  (`prescription_event_outbox`), dispatched by the shared
  `app.core.outbox.OutboxDispatcher` — the same "module-owned outbox table,
  shared dispatcher mechanism" pattern every other module in this codebase
  uses (see `app.modules.consultations.domain.models.EventOutbox`'s own
  docstring for why a literally shared table was never adopted here).

Cross-module identifiers (`patient_id`, `prescriber_provider_id`,
`consultation_id`, `medication_catalogue_item_id`, `pharmacy_id`, ...) are
bare `UUID` columns with **no** foreign key, per spec section 3.3 and this
codebase's module-boundary rule.

No ORM `relationship()` graph — repositories query with explicit
`select().join(...)` where needed, same reasoning as every other module.
"""

from __future__ import annotations

import datetime
import uuid

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Computed,
    Date,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import INET, JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.core.model_helpers import uuid_pk


class Prescription(Base):
    """Spec section 15.2."""

    __tablename__ = "prescriptions"

    id: Mapped[uuid.UUID] = uuid_pk()

    prescription_number: Mapped[str | None] = mapped_column(String(80))

    root_prescription_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("prescriptions.id", deferrable=True, initially="DEFERRED"),
        nullable=False,
    )
    supersedes_prescription_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("prescriptions.id")
    )

    patient_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    dependant_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))

    prescriber_provider_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    prescriber_user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)

    consultation_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    encounter_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    appointment_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))

    issuing_institution_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    issuing_location_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))

    prescription_type: Mapped[str] = mapped_column(String(50), nullable=False, default="STANDARD")
    intent: Mapped[str] = mapped_column(String(50), nullable=False, default="ORIGINAL_ORDER")

    clinical_status: Mapped[str] = mapped_column(String(40), nullable=False, default="DRAFT")
    fulfilment_status: Mapped[str] = mapped_column(String(40), nullable=False, default="NOT_DISPENSED")

    jurisdiction_country_code: Mapped[str] = mapped_column(String(2), nullable=False)

    clinical_indication_code: Mapped[str | None] = mapped_column(String(120))
    clinical_indication_text: Mapped[str | None] = mapped_column(String(1000))

    notes_to_pharmacist: Mapped[str | None] = mapped_column(Text)
    internal_prescriber_notes: Mapped[str | None] = mapped_column(Text)

    valid_from: Mapped[datetime.datetime | None] = mapped_column()
    expires_at: Mapped[datetime.datetime | None] = mapped_column()

    issued_at: Mapped[datetime.datetime | None] = mapped_column()
    cancelled_at: Mapped[datetime.datetime | None] = mapped_column()
    expired_at: Mapped[datetime.datetime | None] = mapped_column()
    superseded_at: Mapped[datetime.datetime | None] = mapped_column()
    voided_at: Mapped[datetime.datetime | None] = mapped_column()

    cancellation_reason_code: Mapped[str | None] = mapped_column(String(120))
    cancellation_rationale: Mapped[str | None] = mapped_column(Text)

    patient_snapshot: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))
    prescriber_snapshot: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))
    issuing_organisation_snapshot: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))
    encounter_snapshot: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))

    canonical_payload_hash: Mapped[str | None] = mapped_column(String(255))
    verification_token_hash: Mapped[str | None] = mapped_column(String(255))
    verification_code_masked: Mapped[str | None] = mapped_column(String(30))

    last_validation_run_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("prescription_validation_runs.id", use_alter=True, name="fk_prescriptions_last_validation_run"),
    )

    signature_attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    signature_last_error_code: Mapped[str | None] = mapped_column(String(120))
    signature_last_error_at: Mapped[datetime.datetime | None] = mapped_column()

    created_by: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    updated_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now(), onupdate=func.now())
    deleted_at: Mapped[datetime.datetime | None] = mapped_column()

    version: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)

    __mapper_args__ = {"version_id_col": version}

    __table_args__ = (
        CheckConstraint(
            "prescription_type IN ('STANDARD','REPEAT','DISCHARGE','EMERGENCY','CONTROLLED','COMPOUNDED')",
            name="prescription_type_check",
        ),
        CheckConstraint(
            "intent IN ('ORIGINAL_ORDER','AMENDMENT','RENEWAL','REPLACEMENT')", name="prescription_intent_check"
        ),
        CheckConstraint(
            "clinical_status IN "
            "('DRAFT','PENDING_SIGNATURE','SIGNATURE_FAILED','DISCARDED','ISSUED','CANCELLED','EXPIRED',"
            "'SUPERSEDED','VOIDED')",
            name="prescription_clinical_status_check",
        ),
        CheckConstraint(
            "fulfilment_status IN ('NOT_DISPENSED','PARTIALLY_DISPENSED','FULLY_DISPENSED','DISPENSING_BLOCKED')",
            name="prescription_fulfilment_status_check",
        ),
        CheckConstraint(
            "expires_at IS NULL OR valid_from IS NULL OR expires_at > valid_from", name="prescription_validity_check"
        ),
        CheckConstraint(
            # DISCARDED (added by migration f4c9c4edb6b0) is a draft-only
            # terminal status — see that migration's docstring, and
            # `DraftService.discard_draft`, for why it needs the same
            # issue-fields exemption as DRAFT/PENDING_SIGNATURE/SIGNATURE_FAILED.
            "clinical_status IN ('DRAFT','PENDING_SIGNATURE','SIGNATURE_FAILED','DISCARDED') OR "
            "(prescription_number IS NOT NULL AND issued_at IS NOT NULL AND canonical_payload_hash IS NOT NULL)",
            name="prescription_issue_fields_check",
        ),
        CheckConstraint("signature_attempt_count >= 0", name="prescription_signature_attempt_check"),
        Index(
            "ux_prescriptions_number",
            "prescription_number",
            unique=True,
            postgresql_where=text("prescription_number IS NOT NULL"),
        ),
        Index(
            "ux_prescriptions_verification_token",
            "verification_token_hash",
            unique=True,
            postgresql_where=text("verification_token_hash IS NOT NULL"),
        ),
        Index(
            "ux_prescription_single_replacement",
            "supersedes_prescription_id",
            unique=True,
            postgresql_where=text("supersedes_prescription_id IS NOT NULL AND clinical_status NOT IN ('VOIDED')"),
        ),
        Index("ix_prescriptions_patient", "patient_id", "issued_at", postgresql_where=text("deleted_at IS NULL")),
        Index(
            "ix_prescriptions_prescriber",
            "prescriber_provider_id",
            "created_at",
            postgresql_where=text("deleted_at IS NULL"),
        ),
        Index("ix_prescriptions_consultation", "consultation_id", postgresql_where=text("consultation_id IS NOT NULL")),
        Index(
            "ix_prescriptions_status_expiry",
            "clinical_status",
            "expires_at",
            postgresql_where=text("clinical_status = 'ISSUED'"),
        ),
        Index("ix_prescriptions_root", "root_prescription_id", "created_at"),
    )


class PrescriptionItem(Base):
    """Spec section 15.3."""

    __tablename__ = "prescription_items"

    id: Mapped[uuid.UUID] = uuid_pk()

    prescription_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("prescriptions.id"), nullable=False
    )
    sequence_number: Mapped[int] = mapped_column(Integer, nullable=False)

    medication_catalogue_item_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    medication_catalogue_version: Mapped[int] = mapped_column(BigInteger, nullable=False)
    medication_concept_code: Mapped[str | None] = mapped_column(String(180))

    medication_snapshot: Mapped[dict] = mapped_column(JSONB, nullable=False)
    active_ingredients_snapshot: Mapped[list] = mapped_column(JSONB, nullable=False)

    route_code: Mapped[str] = mapped_column(String(80), nullable=False)

    dose_value: Mapped[float | None] = mapped_column(Numeric(18, 6))
    dose_unit_code: Mapped[str | None] = mapped_column(String(80))

    frequency_code: Mapped[str | None] = mapped_column(String(100))
    frequency_text: Mapped[str | None] = mapped_column(String(500))
    timing_instructions: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))

    duration_days: Mapped[int | None] = mapped_column(Integer)
    start_date: Mapped[datetime.date | None] = mapped_column(Date)
    end_date: Mapped[datetime.date | None] = mapped_column(Date)

    authorised_quantity: Mapped[float] = mapped_column(Numeric(18, 6), nullable=False)
    quantity_unit_code: Mapped[str] = mapped_column(String(80), nullable=False)

    authorised_fills: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    minimum_refill_interval_days: Mapped[int | None] = mapped_column(Integer)

    as_needed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    maximum_daily_dose: Mapped[float | None] = mapped_column(Numeric(18, 6))
    maximum_daily_dose_unit_code: Mapped[str | None] = mapped_column(String(80))

    substitution_allowed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    patient_directions: Mapped[str] = mapped_column(Text, nullable=False)
    pharmacist_instructions: Mapped[str | None] = mapped_column(Text)
    prescriber_item_notes: Mapped[str | None] = mapped_column(Text)

    item_status: Mapped[str] = mapped_column(String(30), nullable=False, default="ACTIVE")

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now(), onupdate=func.now())

    version: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)

    __mapper_args__ = {"version_id_col": version}

    __table_args__ = (
        CheckConstraint("sequence_number > 0", name="prescription_item_sequence_check"),
        CheckConstraint("dose_value IS NULL OR dose_value > 0", name="prescription_item_dose_check"),
        CheckConstraint(
            "frequency_code IS NOT NULL OR frequency_text IS NOT NULL", name="prescription_item_frequency_check"
        ),
        CheckConstraint("duration_days IS NULL OR duration_days > 0", name="prescription_item_duration_check"),
        CheckConstraint(
            "end_date IS NULL OR start_date IS NULL OR end_date >= start_date", name="prescription_item_date_check"
        ),
        CheckConstraint("authorised_quantity > 0", name="prescription_item_quantity_check"),
        CheckConstraint("authorised_fills > 0", name="prescription_item_fill_check"),
        CheckConstraint(
            "minimum_refill_interval_days IS NULL OR minimum_refill_interval_days >= 0",
            name="prescription_item_refill_interval_check",
        ),
        CheckConstraint(
            "maximum_daily_dose IS NULL OR maximum_daily_dose > 0", name="prescription_item_max_daily_dose_check"
        ),
        CheckConstraint("item_status IN ('ACTIVE','DISCONTINUED','SUPERSEDED')", name="prescription_item_status_check"),
        Index("ux_prescription_item_sequence", "prescription_id", "sequence_number", unique=True),
        Index("ix_prescription_items_prescription", "prescription_id", "sequence_number"),
        Index("ix_prescription_items_medication", "medication_catalogue_item_id"),
        Index(
            "ix_prescription_items_concept",
            "medication_concept_code",
            postgresql_where=text("medication_concept_code IS NOT NULL"),
        ),
    )


class PrescriptionItemBalance(Base):
    """Spec section 15.4. `available_quantity`/`available_fills` are
    database-generated (STORED) columns — the application never writes
    them directly, only the underlying authorised/claimed/dispensed
    counters (spec 5.3's server-authoritative note).
    """

    __tablename__ = "prescription_item_balances"

    prescription_item_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("prescription_items.id"), primary_key=True
    )

    authorised_quantity: Mapped[float] = mapped_column(Numeric(18, 6), nullable=False)
    active_claimed_quantity: Mapped[float] = mapped_column(Numeric(18, 6), nullable=False, default=0)
    net_dispensed_quantity: Mapped[float] = mapped_column(Numeric(18, 6), nullable=False, default=0)

    available_quantity: Mapped[float] = mapped_column(
        Numeric(18, 6),
        Computed("authorised_quantity - active_claimed_quantity - net_dispensed_quantity", persisted=True),
    )

    authorised_fills: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    active_claimed_fills: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    consumed_fills: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    available_fills: Mapped[int] = mapped_column(
        Integer, Computed("authorised_fills - active_claimed_fills - consumed_fills", persisted=True)
    )

    updated_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now(), onupdate=func.now())

    version: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)

    __mapper_args__ = {"version_id_col": version}

    __table_args__ = (
        CheckConstraint(
            "authorised_quantity > 0 AND active_claimed_quantity >= 0 AND net_dispensed_quantity >= 0 AND "
            "active_claimed_quantity + net_dispensed_quantity <= authorised_quantity",
            name="prescription_balance_quantity_check",
        ),
        CheckConstraint(
            "authorised_fills > 0 AND active_claimed_fills >= 0 AND consumed_fills >= 0 AND "
            "active_claimed_fills + consumed_fills <= authorised_fills",
            name="prescription_balance_fill_check",
        ),
    )


class PrescriptionValidationRun(Base):
    """Spec section 15.5."""

    __tablename__ = "prescription_validation_runs"

    id: Mapped[uuid.UUID] = uuid_pk()

    prescription_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("prescriptions.id"), nullable=False
    )
    prescription_version: Mapped[int] = mapped_column(BigInteger, nullable=False)

    validation_scope: Mapped[str] = mapped_column(String(40), nullable=False)
    result: Mapped[str] = mapped_column(String(50), nullable=False, default="PENDING")

    patient_context_hash: Mapped[str | None] = mapped_column(String(255))
    patient_context_as_of: Mapped[datetime.datetime | None] = mapped_column()

    medication_catalogue_version: Mapped[str | None] = mapped_column(String(120))
    safety_rule_set_version: Mapped[str | None] = mapped_column(String(120))

    initiated_by: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    initiated_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())
    completed_at: Mapped[datetime.datetime | None] = mapped_column()
    valid_until: Mapped[datetime.datetime | None] = mapped_column()

    error_code: Mapped[str | None] = mapped_column(String(120))
    error_message: Mapped[str | None] = mapped_column(String(500))

    correlation_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))

    __table_args__ = (
        CheckConstraint(
            "validation_scope IN ('STRUCTURAL','CLINICAL_SAFETY','REGULATORY','FULL','FINAL_ISSUE')",
            name="prescription_validation_scope_check",
        ),
        CheckConstraint(
            "result IN ('PENDING','PASSED','PASSED_WITH_ACKNOWLEDGEMENTS','FAILED','ERROR','STALE')",
            name="prescription_validation_result_check",
        ),
        Index("ix_validation_runs_prescription", "prescription_id", "initiated_at"),
        Index("ix_validation_runs_result", "result", "valid_until"),
    )


class PrescriptionValidationFinding(Base):
    """Spec section 15.6."""

    __tablename__ = "prescription_validation_findings"

    id: Mapped[uuid.UUID] = uuid_pk()

    validation_run_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("prescription_validation_runs.id"), nullable=False
    )
    prescription_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("prescriptions.id"), nullable=False
    )
    prescription_item_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("prescription_items.id")
    )

    category: Mapped[str] = mapped_column(String(80), nullable=False)
    finding_code: Mapped[str] = mapped_column(String(150), nullable=False)

    severity: Mapped[str] = mapped_column(String(40), nullable=False)
    status: Mapped[str] = mapped_column(String(40), nullable=False, default="OPEN")

    message: Mapped[str] = mapped_column(String(1000), nullable=False)
    clinical_detail: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))

    acknowledgement_allowed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    override_allowed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    source_system: Mapped[str | None] = mapped_column(String(100))
    source_rule_id: Mapped[str | None] = mapped_column(String(180))
    source_rule_version: Mapped[str | None] = mapped_column(String(100))

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())
    resolved_at: Mapped[datetime.datetime | None] = mapped_column()

    __table_args__ = (
        CheckConstraint(
            "severity IN ('INFO','WARNING','REQUIRES_ACKNOWLEDGEMENT','OVERRIDE_REQUIRED','HARD_STOP')",
            name="prescription_finding_severity_check",
        ),
        CheckConstraint(
            "status IN ('OPEN','ACKNOWLEDGED','OVERRIDDEN','RESOLVED','NOT_APPLICABLE')",
            name="prescription_finding_status_check",
        ),
        CheckConstraint(
            "severity <> 'HARD_STOP' OR override_allowed = FALSE", name="prescription_finding_override_check"
        ),
        Index("ix_validation_findings_run", "validation_run_id", "severity", "status"),
        Index("ix_validation_findings_prescription", "prescription_id", "created_at"),
    )


class PrescriptionSafetyAcknowledgement(Base):
    """Spec section 15.7."""

    __tablename__ = "prescription_safety_acknowledgements"

    id: Mapped[uuid.UUID] = uuid_pk()

    prescription_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("prescriptions.id"), nullable=False
    )
    validation_run_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("prescription_validation_runs.id"), nullable=False
    )
    finding_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("prescription_validation_findings.id"), nullable=False
    )

    action: Mapped[str] = mapped_column(String(40), nullable=False)
    reason_code: Mapped[str] = mapped_column(String(120), nullable=False)
    clinical_rationale: Mapped[str] = mapped_column(Text, nullable=False)

    acknowledged_by_user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    acknowledged_by_provider_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)

    session_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    authentication_assurance: Mapped[str | None] = mapped_column(String(60))
    ip_address: Mapped[str | None] = mapped_column(INET)
    user_agent: Mapped[str | None] = mapped_column(Text)

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())
    invalidated_at: Mapped[datetime.datetime | None] = mapped_column()
    invalidation_reason: Mapped[str | None] = mapped_column(String(255))

    __table_args__ = (
        CheckConstraint(
            "action IN ('ACKNOWLEDGED','OVERRIDDEN','RESOLVED_BY_EDIT','NOT_APPLICABLE')",
            name="prescription_safety_action_check",
        ),
        Index("ix_safety_acknowledgements_finding", "finding_id", "created_at"),
        Index("ix_safety_acknowledgements_prescription", "prescription_id", "created_at"),
    )


class PrescriptionSignature(Base):
    """Spec section 15.8. The raw private signing key never touches this
    table or the application database (spec 5.7, 21.6) — only the value
    produced by `app.shared.signing.port.SigningPort`.
    """

    __tablename__ = "prescription_signatures"

    id: Mapped[uuid.UUID] = uuid_pk()

    prescription_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("prescriptions.id"), nullable=False, unique=True
    )

    canonical_payload_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    signature_value: Mapped[str] = mapped_column(Text, nullable=False)
    signature_algorithm: Mapped[str] = mapped_column(String(80), nullable=False)

    signing_key_id: Mapped[str] = mapped_column(String(255), nullable=False)
    signing_key_version: Mapped[str | None] = mapped_column(String(100))
    certificate_reference: Mapped[str | None] = mapped_column(String(500))

    signer_user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    signer_provider_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)

    authentication_assurance: Mapped[str | None] = mapped_column(String(80))

    signed_at: Mapped[datetime.datetime] = mapped_column(nullable=False)

    verification_status: Mapped[str] = mapped_column(String(40), nullable=False, default="VALID")
    last_verified_at: Mapped[datetime.datetime | None] = mapped_column()
    verification_error_code: Mapped[str | None] = mapped_column(String(120))

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())

    __table_args__ = (
        CheckConstraint(
            "verification_status IN ('VALID','INVALID','KEY_REVOKED','VERIFICATION_ERROR')",
            name="prescription_signature_verification_check",
        ),
        Index("ix_prescription_signatures_key", "signing_key_id", "signing_key_version"),
    )


class PrescriptionDocument(Base):
    """Spec section 15.9."""

    __tablename__ = "prescription_documents"

    id: Mapped[uuid.UUID] = uuid_pk()

    prescription_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("prescriptions.id"), nullable=False
    )

    document_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    document_type: Mapped[str] = mapped_column(String(40), nullable=False, default="PRESCRIPTION_PDF")

    canonical_payload_hash: Mapped[str] = mapped_column(String(255), nullable=False)

    generation_status: Mapped[str] = mapped_column(String(40), nullable=False, default="PENDING")
    generation_attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    last_error_code: Mapped[str | None] = mapped_column(String(120))
    last_error_message: Mapped[str | None] = mapped_column(String(500))

    generated_at: Mapped[datetime.datetime | None] = mapped_column()
    invalidated_at: Mapped[datetime.datetime | None] = mapped_column()

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now(), onupdate=func.now())

    __table_args__ = (
        CheckConstraint(
            "document_type IN ('PRESCRIPTION_PDF','PATIENT_COPY','PHARMACY_COPY')",
            name="prescription_document_type_check",
        ),
        CheckConstraint(
            "generation_status IN ('PENDING','PROCESSING','AVAILABLE','FAILED','INVALIDATED')",
            name="prescription_document_status_check",
        ),
        CheckConstraint("generation_attempt_count >= 0", name="prescription_document_attempt_check"),
        Index(
            "ux_prescription_document_active_type",
            "prescription_id",
            "document_type",
            unique=True,
            postgresql_where=text("invalidated_at IS NULL"),
        ),
        Index("ix_prescription_documents_status", "generation_status", "updated_at"),
    )


class PrescriptionAccessGrant(Base):
    """Spec section 15.10. Raw access tokens are never persisted — only a
    hash, same convention as `ConsultationAccessGrant.token_jti_hash`.
    """

    __tablename__ = "prescription_access_grants"

    id: Mapped[uuid.UUID] = uuid_pk()

    prescription_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("prescriptions.id"), nullable=False
    )

    granted_by_user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    granted_for_patient_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)

    pharmacy_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    pharmacy_branch_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    pharmacist_user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))

    purpose: Mapped[str] = mapped_column(String(50), nullable=False)
    scope: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)

    access_token_hash: Mapped[str | None] = mapped_column(String(255))
    access_token_use_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    access_token_max_uses: Mapped[int | None] = mapped_column(Integer)

    status: Mapped[str] = mapped_column(String(30), nullable=False, default="ACTIVE")

    valid_from: Mapped[datetime.datetime] = mapped_column(server_default=func.now())
    expires_at: Mapped[datetime.datetime] = mapped_column(nullable=False)

    revoked_at: Mapped[datetime.datetime | None] = mapped_column()
    revoked_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    revocation_reason: Mapped[str | None] = mapped_column(String(255))

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())

    __table_args__ = (
        CheckConstraint(
            "purpose IN ('DISPENSING','PHARMACIST_REVIEW','PRICE_QUOTE')", name="prescription_access_purpose_check"
        ),
        CheckConstraint("status IN ('ACTIVE','REVOKED','EXPIRED','CONSUMED')", name="prescription_access_status_check"),
        CheckConstraint("expires_at > valid_from", name="prescription_access_time_check"),
        CheckConstraint(
            "access_token_use_count >= 0 AND (access_token_max_uses IS NULL OR access_token_max_uses > 0)",
            name="prescription_access_use_count_check",
        ),
        Index(
            "ux_prescription_access_token",
            "access_token_hash",
            unique=True,
            postgresql_where=text("access_token_hash IS NOT NULL"),
        ),
        Index(
            "ix_prescription_access_active",
            "prescription_id",
            "pharmacy_id",
            "pharmacy_branch_id",
            "expires_at",
            postgresql_where=text("status = 'ACTIVE'"),
        ),
    )


class PrescriptionPharmacyReview(Base):
    """Spec section 15.11."""

    __tablename__ = "prescription_pharmacy_reviews"

    id: Mapped[uuid.UUID] = uuid_pk()

    prescription_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("prescriptions.id"), nullable=False
    )
    access_grant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("prescription_access_grants.id"), nullable=False
    )

    pharmacy_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    pharmacy_branch_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    pharmacist_user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)

    status: Mapped[str] = mapped_column(String(40), nullable=False, default="PENDING")

    patient_identity_confirmed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    signature_confirmed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    decision_reason_code: Mapped[str | None] = mapped_column(String(120))
    comments: Mapped[str | None] = mapped_column(Text)

    started_at: Mapped[datetime.datetime | None] = mapped_column()
    decided_at: Mapped[datetime.datetime | None] = mapped_column()

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now(), onupdate=func.now())

    version: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)

    __mapper_args__ = {"version_id_col": version}

    __table_args__ = (
        CheckConstraint(
            "status IN ('PENDING','IN_REVIEW','APPROVED','REJECTED','CLARIFICATION_REQUIRED','EXPIRED','CANCELLED')",
            name="pharmacy_review_status_check",
        ),
        Index("ix_pharmacy_reviews_prescription", "prescription_id", "created_at"),
        Index("ix_pharmacy_reviews_branch", "pharmacy_branch_id", "status", "created_at"),
    )


class PrescriptionClarificationCase(Base):
    """Spec section 15.12."""

    __tablename__ = "prescription_clarification_cases"

    id: Mapped[uuid.UUID] = uuid_pk()

    prescription_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("prescriptions.id"), nullable=False
    )
    prescription_item_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("prescription_items.id")
    )
    pharmacy_review_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("prescription_pharmacy_reviews.id")
    )

    opened_by_user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    opened_by_actor_type: Mapped[str] = mapped_column(String(40), nullable=False)

    target_actor_type: Mapped[str] = mapped_column(String(40), nullable=False)

    reason_code: Mapped[str] = mapped_column(String(120), nullable=False)
    summary: Mapped[str] = mapped_column(String(1000), nullable=False)

    secure_message_thread_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))

    status: Mapped[str] = mapped_column(String(40), nullable=False, default="OPEN")

    resolved_by_user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    resolution_code: Mapped[str | None] = mapped_column(String(120))
    resolution_summary: Mapped[str | None] = mapped_column(String(1000))

    opened_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())
    resolved_at: Mapped[datetime.datetime | None] = mapped_column()
    closed_at: Mapped[datetime.datetime | None] = mapped_column()

    __table_args__ = (
        CheckConstraint(
            "opened_by_actor_type IN ('PHARMACIST','PRESCRIBER','PATIENT','BACK_OFFICE')",
            name="clarification_actor_type_check",
        ),
        CheckConstraint(
            "target_actor_type IN ('PHARMACIST','PRESCRIBER','PATIENT','BACK_OFFICE')",
            name="clarification_target_type_check",
        ),
        CheckConstraint(
            "status IN ('OPEN','AWAITING_PRESCRIBER','AWAITING_PATIENT','RESPONDED','RESOLVED','CLOSED','CANCELLED')",
            name="clarification_status_check",
        ),
        Index("ix_clarification_cases_prescription", "prescription_id", "status", "opened_at"),
    )


class PrescriptionSubstitutionRequest(Base):
    """Spec section 15.13."""

    __tablename__ = "prescription_substitution_requests"

    id: Mapped[uuid.UUID] = uuid_pk()

    prescription_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("prescriptions.id"), nullable=False
    )
    prescription_item_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("prescription_items.id"), nullable=False
    )
    pharmacy_review_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("prescription_pharmacy_reviews.id"), nullable=False
    )

    requested_by_pharmacist_user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    pharmacy_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    pharmacy_branch_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)

    proposed_medication_catalogue_item_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    proposed_medication_snapshot: Mapped[dict] = mapped_column(JSONB, nullable=False)

    reason_code: Mapped[str] = mapped_column(String(120), nullable=False)
    equivalence_basis: Mapped[str] = mapped_column(String(120), nullable=False)
    comments: Mapped[str | None] = mapped_column(Text)

    patient_approval_required: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    prescriber_approval_required: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    patient_decision: Mapped[str | None] = mapped_column(String(30))
    patient_decided_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    patient_decided_at: Mapped[datetime.datetime | None] = mapped_column()

    prescriber_decision: Mapped[str | None] = mapped_column(String(30))
    prescriber_decided_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    prescriber_decided_at: Mapped[datetime.datetime | None] = mapped_column()
    prescriber_clinical_rationale: Mapped[str | None] = mapped_column(Text)

    status: Mapped[str] = mapped_column(String(50), nullable=False, default="PROPOSED")
    expires_at: Mapped[datetime.datetime | None] = mapped_column()

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now(), onupdate=func.now())

    version: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)

    __mapper_args__ = {"version_id_col": version}

    __table_args__ = (
        CheckConstraint(
            "patient_decision IS NULL OR patient_decision IN ('APPROVED','REJECTED')",
            name="substitution_decision_check",
        ),
        CheckConstraint(
            "prescriber_decision IS NULL OR prescriber_decision IN ('APPROVED','REJECTED')",
            name="substitution_prescriber_decision_check",
        ),
        CheckConstraint(
            "status IN ('PROPOSED','PATIENT_APPROVAL_REQUIRED','PRESCRIBER_APPROVAL_REQUIRED','APPROVED','REJECTED',"
            "'WITHDRAWN','EXPIRED')",
            name="substitution_status_check",
        ),
        Index("ix_substitution_requests_prescription", "prescription_id", "status", "created_at"),
    )


class PrescriptionDispenseClaim(Base):
    """Spec section 15.14."""

    __tablename__ = "prescription_dispense_claims"

    id: Mapped[uuid.UUID] = uuid_pk()

    prescription_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("prescriptions.id"), nullable=False
    )
    pharmacy_review_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("prescription_pharmacy_reviews.id"), nullable=False
    )
    access_grant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("prescription_access_grants.id"), nullable=False
    )

    pharmacy_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    pharmacy_branch_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    pharmacist_user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    pharmacy_order_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))

    status: Mapped[str] = mapped_column(String(30), nullable=False, default="ACTIVE")

    expires_at: Mapped[datetime.datetime] = mapped_column(nullable=False)
    consumed_at: Mapped[datetime.datetime | None] = mapped_column()
    released_at: Mapped[datetime.datetime | None] = mapped_column()

    idempotency_key: Mapped[str | None] = mapped_column(String(255))
    request_hash: Mapped[str | None] = mapped_column(String(255))

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now(), onupdate=func.now())

    version: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)

    __mapper_args__ = {"version_id_col": version}

    __table_args__ = (
        CheckConstraint(
            "status IN ('ACTIVE','CONSUMED','RELEASED','EXPIRED','CANCELLED')", name="dispense_claim_status_check"
        ),
        Index(
            "ux_dispense_claim_idempotency",
            "pharmacist_user_id",
            "idempotency_key",
            unique=True,
            postgresql_where=text("idempotency_key IS NOT NULL"),
        ),
        Index("ix_dispense_claims_expiry", "status", "expires_at", postgresql_where=text("status = 'ACTIVE'")),
        Index("ix_dispense_claims_prescription", "prescription_id", "status", "created_at"),
    )


class PrescriptionDispenseClaimItem(Base):
    """Spec section 15.15."""

    __tablename__ = "prescription_dispense_claim_items"

    id: Mapped[uuid.UUID] = uuid_pk()

    dispense_claim_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("prescription_dispense_claims.id"), nullable=False
    )
    prescription_item_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("prescription_items.id"), nullable=False
    )

    claimed_quantity: Mapped[float] = mapped_column(Numeric(18, 6), nullable=False)
    quantity_unit_code: Mapped[str] = mapped_column(String(80), nullable=False)

    claimed_fills: Mapped[int] = mapped_column(Integer, nullable=False, default=1)

    substitution_request_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("prescription_substitution_requests.id")
    )

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())

    __table_args__ = (
        CheckConstraint("claimed_quantity > 0", name="dispense_claim_item_quantity_check"),
        CheckConstraint("claimed_fills >= 0", name="dispense_claim_item_fills_check"),
        Index("ux_dispense_claim_item", "dispense_claim_id", "prescription_item_id", unique=True),
        Index("ix_dispense_claim_items_prescription_item", "prescription_item_id"),
    )


class PrescriptionDispensation(Base):
    """Spec section 15.16."""

    __tablename__ = "prescription_dispensations"

    id: Mapped[uuid.UUID] = uuid_pk()

    dispensation_number: Mapped[str] = mapped_column(String(80), nullable=False, unique=True)

    prescription_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("prescriptions.id"), nullable=False
    )
    dispense_claim_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("prescription_dispense_claims.id"), nullable=False, unique=True
    )

    pharmacy_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    pharmacy_branch_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    pharmacist_user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    pharmacy_order_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))

    fulfilment_mode: Mapped[str] = mapped_column(String(30), nullable=False)

    pharmacist_attestation: Mapped[bool] = mapped_column(Boolean, nullable=False)

    dispensed_at: Mapped[datetime.datetime] = mapped_column(nullable=False)

    idempotency_key: Mapped[str | None] = mapped_column(String(255))
    request_hash: Mapped[str | None] = mapped_column(String(255))

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())

    __table_args__ = (
        CheckConstraint(
            "fulfilment_mode IN ('COLLECTION','DELIVERY','ADMINISTERED_ON_SITE')",
            name="dispensation_fulfilment_mode_check",
        ),
        CheckConstraint("pharmacist_attestation = TRUE", name="dispensation_attestation_check"),
        Index(
            "ux_dispensation_idempotency",
            "pharmacist_user_id",
            "idempotency_key",
            unique=True,
            postgresql_where=text("idempotency_key IS NOT NULL"),
        ),
        Index("ix_dispensations_prescription", "prescription_id", "dispensed_at"),
        Index("ix_dispensations_branch", "pharmacy_branch_id", "dispensed_at"),
    )


class PrescriptionDispensationItem(Base):
    """Spec section 15.17."""

    __tablename__ = "prescription_dispensation_items"

    id: Mapped[uuid.UUID] = uuid_pk()

    dispensation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("prescription_dispensations.id"), nullable=False
    )
    prescription_item_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("prescription_items.id"), nullable=False
    )

    dispensed_medication_catalogue_item_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    dispensed_medication_snapshot: Mapped[dict] = mapped_column(JSONB, nullable=False)

    dispensed_quantity: Mapped[float] = mapped_column(Numeric(18, 6), nullable=False)
    quantity_unit_code: Mapped[str] = mapped_column(String(80), nullable=False)

    consumed_fills: Mapped[int] = mapped_column(Integer, nullable=False, default=1)

    batch_number: Mapped[str | None] = mapped_column(String(180))
    product_expiry_date: Mapped[datetime.date | None] = mapped_column(Date)

    substitution_request_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("prescription_substitution_requests.id")
    )

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())

    __table_args__ = (
        CheckConstraint("dispensed_quantity > 0", name="dispensation_item_quantity_check"),
        CheckConstraint("consumed_fills >= 0", name="dispensation_item_fills_check"),
        Index("ux_dispensation_item", "dispensation_id", "prescription_item_id", unique=True),
        Index("ix_dispensation_items_prescription_item", "prescription_item_id"),
    )


class PrescriptionDispensationReversal(Base):
    """Spec section 15.18."""

    __tablename__ = "prescription_dispensation_reversals"

    id: Mapped[uuid.UUID] = uuid_pk()

    dispensation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("prescription_dispensations.id"), nullable=False
    )
    dispensation_item_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("prescription_dispensation_items.id"), nullable=False
    )

    reversal_quantity: Mapped[float] = mapped_column(Numeric(18, 6), nullable=False)
    reversed_fills: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    reason_code: Mapped[str] = mapped_column(String(120), nullable=False)
    comments: Mapped[str] = mapped_column(Text, nullable=False)

    reversed_by_user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    approved_by_user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))

    idempotency_key: Mapped[str | None] = mapped_column(String(255))
    request_hash: Mapped[str | None] = mapped_column(String(255))

    reversed_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())

    __table_args__ = (
        CheckConstraint("reversal_quantity > 0", name="dispensation_reversal_quantity_check"),
        CheckConstraint("reversed_fills >= 0", name="dispensation_reversal_fills_check"),
        Index(
            "ux_dispensation_reversal_idempotency",
            "reversed_by_user_id",
            "idempotency_key",
            unique=True,
            postgresql_where=text("idempotency_key IS NOT NULL"),
        ),
        Index("ix_dispensation_reversals_item", "dispensation_item_id", "reversed_at"),
    )


class PrescriptionStatusHistory(Base):
    """Spec section 15.19."""

    __tablename__ = "prescription_status_history"

    id: Mapped[uuid.UUID] = uuid_pk()

    prescription_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("prescriptions.id"), nullable=False
    )

    status_dimension: Mapped[str] = mapped_column(String(40), nullable=False)

    previous_status: Mapped[str | None] = mapped_column(String(50))
    new_status: Mapped[str] = mapped_column(String(50), nullable=False)

    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    actor_type: Mapped[str] = mapped_column(String(40), nullable=False)

    reason_code: Mapped[str | None] = mapped_column(String(120))
    comments: Mapped[str | None] = mapped_column(Text)

    source_type: Mapped[str | None] = mapped_column(String(80))
    source_reference: Mapped[str | None] = mapped_column(String(255))

    request_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    correlation_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())

    __table_args__ = (
        CheckConstraint(
            "status_dimension IN ('CLINICAL_STATUS','FULFILMENT_STATUS')", name="prescription_status_dimension_check"
        ),
        CheckConstraint(
            "actor_type IN ('PRESCRIBER','PATIENT','PHARMACIST','BACK_OFFICE','SYSTEM')",
            name="prescription_status_actor_check",
        ),
        Index("ix_prescription_status_history", "prescription_id", "created_at"),
    )


class PrescriptionProcessedEvent(Base):
    """Spec section 15.20 — idempotent consumption of consultation,
    provider, medication-catalogue, and pharmacy events.
    """

    __tablename__ = "prescription_processed_events"

    event_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)

    event_type: Mapped[str] = mapped_column(String(150), nullable=False)
    aggregate_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))

    payload_hash: Mapped[str | None] = mapped_column(String(255))

    processed_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())


class EventOutbox(Base):
    """Prescriptions module's own transactional outbox (spec 15.22),
    dispatched by the shared `app.core.outbox.OutboxDispatcher` — see this
    module's docstring above and
    `app.modules.consultations.domain.models.EventOutbox` for the identical
    precedent (including the `attempt_count` -> `attempts` column rename
    the shared dispatcher requires).
    """

    __tablename__ = "prescription_event_outbox"

    id: Mapped[uuid.UUID] = uuid_pk()

    aggregate_type: Mapped[str] = mapped_column(String(100), nullable=False, default="Prescription")
    aggregate_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    aggregate_version: Mapped[int | None] = mapped_column(BigInteger)

    event_type: Mapped[str] = mapped_column(String(150), nullable=False)
    event_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    payload: Mapped[dict] = mapped_column(JSONB, nullable=False)

    correlation_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    causation_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))

    status: Mapped[str] = mapped_column(String(30), nullable=False, default="PENDING")
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    available_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())
    locked_at: Mapped[datetime.datetime | None] = mapped_column()
    locked_by: Mapped[str | None] = mapped_column(String(255))
    processed_at: Mapped[datetime.datetime | None] = mapped_column()
    last_error: Mapped[str | None] = mapped_column(String(500))

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())

    __table_args__ = (
        CheckConstraint(
            "status IN ('PENDING','PROCESSING','PROCESSED','FAILED')", name="prescription_outbox_status_check"
        ),
        Index(
            "ix_prescription_outbox_pending",
            "status",
            "available_at",
            postgresql_where=text("status IN ('PENDING', 'FAILED')"),
        ),
    )
