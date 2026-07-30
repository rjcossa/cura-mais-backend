"""Shared engagement-scoped authorization helpers, used by every write/read
service so the "is this actor allowed to touch this engagement" check
isn't reimplemented four times (spec section 6.4: "One provider cannot
access another provider's engagement merely because both know the
patient").

Two layers, matching every other module's convention: `require_permission`
(in `api/deps.py`) gates whether the caller's *role* can ever call this
endpoint; the functions here gate whether *this specific* engagement is
theirs to touch (BOLA resistance) — a `NUTRITIONIST` role holding
`NUTRITION_ENGAGEMENT_UPDATE_SELF` still can't pause a colleague's
engagement.

Primary-nutritionist checks compare `engagement.primary_nutritionist_user_id`
directly rather than querying `nutrition_engagement_members` — that column
is the source of truth and a matching `PRIMARY_NUTRITIONIST` member row is
always created alongside it (see `engagement_service.create_engagement`),
so a membership lookup would be a redundant query for this specific check.
"""

from __future__ import annotations

import uuid

from app.modules.nutrition.domain.exceptions import NutritionError
from app.modules.nutrition.domain.models import NutritionEngagement
from app.modules.nutrition.domain.repositories import NutritionEngagementMemberRepository


def is_primary_nutritionist(engagement: NutritionEngagement, actor_user_id: uuid.UUID) -> bool:
    return engagement.primary_nutritionist_user_id == actor_user_id


def is_patient(engagement: NutritionEngagement, actor_user_id: uuid.UUID) -> bool:
    # `dependant_id` is always NULL this build (Identity has no dependant
    # support — see NUTRITION_MODULE_HANDOFF.md), so the patient check is
    # simply "is the caller the engagement's own patient".
    return engagement.patient_id == actor_user_id


def require_primary_nutritionist(engagement: NutritionEngagement, actor_user_id: uuid.UUID) -> None:
    if not is_primary_nutritionist(engagement, actor_user_id):
        raise NutritionError.for_code("NUTRITION_MEMBER_NOT_AUTHORISED")


async def can_read_engagement(
    engagement: NutritionEngagement,
    member_repo: NutritionEngagementMemberRepository,
    actor_user_id: uuid.UUID,
) -> bool:
    if is_primary_nutritionist(engagement, actor_user_id) or is_patient(engagement, actor_user_id):
        return True
    member = await member_repo.get_active_member_for_user(engagement.id, actor_user_id)
    return member is not None


async def require_read_access(
    engagement: NutritionEngagement,
    member_repo: NutritionEngagementMemberRepository,
    actor_user_id: uuid.UUID,
) -> None:
    """Raises `NUTRITION_ENGAGEMENT_NOT_FOUND` (not a 403) for an
    unauthorised engagement — spec section 26: "Use 404 for inaccessible
    resources to avoid subject enumeration where appropriate."
    """
    if not await can_read_engagement(engagement, member_repo, actor_user_id):
        raise NutritionError.for_code("NUTRITION_ENGAGEMENT_NOT_FOUND")
