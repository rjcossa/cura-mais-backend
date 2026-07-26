"""repair screening current published version fk

Revision ID: 4533e24317bd
Revises: a0184b107b8f
Create Date: 2026-07-24 00:23:47.217502

Repairs environments that are stamped at (or past) `8b6f6a90c721` but are
missing `fk_screening_current_published_version` on
`screening_templates.current_published_version_id` — e.g. because the
constraint was added out of band and then dropped, or the environment
diverged from the migration history some other way. A plain
`alembic upgrade head` cannot fix this: the revision that creates the
constraint has already been recorded as applied, so Alembic will never
re-run it.

This revision does not depend on editing `8b6f6a90c721` (an already-applied
revision must not be changed after the fact) — it inspects the live schema
and creates the constraint only when it is absent, so it is a safe no-op on
a database that already has it (e.g. a brand-new database that ran
`8b6f6a90c721` correctly).
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '4533e24317bd'
down_revision: Union[str, Sequence[str], None] = 'a0184b107b8f'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_TABLE = 'screening_templates'
_CONSTRAINT = 'fk_screening_current_published_version'


def _has_constraint(inspector: sa.inspect) -> bool:
    return any(fk['name'] == _CONSTRAINT for fk in inspector.get_foreign_keys(_TABLE))


def upgrade() -> None:
    """Create the FK only when it's missing; no-op on a healthy database."""
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if _has_constraint(inspector):
        return
    op.create_foreign_key(
        _CONSTRAINT, _TABLE, 'screening_template_versions',
        ['current_published_version_id'], ['id'],
    )


def downgrade() -> None:
    """No-op by design.

    The constraint's create/drop lifecycle is owned by `8b6f6a90c721`,
    whose own `downgrade()` unconditionally drops it next in the downgrade
    chain. If this revision's downgrade also dropped it, that later
    `DROP CONSTRAINT` would fail against a constraint that's already gone.
    Repairing a database this revision found already-healthy has nothing
    to undo either way.
    """
    pass
