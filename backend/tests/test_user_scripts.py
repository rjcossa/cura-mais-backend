"""Tests for `scripts.manage_user` and `scripts.delete_user`.

These two scripts are the only paths in the codebase that change a
password without the old one, and the only ones that delete a user at
all — both destructive, both run against production data by an operator
with no UI to double-check them. That is worth covering.

Arguments go through each script's real `_parse_args` (with `sys.argv`
patched) rather than a hand-built `Namespace`, so the CLI surface itself
— mutually exclusive flags, UUID parsing, required arguments — is under
test too, not just the functions behind it.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select, text

from app.modules.identity.domain.models import User
from scripts import delete_user as delete_user_script
from scripts import manage_user as manage_user_script
from tests.conftest import make_user_with_role

LOGIN_URL = "/api/v1/auth/login"


async def _run_manage(monkeypatch, *argv: str) -> int:
    monkeypatch.setattr("sys.argv", ["manage_user", *argv])
    return await manage_user_script.manage(manage_user_script._parse_args())


async def _run_delete(monkeypatch, *argv: str) -> int:
    monkeypatch.setattr("sys.argv", ["delete_user", *argv])
    return await delete_user_script.run(delete_user_script._parse_args())


async def _load(session_factory, user_id: uuid.UUID) -> User:
    """Reads through the ORM rather than the repository, which hides
    soft-deleted rows — half these assertions are about a deleted user."""
    async with session_factory() as session:
        return (await session.execute(select(User).where(User.id == user_id))).scalars().one()


async def _login(client, email: str, password: str):
    return await client.post(LOGIN_URL, json={"email": email, "password": password})


# --- manage_user: passwords --------------------------------------------------


async def test_set_password_authenticates_and_retires_the_old_one(client, session_factory, monkeypatch):
    email = "script-pw@example.com"
    await make_user_with_role(session_factory, "PATIENT", email=email)

    assert await _run_manage(monkeypatch, "--email", email, "--set-password", "FirstPass123!") == 0
    first = await _login(client, email, "FirstPass123!")
    assert first.status_code == 200, first.text

    assert await _run_manage(monkeypatch, "--email", email, "--set-password", "SecondPass456!") == 0
    assert (await _login(client, email, "SecondPass456!")).status_code == 200
    stale = await _login(client, email, "FirstPass123!")
    assert stale.status_code == 401
    assert stale.json()["error"]["code"] == "INVALID_CREDENTIALS"


async def test_set_password_revokes_existing_sessions(client, session_factory, monkeypatch):
    email = "script-pw-sessions@example.com"
    user_id = await make_user_with_role(session_factory, "PATIENT", email=email)
    await _run_manage(monkeypatch, "--email", email, "--set-password", "FirstPass123!")

    logged_in = await _login(client, email, "FirstPass123!")
    assert logged_in.status_code == 200
    before = await _load(session_factory, user_id)

    await _run_manage(monkeypatch, "--email", email, "--set-password", "SecondPass456!")

    after = await _load(session_factory, user_id)
    # The token_version bump is what makes already-issued access tokens
    # stop verifying; session revocation handles the refresh side.
    assert after.token_version > before.token_version
    async with session_factory() as session:
        live = (
            await session.execute(
                text("SELECT count(*) FROM user_sessions WHERE user_id = :u AND revoked_at IS NULL"),
                {"u": user_id},
            )
        ).scalar_one()
    assert live == 0


async def test_weak_password_is_refused_and_changes_nothing(client, session_factory, monkeypatch):
    email = "script-pw-weak@example.com"
    await make_user_with_role(session_factory, "PATIENT", email=email)
    await _run_manage(monkeypatch, "--email", email, "--set-password", "GoodPass123!")

    assert await _run_manage(monkeypatch, "--email", email, "--set-password", "abc") == 1
    assert (await _login(client, email, "GoodPass123!")).status_code == 200


async def test_password_history_still_applies_to_an_administrative_reset(session_factory, monkeypatch):
    email = "script-pw-history@example.com"
    await make_user_with_role(session_factory, "PATIENT", email=email)
    await _run_manage(monkeypatch, "--email", email, "--set-password", "FirstPass123!")
    await _run_manage(monkeypatch, "--email", email, "--set-password", "SecondPass456!")

    assert await _run_manage(monkeypatch, "--email", email, "--set-password", "FirstPass123!") == 1


# --- manage_user: identifiers, status, roles ---------------------------------


async def test_set_email_rejects_an_address_another_user_holds(session_factory, monkeypatch):
    await make_user_with_role(session_factory, "PATIENT", email="script-taken@example.com")
    email = "script-mover@example.com"
    user_id = await make_user_with_role(session_factory, "PATIENT", email=email)

    assert await _run_manage(monkeypatch, "--email", email, "--set-email", "script-taken@example.com") == 1
    assert (await _load(session_factory, user_id)).email == email


async def test_set_email_marks_verified_unless_told_otherwise(session_factory, monkeypatch):
    email = "script-email@example.com"
    user_id = await make_user_with_role(session_factory, "PATIENT", email=email)

    assert await _run_manage(monkeypatch, "--email", email, "--set-email", "script-new@example.com") == 0
    moved = await _load(session_factory, user_id)
    assert moved.email == "script-new@example.com"
    assert moved.email_verified is True

    assert (
        await _run_manage(
            monkeypatch,
            "--email",
            "script-new@example.com",
            "--set-email",
            "script-third@example.com",
            "--no-email-verified",
        )
        == 0
    )
    assert (await _load(session_factory, user_id)).email_verified is False


async def test_clear_mobile_is_refused_when_it_is_the_only_identifier(session_factory, monkeypatch):
    user_id = await make_user_with_role(session_factory, "PATIENT", email="script-only-mobile@example.com")
    async with session_factory() as session:
        user = (await session.execute(select(User).where(User.id == user_id))).scalars().one()
        user.email = None
        await session.commit()

    # `users_identifier_required` would reject the row; the script has to
    # catch it before the constraint does.
    assert await _run_manage(monkeypatch, "--user-id", str(user_id), "--clear-mobile") == 1
    assert (await _load(session_factory, user_id)).mobile_number is not None


async def test_status_suspended_blocks_login_and_active_restores_it(client, session_factory, monkeypatch):
    email = "script-status@example.com"
    await make_user_with_role(session_factory, "PATIENT", email=email)
    await _run_manage(monkeypatch, "--email", email, "--set-password", "StatusPass123!")

    assert await _run_manage(monkeypatch, "--email", email, "--status", "SUSPENDED", "--reason", "Test") == 0
    suspended = await _login(client, email, "StatusPass123!")
    assert suspended.status_code != 200
    assert suspended.json()["error"]["code"] == "ACCOUNT_SUSPENDED"

    assert await _run_manage(monkeypatch, "--email", email, "--status", "ACTIVE") == 0
    assert (await _login(client, email, "StatusPass123!")).status_code == 200


async def test_add_and_remove_role(session_factory, monkeypatch):
    email = "script-roles@example.com"
    user_id = await make_user_with_role(session_factory, "PATIENT", email=email)

    assert await _run_manage(monkeypatch, "--email", email, "--add-role", "BACK_OFFICE_REVIEWER") == 0
    async with session_factory() as session:
        active = (
            await session.execute(
                text("SELECT count(*) FROM user_roles WHERE user_id = :u AND active IS TRUE"), {"u": user_id}
            )
        ).scalar_one()
    assert active == 2

    assert await _run_manage(monkeypatch, "--email", email, "--remove-role", "BACK_OFFICE_REVIEWER") == 0
    async with session_factory() as session:
        active = (
            await session.execute(
                text("SELECT count(*) FROM user_roles WHERE user_id = :u AND active IS TRUE"), {"u": user_id}
            )
        ).scalar_one()
    assert active == 1


async def test_role_can_be_removed_and_added_back(session_factory, monkeypatch):
    """The script path for the grant -> revoke -> grant bug: revoking keeps
    the row, so re-granting used to hit `ux_user_role` and blow up. Covered
    here as well as in `test_roles.py` because `--add-role`/`--remove-role`
    reach `RoleService` without going through the admin API."""
    email = "script-role-cycle@example.com"
    user_id = await make_user_with_role(session_factory, "PATIENT", email=email)

    for _ in range(2):
        assert await _run_manage(monkeypatch, "--email", email, "--add-role", "BACK_OFFICE_REVIEWER") == 0
        assert await _run_manage(monkeypatch, "--email", email, "--remove-role", "BACK_OFFICE_REVIEWER") == 0

    assert await _run_manage(monkeypatch, "--email", email, "--add-role", "BACK_OFFICE_REVIEWER") == 0
    async with session_factory() as session:
        live = (
            await session.execute(
                text("SELECT count(*) FROM user_roles WHERE user_id = :u AND active IS TRUE"), {"u": user_id}
            )
        ).scalar_one()
        historical = (
            await session.execute(
                text("SELECT count(*) FROM user_roles WHERE user_id = :u AND active IS FALSE"), {"u": user_id}
            )
        ).scalar_one()
    assert live == 2  # PATIENT + the re-granted role
    assert historical == 2  # both revocations kept on record


async def test_changes_are_all_or_nothing(session_factory, monkeypatch):
    """A later failure must not leave an earlier change committed — every
    action in one invocation shares one transaction."""
    email = "script-atomic@example.com"
    user_id = await make_user_with_role(session_factory, "PATIENT", email=email)

    # The email change is applied first, then the role grant fails.
    assert (
        await _run_manage(
            monkeypatch,
            "--email",
            email,
            "--set-email",
            "script-atomic-new@example.com",
            "--add-role",
            "NOT_A_REAL_ROLE",
        )
        == 1
    )
    assert (await _load(session_factory, user_id)).email == email


async def test_mutually_exclusive_flags_are_rejected(monkeypatch):
    monkeypatch.setattr(
        "sys.argv", ["manage_user", "--email", "a@example.com", "--set-mobile", "+258840000000", "--clear-mobile"]
    )
    with pytest.raises(SystemExit):
        manage_user_script._parse_args()


# --- delete_user: soft ---------------------------------------------------------


async def test_soft_delete_destroys_every_way_back_in(client, session_factory, monkeypatch):
    email = "script-soft@example.com"
    user_id = await make_user_with_role(session_factory, "PATIENT", email=email)
    await _run_manage(monkeypatch, "--email", email, "--set-password", "SoftPass123!")
    assert (await _login(client, email, "SoftPass123!")).status_code == 200

    assert await _run_delete(monkeypatch, "--email", email, "--yes") == 0

    deleted = await _load(session_factory, user_id)
    assert deleted.account_status == "DELETED"
    assert deleted.deleted_at is not None
    assert deleted.password_hash is None
    assert deleted.email == f"deleted-{user_id}@deleted.invalid"
    assert deleted.mobile_number is None

    assert (await _login(client, email, "SoftPass123!")).status_code == 401

    async with session_factory() as session:
        identities = (
            await session.execute(
                text("SELECT count(*) FROM authentication_identities WHERE user_id = :u"), {"u": user_id}
            )
        ).scalar_one()
        history = (
            await session.execute(text("SELECT count(*) FROM password_history WHERE user_id = :u"), {"u": user_id})
        ).scalar_one()
        active_roles = (
            await session.execute(
                text("SELECT count(*) FROM user_roles WHERE user_id = :u AND active IS TRUE"), {"u": user_id}
            )
        ).scalar_one()
    assert (identities, history, active_roles) == (0, 0, 0)


async def test_soft_delete_frees_the_email_for_reuse(session_factory, monkeypatch):
    """`ux_users_email` is partial (`WHERE deleted_at IS NULL`), so the
    address becomes available again the moment the row is soft-deleted —
    the tombstone exists to satisfy `users_identifier_required`, not to
    keep the address reserved."""
    email = "script-reuse@example.com"
    await make_user_with_role(session_factory, "PATIENT", email=email)
    await _run_delete(monkeypatch, "--email", email, "--yes")

    reused_id = await make_user_with_role(session_factory, "PATIENT", email=email)
    assert (await _load(session_factory, reused_id)).email == email


async def test_soft_delete_can_keep_identifiers_readable(session_factory, monkeypatch):
    email = "script-keep@example.com"
    user_id = await make_user_with_role(session_factory, "PATIENT", email=email)

    assert await _run_delete(monkeypatch, "--email", email, "--yes", "--keep-identifiers") == 0
    kept = await _load(session_factory, user_id)
    assert kept.email == email
    assert kept.account_status == "DELETED"
    assert kept.password_hash is None


async def test_managing_a_soft_deleted_user_is_refused(session_factory, monkeypatch):
    email = "script-frozen@example.com"
    user_id = await make_user_with_role(session_factory, "PATIENT", email=email)
    await _run_delete(monkeypatch, "--email", email, "--yes")

    assert await _run_manage(monkeypatch, "--user-id", str(user_id), "--include-deleted", "--status", "ACTIVE") == 1
    assert (await _load(session_factory, user_id)).account_status == "DELETED"


async def test_soft_deleting_twice_is_refused(session_factory, monkeypatch):
    email = "script-twice@example.com"
    await make_user_with_role(session_factory, "PATIENT", email=email)
    assert await _run_delete(monkeypatch, "--email", email, "--yes") == 0
    assert await _run_delete(monkeypatch, "--email", email, "--yes") == 1


async def test_dry_run_changes_nothing(session_factory, monkeypatch):
    email = "script-dry@example.com"
    user_id = await make_user_with_role(session_factory, "PATIENT", email=email)

    assert await _run_delete(monkeypatch, "--email", email, "--dry-run") == 0
    untouched = await _load(session_factory, user_id)
    assert untouched.deleted_at is None
    assert untouched.account_status == "ACTIVE"


# --- delete_user: hard ---------------------------------------------------------


async def test_hard_delete_removes_the_row_and_its_identity_children(session_factory, monkeypatch):
    email = "script-hard@example.com"
    user_id = await make_user_with_role(session_factory, "PATIENT", email=email)
    await _run_manage(monkeypatch, "--email", email, "--set-password", "HardPass123!")

    assert await _run_delete(monkeypatch, "--email", email, "--hard", "--yes") == 0

    async with session_factory() as session:
        assert (await session.execute(select(User).where(User.id == user_id))).scalars().first() is None
        for table in ("user_roles", "password_history", "identity_security_events", "authentication_identities"):
            remaining = (
                await session.execute(text(f"SELECT count(*) FROM {table} WHERE user_id = :u"), {"u": user_id})
            ).scalar_one()
            assert remaining == 0, table


async def test_hard_delete_can_purge_an_already_soft_deleted_user(session_factory, monkeypatch):
    email = "script-purge@example.com"
    user_id = await make_user_with_role(session_factory, "PATIENT", email=email)
    await _run_delete(monkeypatch, "--email", email, "--yes")

    assert await _run_delete(monkeypatch, "--user-id", str(user_id), "--hard", "--yes") == 0
    async with session_factory() as session:
        assert (await session.execute(select(User).where(User.id == user_id))).scalars().first() is None


async def test_hard_delete_refuses_when_the_user_owns_records(session_factory, monkeypatch):
    """A provider row is a plain `user_id` UUID with no foreign key, so the
    database would happily let the user row go and leave it dangling. The
    reference scan is the only thing standing in the way."""
    from tests.conftest import make_provider

    user_id = await make_user_with_role(session_factory, "DOCTOR", email="script-owner@example.com")
    await make_provider(session_factory, user_id)

    assert await _run_delete(monkeypatch, "--user-id", str(user_id), "--hard", "--yes") == 1
    async with session_factory() as session:
        assert (await session.execute(select(User).where(User.id == user_id))).scalars().first() is not None

    assert await _run_delete(monkeypatch, "--user-id", str(user_id), "--hard", "--force", "--yes") == 0
    async with session_factory() as session:
        assert (await session.execute(select(User).where(User.id == user_id))).scalars().first() is None
        orphan = (
            await session.execute(text("SELECT count(*) FROM providers WHERE user_id = :u"), {"u": user_id})
        ).scalar_one()
    # --force does exactly what it says: the provider row is still there,
    # now pointing at a user that no longer exists.
    assert orphan == 1


async def test_soft_delete_is_the_default_for_a_user_who_owns_records(session_factory, monkeypatch):
    from tests.conftest import make_provider

    user_id = await make_user_with_role(session_factory, "DOCTOR", email="script-soft-owner@example.com")
    await make_provider(session_factory, user_id)

    assert await _run_delete(monkeypatch, "--user-id", str(user_id), "--yes") == 0
    soft_deleted = await _load(session_factory, user_id)
    assert soft_deleted.account_status == "DELETED"
    async with session_factory() as session:
        still_resolvable = (
            await session.execute(text("SELECT count(*) FROM providers WHERE user_id = :u"), {"u": user_id})
        ).scalar_one()
    assert still_resolvable == 1
