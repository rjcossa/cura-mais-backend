"""user_role uniqueness only for active grants

Revision ID: dbd0a9935ed2
Revises: aa27a9d1f171
Create Date: 2026-08-02 21:31:07.965073

`ux_user_role` was a total `UNIQUE (user_id, role_id)`, but revoking a role
does not delete its row — it sets `active = false` and stamps
`revoked_at`/`revoked_by`/`revoke_reason`. The slot therefore stayed
occupied forever, and granting the same role again failed on the INSERT
with a raw `UniqueViolationError` surfacing as a 500:

    POST /admin/users/{id}/roles  ->  500
    duplicate key value violates unique constraint "ux_user_role"

The two halves of the schema disagreed: the revocation columns say
`user_roles` is a grant *history*, the constraint said it is a set of
current grants. This resolves it in favour of history — at most one live
grant per (user, role), any number of revoked ones behind it.

Safe without touching a single row, because every read in
`SqlAlchemyRoleRepository` already filters `active IS TRUE AND revoked_at
IS NULL`; a historical row was never visible as a live grant.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "dbd0a9935ed2"
down_revision: str | Sequence[str] | None = "aa27a9d1f171"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.drop_constraint(op.f("ux_user_role"), "user_roles", type_="unique")
    op.create_index(
        "ux_user_role_active",
        "user_roles",
        ["user_id", "role_id"],
        unique=True,
        postgresql_where=sa.text("active"),
    )


def downgrade() -> None:
    """Downgrade schema.

    **Lossy, and unavoidably so.** A total unique constraint cannot coexist
    with the grant history this migration allows, so every revoked row that
    shares a (user_id, role_id) with a surviving row has to go first. The
    live grant is the one kept — losing a current role assignment would
    change who can do what, whereas losing the record of an old revocation
    only costs audit detail (which `identity_security_events` still holds:
    `UserRoleAssigned`/`UserRoleRevoked` are written for every change).
    """
    op.execute(
        sa.text(
            """
            DELETE FROM user_roles a
            USING user_roles b
            WHERE a.user_id = b.user_id
              AND a.role_id = b.role_id
              AND a.id <> b.id
              AND (
                    (a.active IS FALSE AND b.active IS TRUE)
                 OR (a.active = b.active AND a.assigned_at < b.assigned_at)
                 OR (a.active = b.active AND a.assigned_at = b.assigned_at AND a.id < b.id)
              )
            """
        )
    )
    op.drop_index("ux_user_role_active", table_name="user_roles", postgresql_where=sa.text("active"))
    op.create_unique_constraint(
        op.f("ux_user_role"), "user_roles", ["user_id", "role_id"], postgresql_nulls_not_distinct=False
    )
