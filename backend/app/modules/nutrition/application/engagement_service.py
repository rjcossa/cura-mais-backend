"""Engagement lifecycle (Nutrition spec 11.1-11.8, 22.1). Mirrors the
transaction shape spec 22.1 describes: validate provider/subject/consent
before mutating, create engagement + primary member + status history +
audit + outbox entry, all in the caller's existing request transaction
(the route's `get_db` dependency owns the single commit — see
`app.core.database.get_db`, same convention as every other module).

This build collapses `PROPOSED`/`PENDING_CONSENT`/`PENDING_INTAKE` into a
single synchronous creation step that lands directly on `ACTIVE` — those
intermediate statuses model a multi-step async onboarding flow (real
consent-service round trip, triggering a real screening assignment) that
doesn't exist yet in this codebase (no real Consent module/port — see
NUTRITION_MODULE_HANDOFF.md). All of spec 11.1's synchronous checks
(provider authorised, subject exists, consent reference present, no
duplicate open engagement) still run before the row is created; nothing
async is actually being skipped, so there's no meaningful intermediate
state to sit in. `PROPOSED`/`PENDING_CONSENT`/`PENDING_INTAKE` remain
declared, reachable-in-principle `EngagementStatus` values for schema
completeness, matching this codebase's "declare full vocab, reach a
subset" convention.

`resume_engagement` *is* built, even though spec section 11's public API
list (11.1-11.8) doesn't name a resume endpoint — see that method's own
docstring for why leaving `PAUSED` as a dead end was worse than adding the
route the spec's own internal command (19.2) implies.
"""

from __future__ import annotations

import datetime
import uuid

from app.modules.nutrition.application import access
from app.modules.nutrition.domain.enums import TERMINAL_ENGAGEMENT_STATUSES
from app.modules.nutrition.domain.events import NutritionEvent
from app.modules.nutrition.domain.exceptions import NutritionError
from app.modules.nutrition.domain.models import (
    NutritionAuditEvent,
    NutritionEngagement,
    NutritionEngagementMember,
    NutritionStatusHistory,
)
from app.modules.nutrition.domain.repositories import (
    NutritionAuditRepository,
    NutritionEngagementMemberRepository,
    NutritionEngagementRepository,
    NutritionStatusHistoryRepository,
    OutboxRepository,
)
from app.modules.nutrition.infrastructure.crypto import get_content_cipher
from app.modules.nutrition.infrastructure.identity_adapter import IdentityAdapter
from app.modules.nutrition.infrastructure.providers_adapter import ProvidersAdapter


class NutritionEngagementService:
    def __init__(
        self,
        engagements: NutritionEngagementRepository,
        members: NutritionEngagementMemberRepository,
        history: NutritionStatusHistoryRepository,
        audit: NutritionAuditRepository,
        outbox: OutboxRepository,
        providers: ProvidersAdapter,
        identity: IdentityAdapter,
    ) -> None:
        self._engagements = engagements
        self._members = members
        self._history = history
        self._audit = audit
        self._outbox = outbox
        self._providers = providers
        self._identity = identity

    async def create_engagement(
        self,
        *,
        actor_user_id: uuid.UUID,
        patient_id: uuid.UUID,
        dependant_id: uuid.UUID | None,
        primary_nutritionist_provider_id: uuid.UUID,
        institution_id: uuid.UUID | None,
        engagement_type: str,
        programme_code: str | None,
        purpose_code: str,
        consent_reference_id: uuid.UUID | None,
        source_appointment_id: uuid.UUID | None,
        patient_timezone: str,
        now: datetime.datetime,
    ) -> NutritionEngagement:
        if dependant_id is not None:
            raise NutritionError.for_code("NUTRITION_GUARDIAN_AUTHORITY_REQUIRED")
        if consent_reference_id is None:
            raise NutritionError.for_code("NUTRITION_CONSENT_REQUIRED")

        nutritionist = await self._providers.get(primary_nutritionist_provider_id)
        if nutritionist is None or nutritionist.user_id != actor_user_id:
            raise NutritionError.for_code("NUTRITION_PROVIDER_NOT_AUTHORISED")
        if not nutritionist.active:
            raise NutritionError.for_code("NUTRITION_PROVIDER_NOT_ACTIVE")
        if not nutritionist.verified:
            raise NutritionError.for_code("NUTRITION_PROVIDER_NOT_VERIFIED")
        if not nutritionist.authorised:
            raise NutritionError.for_code("NUTRITION_PROVIDER_NOT_AUTHORISED")

        if not await self._identity.is_user_active(patient_id):
            raise NutritionError.for_code("NUTRITION_SUBJECT_NOT_FOUND")

        if await self._engagements.has_open_engagement(
            patient_id=patient_id,
            dependant_id=dependant_id,
            primary_nutritionist_provider_id=primary_nutritionist_provider_id,
            programme_code=programme_code,
            purpose_code=purpose_code,
        ):
            raise NutritionError.for_code("NUTRITION_ENGAGEMENT_ALREADY_EXISTS")

        engagement_number = await self._engagements.next_number(now=now)
        engagement = NutritionEngagement(
            engagement_number=engagement_number,
            patient_id=patient_id,
            dependant_id=None,
            primary_nutritionist_provider_id=primary_nutritionist_provider_id,
            primary_nutritionist_user_id=actor_user_id,
            institution_id=institution_id,
            engagement_type=engagement_type,
            programme_code=programme_code,
            purpose_code=purpose_code,
            originating_appointment_id=source_appointment_id,
            patient_timezone=patient_timezone,
            status="ACTIVE",
            consent_reference_id=consent_reference_id,
            start_date=now.date(),
            created_by=actor_user_id,
        )
        await self._engagements.add(engagement)

        await self._members.add(
            NutritionEngagementMember(
                engagement_id=engagement.id,
                member_type="PROVIDER",
                role_code="PRIMARY_NUTRITIONIST",
                provider_id=primary_nutritionist_provider_id,
                user_id=actor_user_id,
                status="ACTIVE",
                accepted_at=now,
            )
        )

        await self._history.add(
            NutritionStatusHistory(
                entity_type="ENGAGEMENT",
                entity_id=engagement.id,
                previous_status=None,
                new_status="ACTIVE",
                actor_user_id=actor_user_id,
                actor_type="PROVIDER",
            )
        )
        await self._audit_write(
            "NUTRITION_ENGAGEMENT_CREATE", actor_user_id, engagement, outcome="SUCCESS", patient_id=patient_id
        )
        await self._outbox.enqueue(
            NutritionEvent.ENGAGEMENT_CREATED,
            {
                "engagementId": str(engagement.id),
                "engagementNumber": engagement.engagement_number,
                "patientId": str(patient_id),
                "primaryNutritionistProviderId": str(primary_nutritionist_provider_id),
                "status": engagement.status,
            },
            aggregate_id=engagement.id,
        )
        return engagement

    async def add_care_team_member(
        self,
        engagement_id: uuid.UUID,
        *,
        actor_user_id: uuid.UUID,
        provider_id: uuid.UUID,
        role: str,
        access_scope: list[str],
        valid_until: datetime.datetime | None,
        now: datetime.datetime,
    ) -> NutritionEngagementMember:
        engagement = await self._require_engagement(engagement_id)
        access.require_primary_nutritionist(engagement, actor_user_id)
        if engagement.status in TERMINAL_ENGAGEMENT_STATUSES:
            raise NutritionError.for_code("NUTRITION_ENGAGEMENT_NOT_ACTIVE")

        member_provider = await self._providers.get(provider_id)
        if member_provider is None or not member_provider.active:
            raise NutritionError.for_code("NUTRITION_PROVIDER_NOT_ACTIVE")

        member = NutritionEngagementMember(
            engagement_id=engagement_id,
            member_type="PROVIDER",
            role_code=role,
            provider_id=provider_id,
            user_id=member_provider.user_id,
            status="ACTIVE",
            accepted_at=now,
            invited_by=actor_user_id,
            valid_until=valid_until,
        )
        await self._members.add(member)
        await self._audit_write(
            "NUTRITION_CARE_TEAM_MEMBER_ADD",
            actor_user_id,
            engagement,
            outcome="SUCCESS",
            patient_id=engagement.patient_id,
        )
        await self._outbox.enqueue(
            NutritionEvent.CARE_TEAM_MEMBER_ADDED,
            {
                "engagementId": str(engagement_id),
                "memberId": str(member.id),
                "providerId": str(provider_id),
                "role": role,
            },
            aggregate_id=engagement_id,
        )
        return member

    async def update_engagement(
        self,
        engagement_id: uuid.UUID,
        *,
        actor_user_id: uuid.UUID,
        expected_version: int,
        purpose_code: str | None = None,
        programme_code: str | None = None,
        institution_id: uuid.UUID | None = None,
        expected_end_date: datetime.date | None = None,
    ) -> NutritionEngagement:
        engagement = await self._load_for_update(engagement_id)
        access.require_primary_nutritionist(engagement, actor_user_id)
        self._check_version(engagement, expected_version)
        if engagement.status in TERMINAL_ENGAGEMENT_STATUSES:
            raise NutritionError.for_code("NUTRITION_ENGAGEMENT_NOT_ACTIVE")

        if purpose_code is not None:
            engagement.purpose_code = purpose_code
        if programme_code is not None:
            engagement.programme_code = programme_code
        if institution_id is not None:
            engagement.institution_id = institution_id
        if expected_end_date is not None:
            engagement.expected_end_date = expected_end_date
        return engagement

    async def pause_engagement(
        self, engagement_id: uuid.UUID, *, actor_user_id: uuid.UUID, reason: str | None, expected_version: int
    ) -> NutritionEngagement:
        engagement = await self._load_for_update(engagement_id)
        access.require_primary_nutritionist(engagement, actor_user_id)
        self._check_version(engagement, expected_version)
        if engagement.status != "ACTIVE":
            raise NutritionError.for_code("NUTRITION_ENGAGEMENT_STATE_INVALID")

        previous = engagement.status
        engagement.status = "PAUSED"
        await self._transition_side_effects(
            engagement, previous, "PAUSED", actor_user_id, reason, NutritionEvent.ENGAGEMENT_PAUSED
        )
        return engagement

    async def resume_engagement(
        self, engagement_id: uuid.UUID, *, actor_user_id: uuid.UUID, reason: str | None, expected_version: int
    ) -> NutritionEngagement:
        """`PAUSED -> ACTIVE`, the inverse of `pause_engagement`.

        Spec section 11's public API list (11.1-11.8) doesn't name a resume
        endpoint — only the internal
        `NutritionEngagementCommandService.resumeEngagement` (19.2). It is
        built anyway, and exposed, because the alternative is a dead end:
        without it a paused engagement can only ever reach `COMPLETED` or
        `TERMINATED`, so pausing a patient's care to handle (say) a
        pregnancy or a hospital admission would mean closing the engagement
        and losing its assessment, goal, and measurement history. The
        internal command's existence in the spec says resuming is intended;
        the missing route reads as an omission from the API list rather than
        a deliberate restriction.
        """
        engagement = await self._load_for_update(engagement_id)
        access.require_primary_nutritionist(engagement, actor_user_id)
        self._check_version(engagement, expected_version)
        if engagement.status != "PAUSED":
            raise NutritionError.for_code("NUTRITION_ENGAGEMENT_STATE_INVALID")

        previous = engagement.status
        engagement.status = "ACTIVE"
        await self._transition_side_effects(
            engagement, previous, "ACTIVE", actor_user_id, reason, NutritionEvent.ENGAGEMENT_RESUMED
        )
        return engagement

    async def complete_engagement(
        self,
        engagement_id: uuid.UUID,
        *,
        actor_user_id: uuid.UUID,
        summary: str,
        expected_version: int,
        now: datetime.datetime,
    ) -> NutritionEngagement:
        engagement = await self._load_for_update(engagement_id)
        access.require_primary_nutritionist(engagement, actor_user_id)
        self._check_version(engagement, expected_version)
        if engagement.status not in {"ACTIVE", "PAUSED"}:
            raise NutritionError.for_code("NUTRITION_ENGAGEMENT_STATE_INVALID")

        previous = engagement.status
        engagement.status = "COMPLETED"
        engagement.ended_at = now
        engagement.closure_reason_code = "COMPLETED"
        engagement.closure_comments_encrypted = get_content_cipher().encrypt(summary)
        await self._transition_side_effects(
            engagement, previous, "COMPLETED", actor_user_id, summary, NutritionEvent.ENGAGEMENT_COMPLETED
        )
        return engagement

    async def terminate_engagement(
        self,
        engagement_id: uuid.UUID,
        *,
        actor_user_id: uuid.UUID,
        reason: str,
        expected_version: int,
        now: datetime.datetime,
    ) -> NutritionEngagement:
        engagement = await self._load_for_update(engagement_id)
        access.require_primary_nutritionist(engagement, actor_user_id)
        self._check_version(engagement, expected_version)
        if engagement.status in TERMINAL_ENGAGEMENT_STATUSES:
            raise NutritionError.for_code("NUTRITION_ENGAGEMENT_STATE_INVALID")

        previous = engagement.status
        engagement.status = "TERMINATED"
        engagement.ended_at = now
        engagement.closure_reason_code = "TERMINATED"
        engagement.closure_comments_encrypted = get_content_cipher().encrypt(reason)
        await self._transition_side_effects(
            engagement, previous, "TERMINATED", actor_user_id, reason, NutritionEvent.ENGAGEMENT_TERMINATED
        )
        return engagement

    async def get_for_actor(self, engagement_id: uuid.UUID, *, actor_user_id: uuid.UUID) -> NutritionEngagement:
        engagement = await self._require_engagement(engagement_id)
        await access.require_read_access(engagement, self._members, actor_user_id)
        return engagement

    async def get_unrestricted(self, engagement_id: uuid.UUID) -> NutritionEngagement:
        """No ownership check — for back-office reads only, where the
        caller's `NUTRITION_ENGAGEMENT_READ` permission (not a `_SELF`
        one) is itself the authorisation.
        """
        return await self._require_engagement(engagement_id)

    async def list_members(self, engagement_id: uuid.UUID) -> list[NutritionEngagementMember]:
        return await self._members.list_for_engagement(engagement_id)

    async def list_for_provider(
        self,
        *,
        primary_nutritionist_provider_id: uuid.UUID,
        status: str | None,
        engagement_type: str | None,
        page: int,
        size: int,
    ) -> tuple[list[NutritionEngagement], int]:
        return await self._engagements.search(
            primary_nutritionist_provider_id=primary_nutritionist_provider_id,
            status=status,
            engagement_type=engagement_type,
            page=page,
            size=size,
        )

    async def list_for_patient(
        self, *, patient_id: uuid.UUID, status: str | None, page: int, size: int
    ) -> tuple[list[NutritionEngagement], int]:
        return await self._engagements.search(patient_id=patient_id, status=status, page=page, size=size)

    async def search_back_office(
        self, *, patient_id: uuid.UUID | None, status: str | None, engagement_type: str | None, page: int, size: int
    ) -> tuple[list[NutritionEngagement], int]:
        return await self._engagements.search(
            patient_id=patient_id, status=status, engagement_type=engagement_type, page=page, size=size
        )

    # --- internal helpers ----------------------------------------------

    async def _require_engagement(self, engagement_id: uuid.UUID) -> NutritionEngagement:
        engagement = await self._engagements.get_by_id(engagement_id)
        if engagement is None:
            raise NutritionError.for_code("NUTRITION_ENGAGEMENT_NOT_FOUND")
        return engagement

    async def _load_for_update(self, engagement_id: uuid.UUID) -> NutritionEngagement:
        engagement = await self._engagements.get_by_id_for_update(engagement_id)
        if engagement is None:
            raise NutritionError.for_code("NUTRITION_ENGAGEMENT_NOT_FOUND")
        return engagement

    @staticmethod
    def _check_version(engagement: NutritionEngagement, expected_version: int) -> None:
        if engagement.version != expected_version:
            raise NutritionError.for_code("NUTRITION_ENGAGEMENT_VERSION_CONFLICT")

    async def _transition_side_effects(
        self,
        engagement: NutritionEngagement,
        previous: str,
        new: str,
        actor_user_id: uuid.UUID,
        reason: str | None,
        event_type: str,
    ) -> None:
        await self._history.add(
            NutritionStatusHistory(
                entity_type="ENGAGEMENT",
                entity_id=engagement.id,
                previous_status=previous,
                new_status=new,
                actor_user_id=actor_user_id,
                actor_type="PROVIDER",
                reason_code=(reason or "")[:120] or None,
            )
        )
        await self._audit_write(
            f"NUTRITION_ENGAGEMENT_{new}",
            actor_user_id,
            engagement,
            outcome="SUCCESS",
            patient_id=engagement.patient_id,
        )
        await self._outbox.enqueue(
            event_type, {"engagementId": str(engagement.id), "status": new}, aggregate_id=engagement.id
        )

    async def _audit_write(
        self,
        event_type: str,
        actor_user_id: uuid.UUID,
        engagement: NutritionEngagement,
        *,
        outcome: str,
        patient_id: uuid.UUID,
    ) -> None:
        await self._audit.add(
            NutritionAuditEvent(
                event_type=event_type,
                action=event_type,
                actor_user_id=actor_user_id,
                engagement_id=engagement.id,
                patient_id=patient_id,
                subject_type="NUTRITION_ENGAGEMENT",
                subject_id=engagement.id,
                outcome=outcome,
            )
        )
