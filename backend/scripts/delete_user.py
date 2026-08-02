#!/usr/bin/env python
"""Deletes a user — softly by default, permanently only if you insist.

**Soft delete is the default, and it is the one you almost always want.**
It sets `deleted_at`, moves the account to `DELETED`, and destroys every
credential the person could authenticate with, while leaving the `users`
row in place. That row is what keeps the rest of the platform coherent:
prescriptions, orders, appointments, consultations and nutrition
engagements all carry `patient_id`/`customer_user_id`/`user_id` values
that are plain UUID columns with no foreign key, so nothing at the
database level would stop you removing the row — the references would
simply stop resolving, silently, in clinical and financial records that
are supposed to be permanent.

After a soft delete the account is invisible to the whole application:
`SqlAlchemyUserRepository` filters `deleted_at IS NULL` on every lookup,
and login rejects `DELETED` outright. The partial unique indexes
(`ux_users_email`/`ux_users_mobile`, both `WHERE deleted_at IS NULL`) mean
the email and mobile are immediately free for a fresh registration.

What soft delete destroys, so no route back in survives:

- the password hash, and the whole `password_history` for that user
- every `authentication_identities` row — otherwise a Google/Apple sign-in
  would resurrect access to a "deleted" account
- every session, plus a `token_version` bump so live access tokens die
- MFA methods and unused recovery codes
- unused verification tokens
- every active role assignment (revoked, not deleted — the grant history
  stays auditable)

and, unless you pass `--keep-identifiers`, it replaces the email with a
`deleted-<id>@deleted.invalid` tombstone and drops the mobile number. The
tombstone rather than NULL is not decoration: `users_identifier_required`
requires email or mobile to be non-null.

`--hard` really deletes the row. It first counts every reference to that
user id across the database and **refuses if it finds any** — pass
`--force` to override, and understand you are orphaning those records. Use
it for throwaway test accounts, not for a real person's data: "a real
person asked to be forgotten" is what soft delete with the tombstone is
for.

Usage:
    python -m scripts.delete_user --email USER_EMAIL                  # soft delete (prompts)
    python -m scripts.delete_user --email USER_EMAIL --yes            # soft delete, no prompt
    python -m scripts.delete_user --email USER_EMAIL --keep-identifiers
    python -m scripts.delete_user --user-id UUID --dry-run            # report references, change nothing
    python -m scripts.delete_user --email test@example.com --hard --yes
    python -m scripts.delete_user --user-id UUID --hard --force --yes # orphans referencing records
"""

from __future__ import annotations

import argparse
import asyncio
import datetime
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import select, text  # noqa: E402

from app.core.database import get_session_factory  # noqa: E402
from app.core.exceptions import AppError  # noqa: E402
from app.modules.identity.application.normalization import normalize_email  # noqa: E402
from app.modules.identity.application.role_service import RoleService  # noqa: E402
from app.modules.identity.domain.enums import AccountStatus  # noqa: E402
from app.modules.identity.domain.models import IdentitySecurityEvent, User  # noqa: E402
from app.modules.identity.infrastructure.repositories import (  # noqa: E402
    SqlAlchemyMfaRepository,
    SqlAlchemyOutboxRepository,
    SqlAlchemyRoleRepository,
    SqlAlchemySecurityLogRepository,
    SqlAlchemySessionRepository,
    SqlAlchemyUserRepository,
)

# Identity's own tables, in an order that satisfies the eleven foreign keys
# pointing at `users`. Everything here is credential material, session
# state or per-user audit that has no meaning without its user, so a hard
# delete takes it along; nothing outside Identity is ever deleted by this
# script.
_IDENTITY_CHILD_TABLES = (
    "login_attempts",
    "password_history",
    "user_recovery_codes",
    "user_mfa_methods",
    "verification_tokens",
    "user_sessions",
    "authentication_identities",
    "identity_security_events",
    "user_roles",
)

# `user_roles.assigned_by` / `revoked_by` point at whoever *made* the
# grant, so rows belonging to other users can reference the one being
# deleted. Those are audit pointers, not ownership — null them rather than
# deleting somebody else's role assignment.
_NULLABLE_ACTOR_COLUMNS = (
    ("user_roles", "assigned_by"),
    ("user_roles", "revoked_by"),
)


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--email", help="Email of the user to delete")
    parser.add_argument("--user-id", help="User id, as an alternative to --email")
    parser.add_argument(
        "--hard",
        action="store_true",
        help="Permanently delete the row instead of soft-deleting it",
    )
    parser.add_argument(
        "--keep-identifiers",
        action="store_true",
        help="Soft delete without tombstoning the email/mobile (they stay readable, and stay taken)",
    )
    parser.add_argument("--force", action="store_true", help="With --hard: proceed even if references exist")
    parser.add_argument("--yes", action="store_true", help="Skip the confirmation prompt")
    parser.add_argument("--dry-run", action="store_true", help="Report what would happen and exit without writing")
    parser.add_argument("--reason", default=None, help="Audit reason, recorded on the security event")
    args = parser.parse_args()

    if not args.email and not args.user_id:
        parser.error("one of --email or --user-id is required")
    if args.keep_identifiers and args.hard:
        parser.error("--keep-identifiers only applies to a soft delete")
    if args.force and not args.hard:
        parser.error("--force only applies to --hard")
    if args.user_id:
        try:
            args.user_id = uuid.UUID(args.user_id)
        except ValueError:
            parser.error(f"--user-id is not a valid UUID: {args.user_id!r}")

    return args


async def _find_user(session, *, email: str | None, user_id: uuid.UUID | None) -> User | None:
    """Deliberately bypasses `SqlAlchemyUserRepository`, which hides
    soft-deleted rows — purging one that was soft-deleted earlier is a
    normal reason to run this script."""
    stmt = (
        select(User).where(User.id == user_id)
        if user_id is not None
        else select(User).where(User.email == normalize_email(email))
    )
    return (await session.execute(stmt)).scalars().first()


_Reference = tuple[str, str, int]


async def _reference_report(session, user_id: uuid.UUID) -> tuple[list[_Reference], list[_Reference]]:
    """Counts every row outside Identity that points at this user.

    Discovered from `information_schema` rather than hardcoded, so a module
    added next month is covered without editing this script. Two buckets:

    - *ownership* — `%user_id`, `patient_id`, `customer_user_id`,
      `owner_user_id`. These are records that belong to the person. Any hit
      blocks a hard delete.
    - *audit* — `created_by`, `updated_by`, `%_by`. These record who acted,
      not whose data it is. Reported, never blocking, because refusing to
      delete a test account because it once approved something would make
      `--hard` unusable.

    One `count(*)` per candidate column. That is a few dozen cheap queries,
    which is fine for an interactive maintenance script and worth it for a
    report you can actually trust.
    """
    candidates = (
        await session.execute(
            text(
                """
                SELECT c.table_name, c.column_name
                FROM information_schema.columns c
                JOIN information_schema.tables t
                  ON t.table_schema = c.table_schema AND t.table_name = c.table_name
                WHERE c.table_schema = 'public'
                  AND t.table_type = 'BASE TABLE'
                  AND c.data_type = 'uuid'
                  AND c.table_name <> 'users'
                  AND NOT (c.table_name = ANY(:identity_tables))
                  AND (
                        c.column_name LIKE '%user_id'
                     OR c.column_name IN ('patient_id', 'customer_user_id', 'owner_user_id')
                     OR c.column_name LIKE '%\\_by'
                  )
                ORDER BY c.table_name, c.column_name
                """
            ),
            {"identity_tables": list(_IDENTITY_CHILD_TABLES)},
        )
    ).all()

    ownership: list[tuple[str, str, int]] = []
    audit: list[tuple[str, str, int]] = []
    for table_name, column_name in candidates:
        count = (
            await session.execute(
                text(f'SELECT count(*) FROM "{table_name}" WHERE "{column_name}" = :user_id'), {"user_id": user_id}
            )
        ).scalar_one()
        if not count:
            continue
        (audit if column_name.endswith("_by") else ownership).append((table_name, column_name, count))

    return ownership, audit


def _confirm(user: User, *, hard: bool, assume_yes: bool) -> bool:
    label = "PERMANENTLY DELETE" if hard else "delete"
    if assume_yes:
        return True
    if not sys.stdin.isatty():
        print(f"Refusing to {label} without confirmation — pass --yes when running non-interactively.")
        return False
    expected = user.email or str(user.id)
    print(f"About to {label} user {user.id} ({user.email}).")
    if hard:
        print("This cannot be undone and leaves no record of the account.")
    typed = input(f"Type {expected!r} to confirm: ").strip()
    if typed != expected:
        print("Confirmation did not match — nothing was changed.")
        return False
    return True


async def _revoke_roles(session, role_service: RoleService, user: User, reason: str) -> list[str]:
    role_repo = SqlAlchemyRoleRepository(session)
    revoked: list[str] = []
    for _assignment, role in await role_repo.list_active_user_roles(user.id):
        try:
            await role_service.revoke_role(user.id, role.code, revoked_by=None, reason=reason)
            revoked.append(role.code)
        except AppError:
            continue
    return revoked


async def soft_delete(session, user: User, *, keep_identifiers: bool, reason: str | None) -> None:
    user_repo = SqlAlchemyUserRepository(session)
    session_repo = SqlAlchemySessionRepository(session)
    security_log = SqlAlchemySecurityLogRepository(session)
    outbox = SqlAlchemyOutboxRepository(session)
    role_service = RoleService(user_repo, SqlAlchemyRoleRepository(session), session_repo, security_log, outbox)

    original_email = user.email
    now = datetime.datetime.now(datetime.UTC)

    revoked_roles = await _revoke_roles(session, role_service, user, reason or "Account deleted")

    await session_repo.revoke_all_for_user(user.id, reason="ACCOUNT_DELETED")

    mfa_repo = SqlAlchemyMfaRepository(session)
    mfa_methods = await mfa_repo.list_enabled_methods(user.id)
    for method in mfa_methods:
        method.enabled = False
        method.disabled_at = now
    await mfa_repo.invalidate_unused_recovery_codes(user.id)

    for identity in await user_repo.list_auth_identities(user.id):
        await user_repo.delete_auth_identity(identity)

    await session.execute(text("DELETE FROM password_history WHERE user_id = :user_id"), {"user_id": user.id})
    await session.execute(
        text(
            "UPDATE verification_tokens SET invalidated_at = now() "
            "WHERE user_id = :user_id AND used_at IS NULL AND invalidated_at IS NULL"
        ),
        {"user_id": user.id},
    )

    user.password_hash = None
    user.account_status = AccountStatus.DELETED.value
    user.deleted_at = now
    user.token_version += 1
    if not keep_identifiers:
        # A tombstone, not NULL: `users_identifier_required` demands one of
        # the two. The partial unique indexes ignore soft-deleted rows, so
        # the real address is free again either way — this only decides
        # whether it stays legible in the database.
        user.email = f"deleted-{user.id}@deleted.invalid"
        user.mobile_number = None
        user.email_verified = False
        user.mobile_verified = False

    await security_log.add_security_event(
        IdentitySecurityEvent(
            user_id=user.id,
            event_type="UserDeleted",
            severity="HIGH",
            details={
                "via": "scripts.delete_user",
                "mode": "SOFT",
                "reason": reason,
                "identifiersRetained": keep_identifiers,
                "rolesRevoked": revoked_roles,
                "mfaMethodsDisabled": [m.method for m in mfa_methods],
            },
        )
    )

    print(f"- soft-deleted user {user.id} ({original_email})")
    print(f"  status: {AccountStatus.DELETED.value}, deleted_at={now.isoformat()}")
    print("  credentials destroyed: password, auth identities, sessions, MFA, recovery codes, password history")
    if revoked_roles:
        print(f"  roles revoked: {', '.join(revoked_roles)}")
    if keep_identifiers:
        print(f"  identifiers kept: {original_email} (still readable; free to reuse, since the index skips deleted)")
    else:
        print(f"  identifiers tombstoned: {original_email} -> {user.email}, mobile cleared")


async def hard_delete(session, user: User) -> None:
    user_id = user.id
    email = user.email

    for table_name, column_name in _NULLABLE_ACTOR_COLUMNS:
        await session.execute(
            text(f'UPDATE "{table_name}" SET "{column_name}" = NULL WHERE "{column_name}" = :user_id'),
            {"user_id": user_id},
        )

    deleted_counts: list[tuple[str, int]] = []
    for table_name in _IDENTITY_CHILD_TABLES:
        result = await session.execute(
            text(f'DELETE FROM "{table_name}" WHERE user_id = :user_id'), {"user_id": user_id}
        )
        if result.rowcount:
            deleted_counts.append((table_name, result.rowcount))

    await session.execute(text("DELETE FROM users WHERE id = :user_id"), {"user_id": user_id})

    print(f"- permanently deleted user {user_id} ({email})")
    for table_name, count in deleted_counts:
        print(f"  {table_name}: {count} row(s)")


async def run(args: argparse.Namespace) -> int:
    session_factory = get_session_factory()

    async with session_factory() as session:
        user = await _find_user(session, email=args.email, user_id=args.user_id)
        if user is None:
            print(f"No user found for {args.user_id or args.email!r}.")
            return 1

        if user.deleted_at is not None and not args.hard:
            print(f"user {user.id} is already soft-deleted (deleted_at={user.deleted_at}). Pass --hard to purge it.")
            return 1

        ownership, audit = await _reference_report(session, user.id)

        print(f"user {user.id} ({user.email}) — status {user.account_status}")
        if ownership:
            print("  records owned by this user:")
            for table_name, column_name, count in ownership:
                print(f"    {table_name}.{column_name}: {count}")
        else:
            print("  records owned by this user: none")
        if audit:
            print("  audit references (who acted, not whose data):")
            for table_name, column_name, count in audit:
                print(f"    {table_name}.{column_name}: {count}")

        if args.dry_run:
            mode = "hard" if args.hard else "soft"
            blocked = args.hard and ownership and not args.force
            outcome = "would be refused (pass --force to override)" if blocked else "would proceed"
            print(f"  dry run — nothing changed. A {mode} delete {outcome}.")
            return 0

        if args.hard and ownership and not args.force:
            print()
            print("Refusing to hard-delete: the records listed above reference this user id and would be orphaned.")
            print("Soft delete instead (drop --hard), or pass --force if you accept orphaning them.")
            return 1

        if not _confirm(user, hard=args.hard, assume_yes=args.yes):
            return 1

        if args.hard:
            await hard_delete(session, user)
        else:
            await soft_delete(session, user, keep_identifiers=args.keep_identifiers, reason=args.reason)

        await session.commit()
        return 0


def main() -> None:
    raise SystemExit(asyncio.run(run(_parse_args())))


if __name__ == "__main__":
    main()
