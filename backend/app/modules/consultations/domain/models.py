"""SQLAlchemy ORM models for every table owned by the Consultation module
(spec section 26).

Transcribed as closely to the given DDL as the ORM allows, same approach
`app.modules.appointments.domain.models` documents taking for its own spec.
Two circular-reference columns are declared with `use_alter=True` so
SQLAlchemy emits their FK via a post-creation `ALTER TABLE`, matching the
spec's own explicit instruction that they "receive their foreign key after"
a table defined later in the same document:
`consultations.current_communication_session_id` (26.2, resolved after
26.5) and `consultation_notes.{current_version_id,latest_signed_version_id}`
(26.10, resolved after 26.11).

Cross-module identifiers (`appointment_id`, `provider_id`, `patient_id`,
`document_id`, `prescription_id`, ...) are bare `UUID` columns with **no**
foreign key, per spec section 2.3 and this codebase's module-boundary rule.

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
    Date,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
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

_DELIVERY_MODE_VALUES = "'VIDEO','AUDIO','SECURE_CHAT','IN_PERSON','HOME_VISIT'"


class Consultation(Base):
    """Spec section 26.2."""

    __tablename__ = "consultations"

    id: Mapped[uuid.UUID] = uuid_pk()

    consultation_number: Mapped[str] = mapped_column(String(60), nullable=False, unique=True)

    appointment_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    provider_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    patient_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    dependant_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    service_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    location_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    institution_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))

    delivery_mode: Mapped[str] = mapped_column(String(30), nullable=False)

    status: Mapped[str] = mapped_column(String(40), nullable=False, default="SCHEDULED")
    provisioning_status: Mapped[str] = mapped_column(String(40), nullable=False, default="NOT_REQUESTED")
    documentation_status: Mapped[str] = mapped_column(String(40), nullable=False, default="NOT_STARTED")
    consent_state: Mapped[str] = mapped_column(String(30), nullable=False, default="PENDING")

    scheduled_start_at: Mapped[datetime.datetime] = mapped_column(nullable=False)
    scheduled_end_at: Mapped[datetime.datetime] = mapped_column(nullable=False)
    join_window_opens_at: Mapped[datetime.datetime] = mapped_column(nullable=False)
    join_window_closes_at: Mapped[datetime.datetime] = mapped_column(nullable=False)
    documentation_due_at: Mapped[datetime.datetime | None] = mapped_column()

    actual_start_at: Mapped[datetime.datetime | None] = mapped_column()
    actual_end_at: Mapped[datetime.datetime | None] = mapped_column()
    completed_at: Mapped[datetime.datetime | None] = mapped_column()
    cancelled_at: Mapped[datetime.datetime | None] = mapped_column()
    failed_at: Mapped[datetime.datetime | None] = mapped_column()

    appointment_snapshot: Mapped[dict] = mapped_column(JSONB, nullable=False)
    provider_snapshot: Mapped[dict] = mapped_column(JSONB, nullable=False)
    patient_snapshot: Mapped[dict] = mapped_column(JSONB, nullable=False)
    service_snapshot: Mapped[dict] = mapped_column(JSONB, nullable=False)

    screening_response_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    screening_evaluation_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    screening_snapshot_hash: Mapped[str | None] = mapped_column(String(128))

    current_communication_session_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(
            "consultation_communication_sessions.id",
            use_alter=True,
            name="fk_consultation_current_communication_session",
        ),
    )

    emergency_escalation: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    recording_permitted: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    cancellation_reason_code: Mapped[str | None] = mapped_column(String(100))
    failure_code: Mapped[str | None] = mapped_column(String(100))
    failure_summary: Mapped[str | None] = mapped_column(String(500))

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now(), onupdate=func.now())
    deleted_at: Mapped[datetime.datetime | None] = mapped_column()

    version: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)

    __mapper_args__ = {"version_id_col": version}

    __table_args__ = (
        CheckConstraint(f"delivery_mode IN ({_DELIVERY_MODE_VALUES})", name="consultation_delivery_mode_check"),
        CheckConstraint(
            "status IN ('SCHEDULED','PROVISIONING','READY','WAITING_ROOM','IN_PROGRESS','PAUSED',"
            "'COMPLETED','CANCELLED','FAILED','PATIENT_NO_SHOW','PROVIDER_NO_SHOW')",
            name="consultation_status_check",
        ),
        CheckConstraint(
            "provisioning_status IN ('NOT_REQUIRED','NOT_REQUESTED','PENDING','READY','RETRY_SCHEDULED',"
            "'FAILED','CANCELLED','EXPIRED')",
            name="consultation_provisioning_status_check",
        ),
        CheckConstraint(
            "documentation_status IN ('NOT_STARTED','DRAFT','SIGNATURE_REQUIRED','SIGNED','AMENDED',"
            "'OVERDUE','VOIDED')",
            name="consultation_documentation_status_check",
        ),
        CheckConstraint(
            "consent_state IN ('NOT_REQUIRED','PENDING','SATISFIED','DECLINED','WITHDRAWN','EXPIRED')",
            name="consultation_consent_state_check",
        ),
        CheckConstraint("scheduled_end_at > scheduled_start_at", name="consultation_scheduled_time_check"),
        CheckConstraint("join_window_closes_at > join_window_opens_at", name="consultation_join_window_check"),
        CheckConstraint(
            "actual_end_at IS NULL OR actual_start_at IS NULL OR actual_end_at >= actual_start_at",
            name="consultation_actual_time_check",
        ),
        Index(
            "ux_consultations_appointment", "appointment_id", unique=True, postgresql_where=text("deleted_at IS NULL")
        ),
        Index("ix_consultations_provider_time", "provider_id", "scheduled_start_at", "status"),
        Index("ix_consultations_patient_time", "patient_id", "scheduled_start_at"),
        Index("ix_consultations_status_time", "status", "scheduled_start_at"),
        Index(
            "ix_consultations_provisioning",
            "provisioning_status",
            "scheduled_start_at",
            postgresql_where=text("provisioning_status IN ('NOT_REQUESTED', 'PENDING', 'RETRY_SCHEDULED')"),
        ),
        Index(
            "ix_consultations_documentation_due",
            "documentation_status",
            "documentation_due_at",
            postgresql_where=text("documentation_status IN ('DRAFT', 'SIGNATURE_REQUIRED', 'OVERDUE')"),
        ),
    )


class ConsultationParticipant(Base):
    """Spec section 26.3."""

    __tablename__ = "consultation_participants"

    id: Mapped[uuid.UUID] = uuid_pk()

    consultation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("consultations.id"), nullable=False
    )

    participant_type: Mapped[str] = mapped_column(String(40), nullable=False)
    subject_reference_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    identity_user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    patient_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    provider_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))

    display_name_snapshot: Mapped[str] = mapped_column(String(255), nullable=False)

    invitation_status: Mapped[str] = mapped_column(String(30), nullable=False, default="NOT_REQUIRED")
    attendance_status: Mapped[str] = mapped_column(String(30), nullable=False, default="EXPECTED")

    allowed_capabilities: Mapped[list] = mapped_column(JSONB, nullable=False)

    join_eligible_from: Mapped[datetime.datetime | None] = mapped_column()
    join_eligible_until: Mapped[datetime.datetime | None] = mapped_column()

    invited_at: Mapped[datetime.datetime | None] = mapped_column()
    accepted_at: Mapped[datetime.datetime | None] = mapped_column()
    revoked_at: Mapped[datetime.datetime | None] = mapped_column()
    revocation_reason: Mapped[str | None] = mapped_column(String(500))

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now(), onupdate=func.now())

    version: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)

    __mapper_args__ = {"version_id_col": version}

    __table_args__ = (
        CheckConstraint(
            "participant_type IN ('PATIENT','DEPENDANT','GUARDIAN','PRIMARY_PROVIDER',"
            "'ADDITIONAL_PROVIDER','INTERPRETER','OBSERVER')",
            name="consultation_participant_type_check",
        ),
        CheckConstraint(
            "invitation_status IN ('NOT_REQUIRED','INVITED','ACCEPTED','DECLINED','REVOKED')",
            name="consultation_participant_invitation_check",
        ),
        CheckConstraint(
            "attendance_status IN ('EXPECTED','IN_WAITING_ROOM','PRESENT','LEFT','REMOVED','NO_SHOW')",
            name="consultation_participant_attendance_check",
        ),
        CheckConstraint(
            "join_eligible_until IS NULL OR join_eligible_from IS NULL OR join_eligible_until > join_eligible_from",
            name="consultation_participant_join_window_check",
        ),
        Index(
            "ux_consultation_participant_subject",
            "consultation_id",
            "participant_type",
            "subject_reference_id",
            unique=True,
        ),
        Index(
            "ux_consultation_primary_provider",
            "consultation_id",
            unique=True,
            postgresql_where=text("participant_type = 'PRIMARY_PROVIDER'"),
        ),
        Index(
            "ux_consultation_care_subject",
            "consultation_id",
            unique=True,
            postgresql_where=text("participant_type IN ('PATIENT', 'DEPENDANT')"),
        ),
        Index("ix_consultation_participants_user", "identity_user_id", "consultation_id"),
        Index("ix_consultation_participants_consultation", "consultation_id", "attendance_status"),
    )


class ConsultationConsent(Base):
    """Spec section 26.4. Append-only — current state is derived from the
    latest applicable record plus withdrawal info, never updated in place.
    """

    __tablename__ = "consultation_consents"

    id: Mapped[uuid.UUID] = uuid_pk()

    consultation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("consultations.id"), nullable=False
    )
    participant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("consultation_participants.id"), nullable=False
    )

    consent_type: Mapped[str] = mapped_column(String(50), nullable=False)
    policy_code: Mapped[str] = mapped_column(String(120), nullable=False)
    policy_version: Mapped[str] = mapped_column(String(50), nullable=False)

    decision: Mapped[str] = mapped_column(String(20), nullable=False)
    capture_method: Mapped[str] = mapped_column(String(40), nullable=False)

    subject_patient_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    granted_by_user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))

    evidence_reference: Mapped[str | None] = mapped_column(String(255))
    ip_address: Mapped[str | None] = mapped_column(INET)
    user_agent: Mapped[str | None] = mapped_column(Text)

    decided_at: Mapped[datetime.datetime] = mapped_column(nullable=False)
    withdrawn_at: Mapped[datetime.datetime | None] = mapped_column()
    withdrawal_reason: Mapped[str | None] = mapped_column(String(500))

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())

    __table_args__ = (
        CheckConstraint(
            "consent_type IN ('TELECONSULTATION','CLINICAL_DATA_PROCESSING','PARTICIPANT_DATA_SHARING',"
            "'GUARDIAN_AUTHORITY','INTERPRETER_PARTICIPATION','CONSULTATION_RECORDING')",
            name="consultation_consent_type_check",
        ),
        CheckConstraint("decision IN ('GRANTED','DECLINED')", name="consultation_consent_decision_check"),
        CheckConstraint(
            "capture_method IN ('WEB_CHECKBOX','MOBILE_CONFIRMATION','VERBAL_RECORDED',"
            "'ASSISTED_BACK_OFFICE','EXTERNAL_SIGNED_FORM')",
            name="consultation_consent_capture_check",
        ),
        Index("ix_consultation_consents_lookup", "consultation_id", "participant_id", "consent_type", "decided_at"),
        Index(
            "ux_consultation_active_consent_evidence",
            "consultation_id",
            "participant_id",
            "consent_type",
            "policy_code",
            "policy_version",
            "decided_at",
            unique=True,
        ),
    )


class ConsultationCommunicationSession(Base):
    """Spec section 26.5."""

    __tablename__ = "consultation_communication_sessions"

    id: Mapped[uuid.UUID] = uuid_pk()

    consultation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("consultations.id"), nullable=False
    )

    provider_code: Mapped[str] = mapped_column(String(80), nullable=False)
    external_session_id: Mapped[str] = mapped_column(String(255), nullable=False)
    external_correlation_id: Mapped[str | None] = mapped_column(String(255))
    region_code: Mapped[str | None] = mapped_column(String(80))

    status: Mapped[str] = mapped_column(String(30), nullable=False, default="PENDING")

    room_opens_at: Mapped[datetime.datetime | None] = mapped_column()
    room_expires_at: Mapped[datetime.datetime | None] = mapped_column()
    activated_at: Mapped[datetime.datetime | None] = mapped_column()
    ended_at: Mapped[datetime.datetime | None] = mapped_column()

    recording_capable: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    provisioning_attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    next_retry_at: Mapped[datetime.datetime | None] = mapped_column()
    last_error_code: Mapped[str | None] = mapped_column(String(100))
    last_error_summary: Mapped[str | None] = mapped_column(String(500))

    supersedes_session_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("consultation_communication_sessions.id")
    )

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now(), onupdate=func.now())

    version: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)

    __mapper_args__ = {"version_id_col": version}

    __table_args__ = (
        CheckConstraint(
            "status IN ('PENDING','READY','ACTIVE','ENDED','FAILED','CANCELLED','EXPIRED')",
            name="communication_session_status_check",
        ),
        CheckConstraint(
            "room_expires_at IS NULL OR room_opens_at IS NULL OR room_expires_at > room_opens_at",
            name="communication_session_expiry_check",
        ),
        Index("ux_communication_provider_session", "provider_code", "external_session_id", unique=True),
        Index(
            "ux_consultation_active_communication_session",
            "consultation_id",
            unique=True,
            postgresql_where=text("status IN ('PENDING', 'READY', 'ACTIVE')"),
        ),
        Index(
            "ix_communication_session_retry",
            "status",
            "next_retry_at",
            postgresql_where=text("status IN ('PENDING', 'FAILED')"),
        ),
    )


class ConsultationAccessGrant(Base):
    """Spec section 26.6. Raw join tokens are never persisted — only a
    salted hash of the token identifier.
    """

    __tablename__ = "consultation_access_grants"

    id: Mapped[uuid.UUID] = uuid_pk()

    consultation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("consultations.id"), nullable=False
    )
    participant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("consultation_participants.id"), nullable=False
    )
    communication_session_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("consultation_communication_sessions.id"), nullable=False
    )

    token_jti_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    capabilities: Mapped[list] = mapped_column(JSONB, nullable=False)

    device_id_hash: Mapped[str | None] = mapped_column(String(255))
    identity_session_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))

    issued_at: Mapped[datetime.datetime] = mapped_column(nullable=False)
    expires_at: Mapped[datetime.datetime] = mapped_column(nullable=False)
    first_used_at: Mapped[datetime.datetime | None] = mapped_column()
    revoked_at: Mapped[datetime.datetime | None] = mapped_column()
    revoke_reason: Mapped[str | None] = mapped_column(String(100))

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())

    __table_args__ = (
        CheckConstraint("expires_at > issued_at", name="consultation_access_grant_time_check"),
        Index("ux_consultation_access_jti_hash", "token_jti_hash", unique=True),
        Index(
            "ix_consultation_access_active",
            "consultation_id",
            "participant_id",
            "expires_at",
            postgresql_where=text("revoked_at IS NULL"),
        ),
    )


class ConsultationPresenceSession(Base):
    """Spec section 26.7."""

    __tablename__ = "consultation_presence_sessions"

    id: Mapped[uuid.UUID] = uuid_pk()

    consultation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("consultations.id"), nullable=False
    )
    participant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("consultation_participants.id"), nullable=False
    )
    communication_session_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("consultation_communication_sessions.id"), nullable=False
    )

    provider_participant_reference: Mapped[str | None] = mapped_column(String(255))
    provider_join_event_id: Mapped[str | None] = mapped_column(String(255))
    provider_leave_event_id: Mapped[str | None] = mapped_column(String(255))

    device_class: Mapped[str | None] = mapped_column(String(30))
    connection_quality: Mapped[str] = mapped_column(String(20), nullable=False, default="UNKNOWN")

    joined_at: Mapped[datetime.datetime] = mapped_column(nullable=False)
    left_at: Mapped[datetime.datetime | None] = mapped_column()
    termination_reason: Mapped[str | None] = mapped_column(String(100))

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now(), onupdate=func.now())

    __table_args__ = (
        CheckConstraint(
            "device_class IS NULL OR device_class IN ('WEB','MOBILE','TABLET','ROOM_SYSTEM','OTHER')",
            name="consultation_presence_device_check",
        ),
        CheckConstraint(
            "connection_quality IN ('GOOD','FAIR','POOR','UNKNOWN')", name="consultation_presence_quality_check"
        ),
        CheckConstraint("left_at IS NULL OR left_at >= joined_at", name="consultation_presence_time_check"),
        Index(
            "ux_presence_provider_join_event",
            "communication_session_id",
            "provider_join_event_id",
            unique=True,
            postgresql_where=text("provider_join_event_id IS NOT NULL"),
        ),
        Index(
            "ux_presence_active_participant",
            "communication_session_id",
            "participant_id",
            unique=True,
            postgresql_where=text("left_at IS NULL"),
        ),
        Index("ix_presence_consultation_time", "consultation_id", "joined_at"),
    )


class ConsultationMessage(Base):
    """Spec section 26.8. `content_ciphertext` holds Fernet-encrypted
    canonical content (`app.modules.consultations.infrastructure.crypto`) —
    see spec 15.4/29.6 for why plaintext is never persisted.
    """

    __tablename__ = "consultation_messages"

    id: Mapped[uuid.UUID] = uuid_pk()

    consultation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("consultations.id"), nullable=False
    )
    sender_participant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("consultation_participants.id"), nullable=False
    )

    client_message_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    sequence_number: Mapped[int] = mapped_column(BigInteger, nullable=False)

    message_type: Mapped[str] = mapped_column(String(40), nullable=False)

    content_ciphertext: Mapped[bytes | None] = mapped_column(LargeBinary)
    content_key_reference: Mapped[str | None] = mapped_column(String(255))
    content_hash: Mapped[str | None] = mapped_column(String(128))

    attachment_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    reply_to_message_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("consultation_messages.id")
    )

    sent_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())
    tombstoned_at: Mapped[datetime.datetime | None] = mapped_column()
    tombstone_reason: Mapped[str | None] = mapped_column(String(100))

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())

    __table_args__ = (
        CheckConstraint(
            "message_type IN ('TEXT','SYSTEM','ATTACHMENT_REFERENCE','CLINICAL_INSTRUCTION')",
            name="consultation_message_type_check",
        ),
        CheckConstraint(
            "(message_type = 'ATTACHMENT_REFERENCE' AND attachment_id IS NOT NULL) OR "
            "(message_type <> 'ATTACHMENT_REFERENCE' AND content_ciphertext IS NOT NULL)",
            name="consultation_message_content_check",
        ),
        Index("ux_consultation_message_client_id", "consultation_id", "client_message_id", unique=True),
        Index("ux_consultation_message_sequence", "consultation_id", "sequence_number", unique=True),
        Index("ix_consultation_messages_time", "consultation_id", "sequence_number"),
    )


class ConsultationMessageReceipt(Base):
    """Spec section 26.9."""

    __tablename__ = "consultation_message_receipts"

    message_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("consultation_messages.id"), primary_key=True
    )
    participant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("consultation_participants.id"), primary_key=True
    )

    delivered_at: Mapped[datetime.datetime | None] = mapped_column()
    read_at: Mapped[datetime.datetime | None] = mapped_column()

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now(), onupdate=func.now())

    __table_args__ = (
        CheckConstraint(
            "read_at IS NULL OR delivered_at IS NULL OR read_at >= delivered_at",
            name="consultation_message_receipt_time_check",
        ),
    )


class ConsultationNote(Base):
    """Spec section 26.10."""

    __tablename__ = "consultation_notes"

    id: Mapped[uuid.UUID] = uuid_pk()

    consultation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("consultations.id"), nullable=False
    )
    author_provider_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)

    note_type: Mapped[str] = mapped_column(String(50), nullable=False, default="ENCOUNTER_NOTE")
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="DRAFT")

    current_version_number: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    current_version_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("consultation_note_versions.id", use_alter=True, name="fk_consultation_note_current_version"),
    )
    latest_signed_version_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("consultation_note_versions.id", use_alter=True, name="fk_consultation_note_latest_signed_version"),
    )

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now(), onupdate=func.now())
    signed_at: Mapped[datetime.datetime | None] = mapped_column()
    voided_at: Mapped[datetime.datetime | None] = mapped_column()

    version: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)

    __mapper_args__ = {"version_id_col": version}

    __table_args__ = (
        CheckConstraint(
            "note_type IN ('ENCOUNTER_NOTE','ADDITIONAL_PROVIDER_NOTE','SUPERVISOR_NOTE')",
            name="consultation_note_type_check",
        ),
        CheckConstraint("status IN ('DRAFT','SIGNED','AMENDED','VOIDED')", name="consultation_note_status_check"),
        CheckConstraint("current_version_number >= 0", name="consultation_note_version_number_check"),
        Index("ux_consultation_note_author_type", "consultation_id", "author_provider_id", "note_type", unique=True),
        Index("ix_consultation_notes_consultation", "consultation_id", "status"),
    )


class ConsultationNoteVersion(Base):
    """Spec section 26.11. Immutable/append-only — the application layer
    rejects update/delete against this table (spec: "MUST reject update and
    delete operations... a database trigger or restricted role SHOULD
    enforce append-only behaviour" — enforced at the application layer here
    since this codebase has no precedent for DB triggers/restricted roles in
    any other module either).
    """

    __tablename__ = "consultation_note_versions"

    id: Mapped[uuid.UUID] = uuid_pk()

    note_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("consultation_notes.id"), nullable=False)
    version_number: Mapped[int] = mapped_column(Integer, nullable=False)

    change_type: Mapped[str] = mapped_column(String(30), nullable=False)
    schema_version: Mapped[str] = mapped_column(String(30), nullable=False)

    content_ciphertext: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    content_key_reference: Mapped[str] = mapped_column(String(255), nullable=False)
    content_hash: Mapped[str] = mapped_column(String(128), nullable=False)

    previous_version_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("consultation_note_versions.id")
    )

    amendment_reason_code: Mapped[str | None] = mapped_column(String(100))
    amendment_reason: Mapped[str | None] = mapped_column(Text)

    created_by_user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())

    __table_args__ = (
        CheckConstraint(
            "change_type IN ('DRAFT_SAVE','AMENDMENT','ADMINISTRATIVE_VOID')",
            name="consultation_note_version_change_check",
        ),
        CheckConstraint(
            "change_type <> 'AMENDMENT' OR (amendment_reason_code IS NOT NULL AND amendment_reason IS NOT NULL)",
            name="consultation_note_amendment_reason_check",
        ),
        CheckConstraint("version_number > 0", name="consultation_note_version_positive_check"),
        Index("ux_consultation_note_version", "note_id", "version_number", unique=True),
        Index("ix_consultation_note_versions_note", "note_id", "version_number"),
    )


class ConsultationNoteSignature(Base):
    """Spec section 26.12. `signature_value_hash` is an HMAC-SHA256 over the
    canonical content hash + signer + version + timestamp (see
    `infrastructure/crypto.py`) — a tamper-evident attestation, not a real
    PKI/non-repudiation digital signature (no KMS/PKI exists in this
    codebase; documented as an MVP simplification in the module handoff).
    """

    __tablename__ = "consultation_note_signatures"

    id: Mapped[uuid.UUID] = uuid_pk()

    note_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("consultation_notes.id"), nullable=False)
    note_version_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("consultation_note_versions.id"), nullable=False, unique=True
    )

    signer_user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    signer_provider_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)

    signature_method: Mapped[str] = mapped_column(String(60), nullable=False)
    signature_meaning: Mapped[str] = mapped_column(String(500), nullable=False)

    content_hash: Mapped[str] = mapped_column(String(128), nullable=False)
    signature_value_hash: Mapped[str] = mapped_column(String(255), nullable=False)

    identity_assurance_level: Mapped[str] = mapped_column(String(30), nullable=False)
    signed_at: Mapped[datetime.datetime] = mapped_column(nullable=False)

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())

    __table_args__ = (
        CheckConstraint(
            "signature_method IN ('REAUTHENTICATED_ELECTRONIC_SIGNATURE','MFA_ELECTRONIC_SIGNATURE',"
            "'DIGITAL_CERTIFICATE')",
            name="consultation_note_signature_method_check",
        ),
        CheckConstraint("identity_assurance_level IN ('AAL2','AAL3')", name="consultation_note_assurance_check"),
        Index("ix_consultation_note_signatures_note", "note_id", "signed_at"),
    )


class ConsultationDiagnosis(Base):
    """Spec section 26.13."""

    __tablename__ = "consultation_diagnoses"

    id: Mapped[uuid.UUID] = uuid_pk()

    consultation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("consultations.id"), nullable=False
    )
    recorded_by_provider_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)

    diagnosis_type: Mapped[str] = mapped_column(String(30), nullable=False)
    coding_system: Mapped[str | None] = mapped_column(String(60))
    coding_system_version: Mapped[str | None] = mapped_column(String(40))
    code: Mapped[str | None] = mapped_column(String(80))
    display: Mapped[str | None] = mapped_column(String(500))
    clinical_text: Mapped[str | None] = mapped_column(Text)

    rank: Mapped[int | None] = mapped_column(Integer)
    patient_visible: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    status: Mapped[str] = mapped_column(String(30), nullable=False, default="ACTIVE")
    supersedes_diagnosis_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("consultation_diagnoses.id")
    )

    note_version_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("consultation_note_versions.id")
    )

    recorded_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now(), onupdate=func.now())
    retracted_at: Mapped[datetime.datetime | None] = mapped_column()
    retraction_reason: Mapped[str | None] = mapped_column(Text)

    version: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)

    __mapper_args__ = {"version_id_col": version}

    __table_args__ = (
        CheckConstraint(
            "diagnosis_type IN ('DIFFERENTIAL','WORKING','CONFIRMED','RULED_OUT')",
            name="consultation_diagnosis_type_check",
        ),
        CheckConstraint("status IN ('ACTIVE','RETRACTED','SUPERSEDED')", name="consultation_diagnosis_status_check"),
        CheckConstraint("code IS NOT NULL OR clinical_text IS NOT NULL", name="consultation_diagnosis_content_check"),
        CheckConstraint("rank IS NULL OR rank > 0", name="consultation_diagnosis_rank_check"),
        Index("ix_consultation_diagnoses_consultation", "consultation_id", "status", "rank"),
    )


class ConsultationObservation(Base):
    """Spec section 26.14."""

    __tablename__ = "consultation_observations"

    id: Mapped[uuid.UUID] = uuid_pk()

    consultation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("consultations.id"), nullable=False
    )
    recorded_by_provider_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))

    code_system: Mapped[str | None] = mapped_column(String(60))
    code_system_version: Mapped[str | None] = mapped_column(String(40))
    code: Mapped[str | None] = mapped_column(String(80))
    display: Mapped[str] = mapped_column(String(255), nullable=False)

    value_type: Mapped[str] = mapped_column(String(20), nullable=False)
    numeric_value: Mapped[float | None] = mapped_column(Numeric(20, 6))
    text_value: Mapped[str | None] = mapped_column(Text)
    boolean_value: Mapped[bool | None] = mapped_column(Boolean)
    # `none_as_null=True` is required so an unset Python `None` binds as SQL
    # NULL rather than the JSON literal `null` — without it,
    # `consultation_observation_value_check`'s `coded_value IS NULL` branch
    # never matches a JSONB 'null'::jsonb value, and every NUMERIC/TEXT/
    # BOOLEAN observation insert violates the check constraint (confirmed
    # via a real `CheckViolationError` while building this module).
    coded_value: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))

    unit_code: Mapped[str | None] = mapped_column(String(40))
    reference_range: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))
    abnormal_flag: Mapped[str | None] = mapped_column(String(30))

    source: Mapped[str] = mapped_column(String(40), nullable=False)
    source_reference: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    measured_at: Mapped[datetime.datetime] = mapped_column(nullable=False)

    note_version_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("consultation_note_versions.id")
    )

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now(), onupdate=func.now())

    version: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)

    __mapper_args__ = {"version_id_col": version}

    __table_args__ = (
        CheckConstraint(
            "value_type IN ('NUMERIC','TEXT','BOOLEAN','CODED')", name="consultation_observation_value_type_check"
        ),
        CheckConstraint(
            "source IN ('PATIENT_REPORTED','PROVIDER_OBSERVED','DEVICE_REPORTED','SCREENING_IMPORTED')",
            name="consultation_observation_source_check",
        ),
        CheckConstraint(
            "abnormal_flag IS NULL OR abnormal_flag IN ('LOW','HIGH','CRITICAL','NORMAL','UNKNOWN')",
            name="consultation_observation_abnormal_check",
        ),
        CheckConstraint(
            "(value_type = 'NUMERIC' AND numeric_value IS NOT NULL AND text_value IS NULL "
            "AND boolean_value IS NULL AND coded_value IS NULL) OR "
            "(value_type = 'TEXT' AND text_value IS NOT NULL AND numeric_value IS NULL "
            "AND boolean_value IS NULL AND coded_value IS NULL) OR "
            "(value_type = 'BOOLEAN' AND boolean_value IS NOT NULL AND numeric_value IS NULL "
            "AND text_value IS NULL AND coded_value IS NULL) OR "
            "(value_type = 'CODED' AND coded_value IS NOT NULL AND numeric_value IS NULL "
            "AND text_value IS NULL AND boolean_value IS NULL)",
            name="consultation_observation_value_check",
        ),
        Index("ix_consultation_observations_consultation", "consultation_id", "measured_at"),
    )


class ConsultationAttachment(Base):
    """Spec section 26.15. The binary file itself remains owned by the
    Documents module (`app.shared.documents.port`) — this row only
    associates a `document_id` with the consultation.
    """

    __tablename__ = "consultation_attachments"

    id: Mapped[uuid.UUID] = uuid_pk()

    consultation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("consultations.id"), nullable=False
    )
    document_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    uploaded_by_participant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("consultation_participants.id"), nullable=False
    )

    attachment_type: Mapped[str] = mapped_column(String(50), nullable=False)
    visibility: Mapped[str] = mapped_column(String(40), nullable=False)

    processing_status: Mapped[str] = mapped_column(String(30), nullable=False, default="PENDING_UPLOAD")

    caption: Mapped[str | None] = mapped_column(String(500))
    include_in_medical_record: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    decision_locked: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now(), onupdate=func.now())
    removed_at: Mapped[datetime.datetime | None] = mapped_column()
    removal_reason: Mapped[str | None] = mapped_column(String(500))

    version: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)

    __mapper_args__ = {"version_id_col": version}

    __table_args__ = (
        CheckConstraint(
            "attachment_type IN ('PATIENT_SHARED_IMAGE','PATIENT_SHARED_DOCUMENT','PROVIDER_SHARED_DOCUMENT',"
            "'CLINICAL_IMAGE','SCREENSHOT','EXTERNAL_REPORT','OTHER')",
            name="consultation_attachment_type_check",
        ),
        CheckConstraint(
            "visibility IN ('ALL_PARTICIPANTS','CLINICAL_TEAM','PATIENT_AND_PROVIDER','PROVIDER_ONLY')",
            name="consultation_attachment_visibility_check",
        ),
        CheckConstraint(
            "processing_status IN ('PENDING_UPLOAD','UPLOADED','PROCESSING','AVAILABLE','REJECTED',"
            "'MALWARE_DETECTED','REMOVED')",
            name="consultation_attachment_processing_check",
        ),
        Index(
            "ux_consultation_attachment_document",
            "consultation_id",
            "document_id",
            unique=True,
            postgresql_where=text("removed_at IS NULL"),
        ),
        Index("ix_consultation_attachments_consultation", "consultation_id", "processing_status"),
    )


class ConsultationOutcome(Base):
    """Spec section 26.16."""

    __tablename__ = "consultation_outcomes"

    id: Mapped[uuid.UUID] = uuid_pk()

    consultation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("consultations.id"), nullable=False, unique=True
    )
    recorded_by_provider_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)

    disposition: Mapped[str] = mapped_column(String(60), nullable=False)

    patient_instructions_ciphertext: Mapped[bytes | None] = mapped_column(LargeBinary)
    patient_instructions_key_reference: Mapped[str | None] = mapped_column(String(255))

    follow_up_recommended: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    follow_up_target_date: Mapped[datetime.date | None] = mapped_column(Date)
    recommended_service_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))

    prescription_requested: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    prescription_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    referral_requested: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    referral_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    tests_requested: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    emergency_escalation: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now(), onupdate=func.now())

    version: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)

    __mapper_args__ = {"version_id_col": version}

    __table_args__ = (
        CheckConstraint(
            "disposition IN ('SELF_CARE','ROUTINE_FOLLOW_UP','FOLLOW_UP_REQUIRED','REFERRED',"
            "'PRESCRIPTION_ISSUED','TESTS_REQUESTED','EMERGENCY_ESCALATION','HOSPITAL_ADMISSION_RECOMMENDED',"
            "'NO_CLINICAL_SERVICE_DELIVERED','OTHER')",
            name="consultation_outcome_disposition_check",
        ),
        CheckConstraint(
            "follow_up_recommended = FALSE OR follow_up_target_date IS NOT NULL OR recommended_service_id IS NOT NULL",
            name="consultation_outcome_follow_up_check",
        ),
    )


class ConsultationRecording(Base):
    """Spec section 26.17."""

    __tablename__ = "consultation_recordings"

    id: Mapped[uuid.UUID] = uuid_pk()

    consultation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("consultations.id"), nullable=False
    )
    communication_session_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("consultation_communication_sessions.id"), nullable=False
    )

    status: Mapped[str] = mapped_column(String(30), nullable=False, default="DISABLED")

    provider_recording_id: Mapped[str | None] = mapped_column(String(255))
    document_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))

    requested_by_user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    started_at: Mapped[datetime.datetime | None] = mapped_column()
    stopped_at: Mapped[datetime.datetime | None] = mapped_column()
    available_at: Mapped[datetime.datetime | None] = mapped_column()
    retention_until: Mapped[datetime.datetime | None] = mapped_column()
    deleted_at: Mapped[datetime.datetime | None] = mapped_column()

    failure_code: Mapped[str | None] = mapped_column(String(100))
    failure_summary: Mapped[str | None] = mapped_column(String(500))

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now(), onupdate=func.now())

    version: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)

    __mapper_args__ = {"version_id_col": version}

    __table_args__ = (
        CheckConstraint(
            "status IN ('DISABLED','CONSENT_PENDING','READY','RECORDING','STOPPED','PROCESSING','AVAILABLE',"
            "'FAILED','DELETED')",
            name="consultation_recording_status_check",
        ),
        CheckConstraint(
            "stopped_at IS NULL OR started_at IS NULL OR stopped_at >= started_at",
            name="consultation_recording_time_check",
        ),
        Index(
            "ux_consultation_active_recording",
            "consultation_id",
            unique=True,
            postgresql_where=text("status IN ('CONSENT_PENDING', 'READY', 'RECORDING', 'STOPPED', 'PROCESSING')"),
        ),
        Index(
            "ux_consultation_provider_recording",
            "provider_recording_id",
            unique=True,
            postgresql_where=text("provider_recording_id IS NOT NULL"),
        ),
    )


class ConsultationRecordingConsent(Base):
    """Spec section 26.18."""

    __tablename__ = "consultation_recording_consents"

    recording_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("consultation_recordings.id"), primary_key=True
    )
    participant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("consultation_participants.id"), primary_key=True
    )
    consultation_consent_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("consultation_consents.id"), nullable=False
    )

    consent_verified_at: Mapped[datetime.datetime] = mapped_column(nullable=False)
    withdrawn_at: Mapped[datetime.datetime | None] = mapped_column()


class ConsultationStatusHistory(Base):
    """Spec section 26.19."""

    __tablename__ = "consultation_status_history"

    id: Mapped[uuid.UUID] = uuid_pk()

    consultation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("consultations.id"), nullable=False
    )

    status_dimension: Mapped[str] = mapped_column(String(40), nullable=False)
    previous_status: Mapped[str | None] = mapped_column(String(40))
    new_status: Mapped[str] = mapped_column(String(40), nullable=False)

    changed_by_user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    actor_type: Mapped[str | None] = mapped_column(String(40))
    reason_code: Mapped[str | None] = mapped_column(String(100))
    comments: Mapped[str | None] = mapped_column(Text)

    source_type: Mapped[str | None] = mapped_column(String(60))
    source_reference: Mapped[str | None] = mapped_column(String(255))

    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())

    __table_args__ = (
        CheckConstraint(
            "status_dimension IN ('OPERATIONAL','PROVISIONING','DOCUMENTATION','CONSENT','RECORDING')",
            name="consultation_status_dimension_check",
        ),
        Index("ix_consultation_status_history", "consultation_id", "created_at"),
    )


class ConsultationIncident(Base):
    """Spec section 26.20. `details_ciphertext` holds Fernet-encrypted free
    text (same rationale as `ConsultationMessage.content_ciphertext`).
    """

    __tablename__ = "consultation_incidents"

    id: Mapped[uuid.UUID] = uuid_pk()

    consultation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("consultations.id"), nullable=False
    )

    category: Mapped[str] = mapped_column(String(50), nullable=False)
    severity: Mapped[str] = mapped_column(String(20), nullable=False)
    status: Mapped[str] = mapped_column(String(30), nullable=False, default="OPEN")

    summary: Mapped[str] = mapped_column(String(500), nullable=False)
    details_ciphertext: Mapped[bytes | None] = mapped_column(LargeBinary)
    details_key_reference: Mapped[str | None] = mapped_column(String(255))

    raised_by_user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    assigned_to_user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    external_case_reference: Mapped[str | None] = mapped_column(String(255))

    raised_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())
    resolved_at: Mapped[datetime.datetime | None] = mapped_column()
    resolution_summary: Mapped[str | None] = mapped_column(String(500))

    version: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)

    __mapper_args__ = {"version_id_col": version}

    __table_args__ = (
        CheckConstraint(
            "category IN ('CONNECTION_FAILURE','IDENTITY_CONCERN','CONSENT_CONCERN','INAPPROPRIATE_BEHAVIOUR',"
            "'PRIVACY_BREACH','CLINICAL_SAFETY','EMERGENCY_ESCALATION','PROVIDER_NO_SHOW','PATIENT_NO_SHOW',"
            "'OTHER')",
            name="consultation_incident_category_check",
        ),
        CheckConstraint("severity IN ('LOW','MEDIUM','HIGH','CRITICAL')", name="consultation_incident_severity_check"),
        CheckConstraint(
            "status IN ('OPEN','UNDER_REVIEW','RESOLVED','CLOSED')", name="consultation_incident_status_check"
        ),
        Index(
            "ix_consultation_incidents_open",
            "severity",
            "raised_at",
            postgresql_where=text("status IN ('OPEN', 'UNDER_REVIEW')"),
        ),
        Index("ix_consultation_incidents_consultation", "consultation_id", "raised_at"),
    )


class ConsultationProcessedEvent(Base):
    """Spec section 26.21 — idempotent consumption of appointment,
    provider, document, prescription, referral, and real-time events.
    """

    __tablename__ = "consultation_processed_events"

    event_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)

    event_type: Mapped[str] = mapped_column(String(150), nullable=False)
    source_module: Mapped[str | None] = mapped_column(String(80))
    processed_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())


class EventOutbox(Base):
    """Consultation module's own transactional outbox (spec 2.2, 26.23),
    dispatched by the shared `app.core.outbox.OutboxDispatcher` (same as
    every other module's own outbox). Spec's own literal table name
    (`consultation_event_outbox`) already avoids the `event_outbox`
    collision Appointments/Onboarding/Providers had to rename around, but
    spec 26.23's `attempt_count` column is renamed to `attempts` here since
    the shared dispatcher reads/writes that exact attribute name (see
    `appointments.domain.models.EventOutbox`, which does the same) — the
    same kind of "shared-infra compatibility" deviation as the table
    rename, just at the column level.
    """

    __tablename__ = "consultation_event_outbox"

    id: Mapped[uuid.UUID] = uuid_pk()

    aggregate_type: Mapped[str] = mapped_column(String(100), nullable=False, default="Consultation")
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
            "status IN ('PENDING','PROCESSING','PROCESSED','FAILED')", name="consultation_outbox_status_check"
        ),
        Index(
            "ix_consultation_outbox_pending",
            "status",
            "available_at",
            postgresql_where=text("status IN ('PENDING', 'FAILED')"),
        ),
    )
