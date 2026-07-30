"""nutrition assessment fact immutability trigger

Revision ID: 4778d39bb2f5
Revises: 10a93276c24b
Create Date: 2026-07-29 21:54:01.707890

Closes the gap flagged in the previous migration's own follow-on note
(handoff architecture decision 7): `nutrition_assessment_facts` had no
trigger of its own, only an application-level
`_MUTABLE_ASSESSMENT_STATUSES` check in
`NutritionAssessmentService.upsert_fact` stood between a completed
assessment and a mutated fact. A direct DB write (or a bug bypassing the
service layer) could still change or delete a fact after its parent
assessment reached `COMPLETED`.

Unlike `reject_nutrition_immutable_change` (flat append-only tables, no
join needed), this trigger must look at the *parent* assessment's status,
since the fact row itself carries no status of its own. `BEFORE UPDATE OR
DELETE FOR EACH ROW` with a subquery back to `nutrition_assessments` is
cheap here — assessments have at most a few dozen facts, nowhere near a
hot per-row-trigger path.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '4778d39bb2f5'
down_revision: Union[str, Sequence[str], None] = '10a93276c24b'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.execute(
        """
        CREATE OR REPLACE FUNCTION reject_nutrition_completed_assessment_fact_change()
        RETURNS TRIGGER AS $$
        DECLARE
            parent_status VARCHAR;
        BEGIN
            SELECT status INTO parent_status
            FROM nutrition_assessments
            WHERE id = OLD.assessment_id;

            IF parent_status = 'COMPLETED' THEN
                RAISE EXCEPTION 'Cannot modify facts of a completed nutrition assessment'
                    USING ERRCODE = 'integrity_constraint_violation';
            END IF;

            RETURN COALESCE(NEW, OLD);
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_nutrition_assessment_facts_immutable_when_completed
        BEFORE UPDATE OR DELETE ON nutrition_assessment_facts
        FOR EACH ROW
        EXECUTE FUNCTION reject_nutrition_completed_assessment_fact_change();
        """
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.execute(
        "DROP TRIGGER IF EXISTS trg_nutrition_assessment_facts_immutable_when_completed "
        "ON nutrition_assessment_facts"
    )
    op.execute("DROP FUNCTION IF EXISTS reject_nutrition_completed_assessment_fact_change()")
