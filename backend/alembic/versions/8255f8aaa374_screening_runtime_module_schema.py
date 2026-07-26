"""screening runtime module schema

Revision ID: 8255f8aaa374
Revises: 165e1126d6ca
Create Date: 2026-07-21 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = '8255f8aaa374'
down_revision: Union[str, Sequence[str], None] = '165e1126d6ca'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        'screening_assignments',
        sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
        sa.Column('template_version_id', sa.UUID(), nullable=False),
        sa.Column('patient_id', sa.UUID(), nullable=False),
        sa.Column('dependant_id', sa.UUID(), nullable=True),
        sa.Column('source_type', sa.String(length=40), nullable=False),
        sa.Column('source_reference_id', sa.UUID(), nullable=True),
        sa.Column('provider_id', sa.UUID(), nullable=True),
        sa.Column('service_id', sa.UUID(), nullable=True),
        sa.Column('institution_id', sa.UUID(), nullable=True),
        sa.Column('required', sa.Boolean(), nullable=False),
        sa.Column('completion_policy', sa.String(length=50), nullable=False),
        sa.Column('status', sa.String(length=30), nullable=False),
        sa.Column('due_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('maximum_attempts', sa.Integer(), nullable=False),
        sa.Column('attempts_started', sa.Integer(), nullable=False),
        sa.Column('completed_session_id', sa.UUID(), nullable=True),
        sa.Column('due_soon_notified_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('overdue_notified_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_by', sa.UUID(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('cancelled_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('version', sa.BigInteger(), nullable=False),
        sa.CheckConstraint("source_type IN ('APPOINTMENT','PROVIDER','PATIENT_SELF_SERVICE','HEALTH_CAMPAIGN','FOLLOW_UP','BACK_OFFICE','SYSTEM')", name='screening_assignment_source_check'),
        sa.CheckConstraint("completion_policy IN ('BEFORE_BOOKING','BEFORE_CONFIRMATION','BEFORE_APPOINTMENT','BEFORE_CONSULTATION','OPTIONAL')", name='screening_assignment_completion_policy_check'),
        sa.CheckConstraint("status IN ('PENDING','IN_PROGRESS','COMPLETED','EXPIRED','CANCELLED','REPLACED')", name='screening_assignment_status_check'),
        sa.CheckConstraint('maximum_attempts > 0 AND attempts_started >= 0 AND attempts_started <= maximum_attempts', name='screening_assignment_attempts_check'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_screening_assignments_patient', 'screening_assignments', ['patient_id', 'status', 'due_at'])
    op.create_index('ix_screening_assignments_source', 'screening_assignments', ['source_type', 'source_reference_id'])
    op.create_index(
        'ux_screening_assignment_source', 'screening_assignments',
        ['source_type', 'source_reference_id', 'patient_id', 'template_version_id'],
        unique=True,
        postgresql_where=sa.text("source_reference_id IS NOT NULL AND status IN ('PENDING', 'IN_PROGRESS', 'COMPLETED')"),
    )

    op.create_table(
        'screening_sessions',
        sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
        sa.Column('assignment_id', sa.UUID(), nullable=False),
        sa.Column('attempt_number', sa.Integer(), nullable=False),
        sa.Column('respondent_user_id', sa.UUID(), nullable=False),
        sa.Column('respondent_type', sa.String(length=40), nullable=False),
        sa.Column('locale', sa.String(length=20), nullable=False),
        sa.Column('status', sa.String(length=30), nullable=False),
        sa.Column('current_section_code', sa.String(length=120), nullable=True),
        sa.Column('progress_percentage', sa.Integer(), nullable=False),
        sa.Column('definition_checksum', sa.String(length=255), nullable=False),
        sa.Column('started_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('last_activity_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('ready_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('submitted_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('expires_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('abandoned_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('version', sa.BigInteger(), nullable=False),
        sa.CheckConstraint("respondent_type IN ('PATIENT','GUARDIAN','AUTHORISED_CAREGIVER','PROVIDER_ASSISTED','BACK_OFFICE_ASSISTED')", name='screening_session_respondent_check'),
        sa.CheckConstraint("status IN ('CREATED','IN_PROGRESS','READY_TO_SUBMIT','SUBMITTED','ABANDONED','EXPIRED','CANCELLED')", name='screening_session_status_check'),
        sa.CheckConstraint('progress_percentage BETWEEN 0 AND 100', name='screening_session_progress_check'),
        sa.ForeignKeyConstraint(['assignment_id'], ['screening_assignments.id']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('assignment_id', 'attempt_number', name='ux_screening_session_attempt'),
    )
    op.create_index('ix_screening_sessions_assignment', 'screening_sessions', ['assignment_id', 'status'])

    op.create_table(
        'screening_session_sections',
        sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
        sa.Column('session_id', sa.UUID(), nullable=False),
        sa.Column('section_code', sa.String(length=120), nullable=False),
        sa.Column('visible', sa.Boolean(), nullable=False),
        sa.Column('completed', sa.Boolean(), nullable=False),
        sa.Column('first_viewed_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('completed_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['session_id'], ['screening_sessions.id']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('session_id', 'section_code', name='ux_screening_session_section'),
    )

    op.create_table(
        'screening_answers',
        sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
        sa.Column('session_id', sa.UUID(), nullable=False),
        sa.Column('question_code', sa.String(length=120), nullable=False),
        sa.Column('question_type', sa.String(length=50), nullable=False),
        sa.Column('answer_value', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column('visible_at_last_evaluation', sa.Boolean(), nullable=False),
        sa.Column('excluded_from_submission', sa.Boolean(), nullable=False),
        sa.Column('validation_warnings', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column('answered_by_user_id', sa.UUID(), nullable=False),
        sa.Column('answered_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('version', sa.BigInteger(), nullable=False),
        sa.ForeignKeyConstraint(['session_id'], ['screening_sessions.id']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('session_id', 'question_code', name='ux_screening_answer_question'),
    )
    op.create_index('ix_screening_answers_session', 'screening_answers', ['session_id'])

    op.create_table(
        'screening_answer_files',
        sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
        sa.Column('session_id', sa.UUID(), nullable=False),
        sa.Column('question_code', sa.String(length=120), nullable=False),
        sa.Column('document_id', sa.UUID(), nullable=False),
        sa.Column('file_name', sa.String(length=255), nullable=False),
        sa.Column('mime_type', sa.String(length=120), nullable=False),
        sa.Column('file_size', sa.BigInteger(), nullable=False),
        sa.Column('processing_status', sa.String(length=30), nullable=False),
        sa.Column('current', sa.Boolean(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('deleted_at', sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("processing_status IN ('PENDING_UPLOAD','UPLOADED','PROCESSING','AVAILABLE','REJECTED','DELETED')", name='screening_answer_file_status_check'),
        sa.ForeignKeyConstraint(['session_id'], ['screening_sessions.id']),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_screening_answer_files', 'screening_answer_files', ['session_id', 'question_code', 'current'])

    op.create_table(
        'screening_response_snapshots',
        sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
        sa.Column('session_id', sa.UUID(), nullable=False),
        sa.Column('assignment_id', sa.UUID(), nullable=False),
        sa.Column('template_version_id', sa.UUID(), nullable=False),
        sa.Column('patient_id', sa.UUID(), nullable=False),
        sa.Column('dependant_id', sa.UUID(), nullable=True),
        sa.Column('provider_id', sa.UUID(), nullable=True),
        sa.Column('service_id', sa.UUID(), nullable=True),
        sa.Column('appointment_id', sa.UUID(), nullable=True),
        sa.Column('respondent_user_id', sa.UUID(), nullable=False),
        sa.Column('respondent_type', sa.String(length=40), nullable=False),
        sa.Column('locale', sa.String(length=20), nullable=False),
        sa.Column('definition_checksum', sa.String(length=255), nullable=False),
        sa.Column('snapshot_payload', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column('submitted_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['assignment_id'], ['screening_assignments.id']),
        sa.ForeignKeyConstraint(['session_id'], ['screening_sessions.id']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('session_id'),
    )
    op.create_index('ix_screening_snapshots_patient', 'screening_response_snapshots', ['patient_id', 'submitted_at'])
    op.create_index(
        'ix_screening_snapshots_appointment', 'screening_response_snapshots', ['appointment_id'],
        postgresql_where=sa.text('appointment_id IS NOT NULL'),
    )

    op.create_table(
        'screening_runtime_status_history',
        sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
        sa.Column('entity_type', sa.String(length=30), nullable=False),
        sa.Column('entity_id', sa.UUID(), nullable=False),
        sa.Column('previous_status', sa.String(length=30), nullable=True),
        sa.Column('new_status', sa.String(length=30), nullable=False),
        sa.Column('changed_by', sa.UUID(), nullable=True),
        sa.Column('reason_code', sa.String(length=100), nullable=True),
        sa.Column('comments', sa.Text(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.CheckConstraint("entity_type IN ('ASSIGNMENT', 'SESSION')", name='screening_runtime_entity_type_check'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_screening_runtime_status_history', 'screening_runtime_status_history', ['entity_type', 'entity_id', 'created_at'])

    op.create_table(
        'screening_runtime_processed_events',
        sa.Column('event_id', sa.UUID(), nullable=False),
        sa.Column('event_type', sa.String(length=150), nullable=False),
        sa.Column('processed_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.PrimaryKeyConstraint('event_id'),
    )

    op.create_table(
        'screening_runtime_event_outbox',
        sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
        sa.Column('event_type', sa.String(length=100), nullable=False),
        sa.Column('aggregate_type', sa.String(length=100), nullable=False),
        sa.Column('aggregate_id', sa.UUID(), nullable=True),
        sa.Column('payload', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('attempts', sa.Integer(), nullable=False),
        sa.Column('last_error', sa.Text(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('processed_at', sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("status IN ('PENDING','PROCESSING','PROCESSED','FAILED')", name='screening_runtime_event_outbox_status_check'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(
        'ix_screening_runtime_event_outbox_pending', 'screening_runtime_event_outbox', ['created_at'],
        postgresql_where=sa.text("status = 'PENDING'"),
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_table('screening_runtime_event_outbox')
    op.drop_table('screening_runtime_processed_events')
    op.drop_index('ix_screening_runtime_status_history', table_name='screening_runtime_status_history')
    op.drop_table('screening_runtime_status_history')
    op.drop_index('ix_screening_snapshots_appointment', table_name='screening_response_snapshots')
    op.drop_index('ix_screening_snapshots_patient', table_name='screening_response_snapshots')
    op.drop_table('screening_response_snapshots')
    op.drop_index('ix_screening_answer_files', table_name='screening_answer_files')
    op.drop_table('screening_answer_files')
    op.drop_index('ix_screening_answers_session', table_name='screening_answers')
    op.drop_table('screening_answers')
    op.drop_table('screening_session_sections')
    op.drop_index('ix_screening_sessions_assignment', table_name='screening_sessions')
    op.drop_table('screening_sessions')
    op.drop_index('ux_screening_assignment_source', table_name='screening_assignments')
    op.drop_index('ix_screening_assignments_source', table_name='screening_assignments')
    op.drop_index('ix_screening_assignments_patient', table_name='screening_assignments')
    op.drop_table('screening_assignments')
