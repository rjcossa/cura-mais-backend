"""add prescription discarded clinical status

Revision ID: f4c9c4edb6b0
Revises: 4533e24317bd
Create Date: 2026-07-25 17:18:14.579420

There was no valid way to discard a `prescriptions` row that never reached
`ISSUED` before this: `prescription_issue_fields_check` requires
`prescription_number`/`issued_at`/`canonical_payload_hash` to be set for
every `clinical_status` except `DRAFT`/`PENDING_SIGNATURE`/
`SIGNATURE_FAILED` — so the obvious choice, reusing `CANCELLED` (as
`DraftService.discard_draft` originally did), violates that constraint,
since a discarded draft has none of those fields. `DISCARDED` is a new
terminal pre-issue status, added to both the status-list check and the
issue-fields exemption list alongside the three pre-issue statuses already
there.
"""
from typing import Sequence, Union

from alembic import op

# revision identifiers, used by Alembic.
revision: str = 'f4c9c4edb6b0'
down_revision: Union[str, Sequence[str], None] = '4533e24317bd'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.drop_constraint("prescription_clinical_status_check", "prescriptions", type_="check")
    op.create_check_constraint(
        "prescription_clinical_status_check",
        "prescriptions",
        "clinical_status IN ('DRAFT','PENDING_SIGNATURE','SIGNATURE_FAILED','DISCARDED','ISSUED','CANCELLED','EXPIRED',"
        "'SUPERSEDED','VOIDED')",
    )
    op.drop_constraint("prescription_issue_fields_check", "prescriptions", type_="check")
    op.create_check_constraint(
        "prescription_issue_fields_check",
        "prescriptions",
        "clinical_status IN ('DRAFT','PENDING_SIGNATURE','SIGNATURE_FAILED','DISCARDED') OR "
        "(prescription_number IS NOT NULL AND issued_at IS NOT NULL AND canonical_payload_hash IS NOT NULL)",
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_constraint("prescription_issue_fields_check", "prescriptions", type_="check")
    op.create_check_constraint(
        "prescription_issue_fields_check",
        "prescriptions",
        "clinical_status IN ('DRAFT','PENDING_SIGNATURE','SIGNATURE_FAILED') OR "
        "(prescription_number IS NOT NULL AND issued_at IS NOT NULL AND canonical_payload_hash IS NOT NULL)",
    )
    op.drop_constraint("prescription_clinical_status_check", "prescriptions", type_="check")
    op.create_check_constraint(
        "prescription_clinical_status_check",
        "prescriptions",
        "clinical_status IN ('DRAFT','PENDING_SIGNATURE','SIGNATURE_FAILED','ISSUED','CANCELLED','EXPIRED',"
        "'SUPERSEDED','VOIDED')",
    )
