"""Shared template-ownership authorisation checks, used by every route
file that mutates or reads content nested under a template (versions,
sections, questions, rules, approvals) — not just `template_routes.py`
itself, since editing a section belonging to *your* provider-owned
template requires exactly the same "platform staff, or the owning
provider" check as editing the template's own metadata.
"""

from __future__ import annotations

from app.core.exceptions import PermissionDeniedError
from app.modules.identity.domain.enums import PermissionCode
from app.modules.screening_definitions.api.deps import CurrentAuth, DbSession, get_providers_adapter
from app.modules.screening_definitions.domain.enums import OwnerType
from app.modules.screening_definitions.domain.models import ScreeningTemplate


async def _owns_provider_template(auth: CurrentAuth, db: DbSession, template: ScreeningTemplate) -> bool:
    if template.owner_type != OwnerType.PROVIDER.value:
        return False
    provider = await get_providers_adapter(db).get_provider_by_user_id(auth.user.id)
    return provider is not None and provider.id == template.owner_provider_id


async def require_template_read_access(auth: CurrentAuth, db: DbSession, template: ScreeningTemplate) -> None:
    if (
        PermissionCode.SCREENING_TEMPLATE_REVIEW.value in auth.claims.permissions
        or PermissionCode.SCREENING_TEMPLATE_CREATE_PLATFORM.value in auth.claims.permissions
    ):
        return
    if PermissionCode.SCREENING_TEMPLATE_READ_SELF.value in auth.claims.permissions and await _owns_provider_template(
        auth, db, template
    ):
        return
    raise PermissionDeniedError()


async def require_template_write_access(auth: CurrentAuth, db: DbSession, template: ScreeningTemplate) -> None:
    if PermissionCode.SCREENING_TEMPLATE_UPDATE_PLATFORM.value in auth.claims.permissions:
        return
    if PermissionCode.SCREENING_TEMPLATE_UPDATE_SELF.value in auth.claims.permissions and await _owns_provider_template(
        auth, db, template
    ):
        return
    raise PermissionDeniedError()


async def require_template_submit_access(auth: CurrentAuth, db: DbSession, template: ScreeningTemplate) -> None:
    if PermissionCode.SCREENING_TEMPLATE_UPDATE_PLATFORM.value in auth.claims.permissions:
        return
    if PermissionCode.SCREENING_TEMPLATE_SUBMIT_SELF.value in auth.claims.permissions and await _owns_provider_template(
        auth, db, template
    ):
        return
    raise PermissionDeniedError()


def require_review_permission(auth: CurrentAuth) -> None:
    if PermissionCode.SCREENING_TEMPLATE_REVIEW.value not in auth.claims.permissions:
        raise PermissionDeniedError()


def require_approve_permission(auth: CurrentAuth) -> None:
    if PermissionCode.SCREENING_TEMPLATE_APPROVE.value not in auth.claims.permissions:
        raise PermissionDeniedError()


def require_publish_permission(auth: CurrentAuth) -> None:
    if PermissionCode.SCREENING_TEMPLATE_PUBLISH.value not in auth.claims.permissions:
        raise PermissionDeniedError()


def require_retire_permission(auth: CurrentAuth) -> None:
    if PermissionCode.SCREENING_TEMPLATE_RETIRE.value not in auth.claims.permissions:
        raise PermissionDeniedError()
