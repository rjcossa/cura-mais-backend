#!/usr/bin/env python
"""Changes an existing user's details directly against the database —
the counterpart to `scripts/create_user.py`, which only ever creates.

Everything here has a legitimate self-serve or admin-API path for normal
operation, and you should prefer those: `PATCH /api/v1/users/me`,
`POST /api/v1/auth/password/change`, the email/mobile change flows, and
`POST /api/v1/admin/users/{id}/suspend|activate`. This script exists for
the cases those paths cannot serve:

- The account's owner has lost both their password *and* access to the
  email that would receive a reset token. `change_password` needs the old
  password; `reset_password` needs a token sent to that email. Neither is
  usable, and until now nothing else was.
- A dev/test account needs an email or mobile changed without running the
  two-step verification flow.
- The first admin account is locked out, so there is no admin session
  available to call the admin API with.

Every action reuses the same application services the API uses, so the
account lands in the state a real admin action would leave it in —
including the `token_version` bump that invalidates existing access
tokens, session revocation, security-log entries and outbox events. The
one exception is documented at its call site (`--status DEACTIVATED`).

Actions compose: several flags in one invocation run in one transaction,
so either all of them land or none do.

Usage:
    python -m scripts.manage_user --email USER_EMAIL                      # show current state
    python -m scripts.manage_user --email USER_EMAIL --set-password 'NewPass123!'
    python -m scripts.manage_user --email USER_EMAIL --generate-password
    python -m scripts.manage_user --email USER_EMAIL --set-email new@example.com
    python -m scripts.manage_user --email USER_EMAIL --set-mobile +258840000000
    python -m scripts.manage_user --email USER_EMAIL --status SUSPENDED --reason "Fraud review"
    python -m scripts.manage_user --email USER_EMAIL --status ACTIVE
    python -m scripts.manage_user --email USER_EMAIL --unlock --revoke-sessions
    python -m scripts.manage_user --email USER_EMAIL --reset-mfa
    python -m scripts.manage_user --email USER_EMAIL --add-role BACK_OFFICE_REVIEWER
    python -m scripts.manage_user --email USER_EMAIL --remove-role BACK_OFFICE_REVIEWER
    python -m scripts.manage_user --user-id UUID --show --include-deleted
"""

from __future__ import annotations

import argparse
import asyncio
import datetime
import secrets
import string
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import select  # noqa: E402

from app.core.config import get_settings  # noqa: E402
from app.core.database import get_session_factory  # noqa: E402
from app.core.exceptions import AppError  # noqa: E402
from app.modules.identity.application.normalization import (  # noqa: E402
    normalize_email,
    try_normalize_mobile_number,
)
from app.modules.identity.application.password_service import PasswordService  # noqa: E402
from app.modules.identity.application.role_service import RoleService  # noqa: E402
from app.modules.identity.domain.enums import AccountStatus, RoleCode  # noqa: E402
from app.modules.identity.domain.events import IdentityEvent  # noqa: E402
from app.modules.identity.domain.models import IdentitySecurityEvent, User  # noqa: E402
from app.modules.identity.infrastructure.repositories import (  # noqa: E402
    SqlAlchemyMfaRepository,
    SqlAlchemyOutboxRepository,
    SqlAlchemyRoleRepository,
    SqlAlchemySecurityLogRepository,
    SqlAlchemySessionRepository,
    SqlAlchemyUserRepository,
    SqlAlchemyVerificationRepository,
)

# LOCKED is deliberately absent: it is the automatic anti-brute-force state
# the login flow sets and clears by itself, and forcing it by hand would be
# undone by the next successful login. Use `--unlock` to clear it.
_SETTABLE_STATUSES = (
    AccountStatus.ACTIVE.value,
    AccountStatus.SUSPENDED.value,
    AccountStatus.DEACTIVATED.value,
)


def _generate_password(length: int = 20) -> str:
    """Same generator `scripts.create_user` uses, same guarantees."""
    alphabet = string.ascii_letters + string.digits + "!@#$%^&*-_"
    while True:
        candidate = "".join(secrets.choice(alphabet) for _ in range(length))
        if (
            any(c.islower() for c in candidate)
            and any(c.isupper() for c in candidate)
            and any(c.isdigit() for c in candidate)
        ):
            return candidate


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)

    who = parser.add_argument_group("selecting the user")
    who.add_argument("--email", help="Current email of the user to manage")
    who.add_argument("--user-id", help="User id, as an alternative to --email")
    who.add_argument(
        "--include-deleted",
        action="store_true",
        help="Also match soft-deleted users (the repositories hide them by default)",
    )

    what = parser.add_argument_group("changes (compose freely; all applied in one transaction)")
    what.add_argument("--set-password", metavar="PASSWORD", help="Set a new password (policy and history still apply)")
    what.add_argument(
        "--generate-password",
        action="store_true",
        help="Generate a password, apply it, and print it once",
    )
    what.add_argument("--set-email", metavar="EMAIL", help="Replace the email address")
    what.add_argument("--set-mobile", metavar="MOBILE", help="Replace the mobile number, e.g. +258840000000")
    what.add_argument("--clear-mobile", action="store_true", help="Remove the mobile number")
    what.add_argument(
        "--email-verified",
        dest="email_verified",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="Force the email-verified flag (--set-email marks it verified unless you pass --no-email-verified)",
    )
    what.add_argument(
        "--mobile-verified",
        dest="mobile_verified",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="Force the mobile-verified flag",
    )
    what.add_argument("--set-language", metavar="LANG", help="Preferred language, e.g. pt-MZ")
    what.add_argument("--set-timezone", metavar="TZ", help="Timezone, e.g. Africa/Maputo")
    what.add_argument("--status", choices=_SETTABLE_STATUSES, help="Set the account status")
    what.add_argument("--unlock", action="store_true", help="Clear failed login attempts and any lockout")
    what.add_argument("--revoke-sessions", action="store_true", help="Revoke every session and invalidate tokens")
    what.add_argument(
        "--reset-mfa",
        action="store_true",
        help="Disable every MFA method and invalidate unused recovery codes (for a locked-out user)",
    )
    what.add_argument("--add-role", metavar="ROLE", help="Grant a role (same call as scripts.assign_role)")
    what.add_argument("--remove-role", metavar="ROLE", help="Revoke a role")

    other = parser.add_argument_group("other")
    other.add_argument("--reason", default=None, help="Audit reason, recorded on status changes and role grants")
    other.add_argument("--no-notify", action="store_true", help="Skip the user-facing password-change notification")
    other.add_argument("--show", action="store_true", help="Print the user's state (implied when no change is given)")
    other.add_argument("--list-roles", action="store_true", help="List valid role codes and exit")

    args = parser.parse_args()

    if args.list_roles:
        return args
    if not args.email and not args.user_id:
        parser.error("one of --email or --user-id is required (or pass --list-roles)")
    if args.set_password and args.generate_password:
        parser.error("--set-password and --generate-password are mutually exclusive")
    if args.set_mobile and args.clear_mobile:
        parser.error("--set-mobile and --clear-mobile are mutually exclusive")
    if args.user_id:
        try:
            args.user_id = uuid.UUID(args.user_id)
        except ValueError:
            parser.error(f"--user-id is not a valid UUID: {args.user_id!r}")

    return args


def _has_changes(args: argparse.Namespace) -> bool:
    return any(
        (
            args.set_password,
            args.generate_password,
            args.set_email,
            args.set_mobile,
            args.clear_mobile,
            args.email_verified is not None,
            args.mobile_verified is not None,
            args.set_language,
            args.set_timezone,
            args.status,
            args.unlock,
            args.revoke_sessions,
            args.reset_mfa,
            args.add_role,
            args.remove_role,
        )
    )


async def _find_user(session, *, email: str | None, user_id: uuid.UUID | None, include_deleted: bool) -> User | None:
    """Loads the user, optionally including soft-deleted rows.

    `SqlAlchemyUserRepository` filters `deleted_at IS NULL` on every lookup,
    which is right for the application — a soft-deleted user is gone as far
    as it is concerned — but leaves an operator unable to inspect one. So
    `--include-deleted` queries directly instead of through the repository.
    """
    if not include_deleted:
        repo = SqlAlchemyUserRepository(session)
        if user_id is not None:
            return await repo.get_by_id(user_id)
        return await repo.get_by_email(normalize_email(email))

    stmt = (
        select(User).where(User.id == user_id)
        if user_id is not None
        else select(User).where(User.email == normalize_email(email))
    )
    return (await session.execute(stmt)).scalars().first()


async def _print_user(session, user: User) -> None:
    role_repo = SqlAlchemyRoleRepository(session)
    roles = [role.code for _assignment, role in await role_repo.list_active_user_roles(user.id)]
    mfa = await SqlAlchemyMfaRepository(session).list_enabled_methods(user.id)

    print(f"user {user.id}")
    print(f"  email:          {user.email}  (verified={user.email_verified})")
    print(f"  mobile:         {user.mobile_number}  (verified={user.mobile_verified})")
    print(f"  status:         {user.account_status}")
    print(f"  roles:          {', '.join(roles) if roles else '(none)'}")
    print(f"  mfa:            {', '.join(m.method for m in mfa) if mfa else '(none enabled)'}")
    print(f"  language/tz:    {user.preferred_language} / {user.timezone}")
    print(f"  failed logins:  {user.failed_login_attempts}  locked_until={user.locked_until}")
    print(f"  token_version:  {user.token_version}")
    print(f"  password set:   {bool(user.password_hash)}  changed_at={user.password_changed_at}")
    print(f"  last login:     {user.last_login_at}")
    print(f"  created/deleted:{user.created_at} / {user.deleted_at}")


async def manage(args: argparse.Namespace) -> int:
    settings = get_settings()
    session_factory = get_session_factory()

    async with session_factory() as session:
        user = await _find_user(session, email=args.email, user_id=args.user_id, include_deleted=args.include_deleted)
        if user is None:
            target = args.user_id or args.email
            hint = "" if args.include_deleted else " (pass --include-deleted to match soft-deleted users)"
            print(f"No user found for {target!r}{hint}.")
            return 1

        if not _has_changes(args):
            await _print_user(session, user)
            return 0

        if user.deleted_at is not None:
            print(
                f"user {user.id} is soft-deleted — refusing to change it. "
                "Deleting is meant to be final; recreate the account instead."
            )
            return 1

        user_repo = SqlAlchemyUserRepository(session)
        role_repo = SqlAlchemyRoleRepository(session)
        session_repo = SqlAlchemySessionRepository(session)
        security_log = SqlAlchemySecurityLogRepository(session)
        outbox = SqlAlchemyOutboxRepository(session)
        role_service = RoleService(user_repo, role_repo, session_repo, security_log, outbox)
        applied: list[str] = []
        generated_password: str | None = None

        # --- identifiers -------------------------------------------------
        if args.set_email:
            new_email = normalize_email(args.set_email)
            existing = await user_repo.get_by_email(new_email)
            if existing is not None and existing.id != user.id:
                print(f"EMAIL_ALREADY_IN_USE: {new_email!r} belongs to user {existing.id}.")
                return 1
            old_email = user.email
            user.email = new_email
            # An operator setting an address by hand is asserting it is
            # theirs — the verification flow exists to establish exactly
            # that, and there is no way to run it from here. Pass
            # --no-email-verified to leave it unverified instead.
            user.email_verified = True if args.email_verified is None else args.email_verified
            await security_log.add_security_event(
                IdentitySecurityEvent(
                    user_id=user.id,
                    event_type="UserEmailChanged",
                    severity="MEDIUM",
                    details={"oldEmail": old_email, "newEmail": new_email, "via": "scripts.manage_user"},
                )
            )
            await outbox.enqueue(IdentityEvent.USER_EMAIL_CHANGED, {"userId": str(user.id)}, aggregate_id=user.id)
            applied.append(f"email {old_email} -> {new_email} (verified={user.email_verified})")

        if args.set_mobile:
            normalized_mobile, mobile_error = try_normalize_mobile_number(args.set_mobile)
            if mobile_error is not None:
                print(f"Invalid mobile number: {mobile_error.message}")
                return 1
            existing = await user_repo.get_by_mobile(normalized_mobile)
            if existing is not None and existing.id != user.id:
                print(f"MOBILE_ALREADY_IN_USE: {normalized_mobile!r} belongs to user {existing.id}.")
                return 1
            old_mobile = user.mobile_number
            user.mobile_number = normalized_mobile
            user.mobile_verified = True if args.mobile_verified is None else args.mobile_verified
            await security_log.add_security_event(
                IdentitySecurityEvent(
                    user_id=user.id,
                    event_type="UserMobileChanged",
                    severity="MEDIUM",
                    details={"oldMobile": old_mobile, "newMobile": normalized_mobile, "via": "scripts.manage_user"},
                )
            )
            await outbox.enqueue(IdentityEvent.USER_MOBILE_CHANGED, {"userId": str(user.id)}, aggregate_id=user.id)
            applied.append(f"mobile {old_mobile} -> {normalized_mobile} (verified={user.mobile_verified})")

        if args.clear_mobile:
            # `users_identifier_required` — a user must keep at least one of
            # email/mobile, or the row won't commit.
            if not user.email:
                print("Cannot clear the mobile number: this user has no email, and one identifier is required.")
                return 1
            applied.append(f"mobile {user.mobile_number} -> (none)")
            user.mobile_number = None
            user.mobile_verified = False

        if args.email_verified is not None and not args.set_email:
            user.email_verified = args.email_verified
            applied.append(f"email_verified -> {args.email_verified}")
        if args.mobile_verified is not None and not args.set_mobile:
            user.mobile_verified = args.mobile_verified
            applied.append(f"mobile_verified -> {args.mobile_verified}")

        # --- profile -----------------------------------------------------
        if args.set_language:
            user.preferred_language = args.set_language
            applied.append(f"preferred_language -> {args.set_language}")
        if args.set_timezone:
            user.timezone = args.set_timezone
            applied.append(f"timezone -> {args.set_timezone}")

        # --- password ----------------------------------------------------
        if args.set_password or args.generate_password:
            new_password = args.set_password or _generate_password()
            generated_password = new_password if args.generate_password else None
            password_service = PasswordService(
                settings,
                user_repo,
                session_repo,
                SqlAlchemyVerificationRepository(session),
                security_log,
                outbox,
            )
            try:
                await password_service.admin_set_password(
                    user,
                    new_password,
                    reason=args.reason or "Set via scripts.manage_user",
                    notify=not args.no_notify,
                )
            except AppError as exc:
                print(f"{exc.code}: {exc.message}")
                for field in getattr(exc, "fields", None) or []:
                    print(f"  - {getattr(field, 'message', field)}")
                await session.rollback()
                return 1
            applied.append("password set (all sessions revoked, existing tokens invalidated)")

        # --- account status ----------------------------------------------
        if args.status:
            try:
                if args.status == AccountStatus.SUSPENDED.value:
                    await role_service.suspend_user(
                        user.id, reason=args.reason or "Suspended via scripts.manage_user", suspended_by=None
                    )
                elif args.status == AccountStatus.ACTIVE.value:
                    await role_service.activate_user(user.id, activated_by=None)
                else:
                    # DEACTIVATED has no admin service method: `UserService.
                    # deactivate_account` is the user's own action and
                    # demands their current password, which an operator
                    # does not have. This mirrors that method exactly,
                    # minus the re-authentication it cannot perform.
                    user.account_status = AccountStatus.DEACTIVATED.value
                    await role_service.revoke_all_sessions(user.id, reason="ACCOUNT_DEACTIVATED")
                    await security_log.add_security_event(
                        IdentitySecurityEvent(
                            user_id=user.id,
                            event_type="UserDeactivated",
                            severity="HIGH",
                            details={"via": "scripts.manage_user", "reason": args.reason},
                        )
                    )
                    await outbox.enqueue(IdentityEvent.USER_DEACTIVATED, {"userId": str(user.id)}, aggregate_id=user.id)
            except AppError as exc:
                print(f"{exc.code}: {exc.message}")
                await session.rollback()
                return 1
            applied.append(f"status -> {args.status}")

        if args.unlock:
            user.failed_login_attempts = 0
            user.locked_until = None
            if user.account_status == AccountStatus.LOCKED.value:
                user.account_status = AccountStatus.ACTIVE.value
                applied.append("status LOCKED -> ACTIVE")
            applied.append("failed login attempts cleared")

        if args.revoke_sessions:
            await role_service.revoke_all_sessions(user.id, reason="REVOKED_VIA_SCRIPT")
            await security_log.add_security_event(
                IdentitySecurityEvent(
                    user_id=user.id,
                    event_type="AllUserSessionsRevoked",
                    severity="MEDIUM",
                    details={"via": "scripts.manage_user"},
                )
            )
            applied.append("all sessions revoked")

        # --- MFA -----------------------------------------------------------
        if args.reset_mfa:
            mfa_repo = SqlAlchemyMfaRepository(session)
            methods = await mfa_repo.list_enabled_methods(user.id)
            now = datetime.datetime.now(datetime.UTC)
            for method in methods:
                method.enabled = False
                method.disabled_at = now
            await mfa_repo.invalidate_unused_recovery_codes(user.id)
            await security_log.add_security_event(
                IdentitySecurityEvent(
                    user_id=user.id,
                    event_type="MfaDisabled",
                    severity="HIGH",
                    details={"via": "scripts.manage_user", "methods": [m.method for m in methods]},
                )
            )
            await outbox.enqueue(
                IdentityEvent.MFA_DISABLED,
                {"userId": str(user.id), "administrativeReset": True},
                aggregate_id=user.id,
            )
            applied.append(f"MFA reset ({len(methods)} method(s) disabled, unused recovery codes invalidated)")
            if user.account_status == AccountStatus.ACTIVE.value:
                print("  ! this account may require MFA — it will have to enrol again on next login")

        # --- roles ---------------------------------------------------------
        for role_code, action in ((args.add_role, "add"), (args.remove_role, "remove")):
            if not role_code:
                continue
            try:
                if action == "add":
                    await role_service.assign_role(
                        user.id, role_code, assigned_by=None, reason=args.reason or "Granted via scripts.manage_user"
                    )
                else:
                    await role_service.revoke_role(
                        user.id, role_code, revoked_by=None, reason=args.reason or "Revoked via scripts.manage_user"
                    )
            except AppError as exc:
                print(f"{exc.code}: {exc.message}")
                await session.rollback()
                return 1
            applied.append(f"role {action}: {role_code}")

        await session.commit()

        print(f"user {user.id} ({user.email}) updated:")
        for line in applied:
            print(f"  - {line}")
        if generated_password:
            print(f"  password (generated — save this, it won't be shown again): {generated_password}")
        if args.show:
            print()
            await _print_user(session, user)
        return 0


def main() -> None:
    args = _parse_args()

    if args.list_roles:
        for role in RoleCode:
            print(role.value)
        return

    raise SystemExit(asyncio.run(manage(args)))


if __name__ == "__main__":
    main()
