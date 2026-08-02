"""Nutrition module's outbox dispatcher. Thin wrapper around the shared
`OutboxDispatcher` (`app/core/outbox.py`), same shape as every other
module's, and the same delivery pattern as
`app.modules.appointments.application.outbox_dispatcher`.

Until 2026-08-01 `_deliver` was `return None`: rows were marked
`PROCESSED` with nothing sent, so **no patient was ever told their
engagement had started, been paused or terminated, that a goal was
activated or achieved, or that their assessment and advisory targets were
ready.** The rows were correct; only delivery was missing.

Two audiences, two resolution paths
-----------------------------------
- **Patient-facing** events (`_PATIENT_NOTIFICATIONS`) carry an
  `engagementId`; the recipient is that engagement's `patient_id`, which
  in this module is an Identity user id (it is validated as one via
  `IdentityAdapter.is_user_active` at engagement creation).
- **Recipe-owner-facing** events (`_RECIPE_OWNER_NOTIFICATIONS`) carry a
  `recipeId`; the recipient is the template's `owner_user_id`. These are
  the moderation outcomes a nutritionist is waiting on, which is why they
  are delivered rather than left as audit rows.

Everything else stays silent on purpose: `MEASUREMENT_RECORDED`,
`ASSESSMENT_CREATED`, `CALCULATION_COMPLETED`, `CARE_TEAM_MEMBER_ADDED`,
`RECIPE_CREATED`/`RECIPE_DRAFTED` and friends are audit/projection rows,
or would notify a patient about routine clinician-side bookkeeping. A row
reaching `_deliver` and matching neither table is a successful no-op.

As in Orders, a payload may override the mapping with its own
`notificationCommand`/`channel`. `dependant_id` is not consulted: no
dependant/guardian relationship is modelled anywhere in this codebase, so
the engagement's `patient_id` is always the right addressee today (see
this module's `identity_adapter.py`).

Note `get_sms_adapter()` is still a mock printing to stdout — this wiring
makes the module correct, not yet delivering to real phones.
"""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_session_factory
from app.core.notifications import get_email_adapter, get_sms_adapter
from app.core.outbox import OutboxDispatcher
from app.modules.identity.infrastructure.repositories import SqlAlchemyUserRepository
from app.modules.nutrition.domain.events import NutritionEvent
from app.modules.nutrition.domain.models import (
    NutritionEngagement,
    NutritionEventOutbox,
    NutritionRecipeTemplate,
)

_dispatcher: OutboxDispatcher | None = None

_EMAIL = "EMAIL"
_SMS = "SMS"

# event type -> (template code, channel), addressed to the engagement's patient
_PATIENT_NOTIFICATIONS: dict[str, tuple[str, str]] = {
    NutritionEvent.ENGAGEMENT_CREATED: ("NUTRITION_ENGAGEMENT_CREATED", _EMAIL),
    NutritionEvent.ENGAGEMENT_PAUSED: ("NUTRITION_ENGAGEMENT_PAUSED", _EMAIL),
    NutritionEvent.ENGAGEMENT_RESUMED: ("NUTRITION_ENGAGEMENT_RESUMED", _EMAIL),
    NutritionEvent.ENGAGEMENT_COMPLETED: ("NUTRITION_ENGAGEMENT_COMPLETED", _EMAIL),
    NutritionEvent.ENGAGEMENT_TERMINATED: ("NUTRITION_ENGAGEMENT_TERMINATED", _EMAIL),
    NutritionEvent.ASSESSMENT_COMPLETED: ("NUTRITION_ASSESSMENT_COMPLETED", _EMAIL),
    NutritionEvent.CALCULATION_REVIEWED: ("NUTRITION_TARGETS_READY", _EMAIL),
    NutritionEvent.CALCULATION_OVERRIDDEN: ("NUTRITION_TARGETS_READY", _EMAIL),
    NutritionEvent.GOAL_ACTIVATED: ("NUTRITION_GOAL_ACTIVATED", _EMAIL),
    NutritionEvent.GOAL_ACHIEVED: ("NUTRITION_GOAL_ACHIEVED", _SMS),
    NutritionEvent.GOAL_PAUSED: ("NUTRITION_GOAL_PAUSED", _EMAIL),
}

# event type -> (template code, channel), addressed to the recipe's owner
_RECIPE_OWNER_NOTIFICATIONS: dict[str, tuple[str, str]] = {
    NutritionEvent.RECIPE_VERSION_PUBLISHED: ("NUTRITION_RECIPE_PUBLISHED", _EMAIL),
    NutritionEvent.RECIPE_MODERATION_REJECTED: ("NUTRITION_RECIPE_REJECTED", _EMAIL),
}

_NON_PARAMETER_KEYS = frozenset({"notificationCommand", "channel"})


async def _patient_user_id(session: AsyncSession, payload: dict) -> uuid.UUID | None:
    engagement_id = payload.get("engagementId")
    if engagement_id is None:
        return None
    stmt = select(NutritionEngagement.patient_id).where(NutritionEngagement.id == uuid.UUID(engagement_id))
    return (await session.execute(stmt)).scalar_one_or_none()


async def _recipe_owner_user_id(session: AsyncSession, payload: dict) -> uuid.UUID | None:
    recipe_id = payload.get("recipeId")
    if recipe_id is None:
        return None
    stmt = select(NutritionRecipeTemplate.owner_user_id).where(NutritionRecipeTemplate.id == uuid.UUID(recipe_id))
    return (await session.execute(stmt)).scalar_one_or_none()


async def _send(session: AsyncSession, recipient_user_id: uuid.UUID, command: str, channel: str, payload: dict) -> None:
    user = await SqlAlchemyUserRepository(session).get_by_id(recipient_user_id)
    if user is None:
        return
    parameters = {k: v for k, v in payload.items() if k not in _NON_PARAMETER_KEYS}

    # Fall back to email when SMS is requested but the account has no mobile
    # number, rather than dropping the message entirely.
    if channel == _SMS and user.mobile_number:
        await get_sms_adapter().send(destination=user.mobile_number, template_code=command, parameters=parameters)
    elif user.email:
        await get_email_adapter().send(destination=user.email, template_code=command, parameters=parameters)


async def _deliver(row: NutritionEventOutbox, session: AsyncSession) -> None:
    payload = row.payload or {}

    mapped = _PATIENT_NOTIFICATIONS.get(row.event_type)
    if mapped is not None:
        recipient = await _patient_user_id(session, payload)
    else:
        mapped = _RECIPE_OWNER_NOTIFICATIONS.get(row.event_type)
        recipient = await _recipe_owner_user_id(session, payload) if mapped is not None else None

    command = payload.get("notificationCommand") or (mapped[0] if mapped else None)
    if command is None or recipient is None:
        return  # Audit/projection row, or an addressee this row cannot name.

    await _send(session, recipient, command, payload.get("channel") or mapped[1], payload)


def _get_dispatcher() -> OutboxDispatcher:
    global _dispatcher
    if _dispatcher is None:
        _dispatcher = OutboxDispatcher(
            name="nutrition", session_factory=get_session_factory(), model=NutritionEventOutbox, deliver=_deliver
        )
    return _dispatcher


async def dispatch_once() -> int:
    return await _get_dispatcher().dispatch_once()


async def run_polling_loop(interval_seconds: float = 2.0, stop_event=None) -> None:
    await _get_dispatcher().run_polling_loop(interval_seconds, stop_event)
