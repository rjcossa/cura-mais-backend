"""nutrition encrypt clinical free text

Revision ID: e5f28c1b60a7
Revises: c4b1e07a92f3
Create Date: 2026-08-01 20:05:00.000000

Makes the Nutrition module's three `*_encrypted` columns actually encrypted.

`nutrition_engagements.closure_comments_encrypted`,
`nutrition_assessments.interpreted_summary_encrypted` and
`nutrition_goals.description_encrypted` were declared `TEXT` and stored
plaintext, because no field-level encryption key was provisioned for this
module. The `_encrypted` suffix therefore promised protection the data did
not have — worse than an honestly-named plaintext column, since a schema
audit would have read them as safe.

This migration converts each to `BYTEA` and encrypts whatever is already
there, rather than dropping it: the values are clinical free-text
(engagement closure comments, assessment interpreted summaries, goal
descriptions) and discarding them silently would be its own data loss. The
encryption is done in Python because the key lives in application config,
not in the database — `alembic/env.py` already puts the app package on
`sys.path`, so importing the cipher here is safe.

Reversible: `downgrade()` decrypts back to `TEXT` with the same key. Both
directions therefore require `NUTRITION_CONTENT_ENCRYPTION_KEY` to be the
key in force when the rows were written; re-keying existing rows has no
migration path (documented in
`app/modules/nutrition/infrastructure/crypto.py`).
"""

from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = 'e5f28c1b60a7'
down_revision: Union[str, Sequence[str], None] = 'c4b1e07a92f3'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_COLUMNS = (
    ("nutrition_engagements", "closure_comments_encrypted"),
    ("nutrition_assessments", "interpreted_summary_encrypted"),
    ("nutrition_goals", "description_encrypted"),
)


def _cipher():
    from app.modules.nutrition.infrastructure.crypto import get_content_cipher

    return get_content_cipher()


def upgrade() -> None:
    """Upgrade schema."""
    connection = op.get_bind()
    cipher = _cipher()

    for table, column in _COLUMNS:
        # Stage the ciphertext in a new column so the plaintext is never
        # half-converted if this fails partway.
        op.add_column(table, sa.Column(f"{column}_bytes", sa.LargeBinary(), nullable=True))

        rows = connection.execute(
            sa.text(f"SELECT id, {column} FROM {table} WHERE {column} IS NOT NULL")  # noqa: S608 - fixed identifiers
        ).fetchall()
        for row_id, plaintext in rows:
            connection.execute(
                sa.text(f"UPDATE {table} SET {column}_bytes = :value WHERE id = :id"),  # noqa: S608
                {"value": cipher.encrypt(plaintext), "id": row_id},
            )

        op.drop_column(table, column)
        op.alter_column(table, f"{column}_bytes", new_column_name=column)


def downgrade() -> None:
    """Downgrade schema."""
    connection = op.get_bind()
    cipher = _cipher()

    for table, column in _COLUMNS:
        op.add_column(table, sa.Column(f"{column}_text", sa.Text(), nullable=True))

        rows = connection.execute(
            sa.text(f"SELECT id, {column} FROM {table} WHERE {column} IS NOT NULL")  # noqa: S608
        ).fetchall()
        for row_id, ciphertext in rows:
            connection.execute(
                sa.text(f"UPDATE {table} SET {column}_text = :value WHERE id = :id"),  # noqa: S608
                {"value": cipher.decrypt(ciphertext), "id": row_id},
            )

        op.drop_column(table, column)
        op.alter_column(table, f"{column}_text", new_column_name=column)
