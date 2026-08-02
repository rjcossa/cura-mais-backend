"""Screening Runtime module's outbox dispatcher (spec section 17, 21).
Thin wrapper around the shared `OutboxDispatcher` (`app/core/outbox.py`),
same shape as every other module's. Delivery here is mostly
notification-only — spec section 17 explicitly forbids putting answers/
symptoms/outcomes in these notifications, and section 21 forbids putting
answer values on the general event bus at all — except for
`ScreeningResponseSubmitted`, which is also this codebase's one real
cross-module event delivery: the same "the publishing module's own outbox
dispatcher calls directly into the consumer" pattern
`app.modules.onboarding.application.outbox_dispatcher` already uses for
Providers/Identity, and `app.modules.appointments.application.
outbox_dispatcher` uses for its (still mocked) Payments/Consultation
calls. `ScreeningResponseSubmitted` itself carries no `notificationCommand`
(the patient-facing "screening completed" notice is a separate
`ScreeningAssignmentCompleted` row enqueued alongside it), so this
delivery replaces the generic notification call for that event type
rather than running alongside it.
"""

from __future__ import annotations

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.database import get_session_factory
from app.core.notifications import get_email_adapter, get_sms_adapter
from app.core.outbox import OutboxDispatcher
from app.modules.identity.application.identity_ports import IdentityQueryService
from app.modules.identity.infrastructure.repositories import (
    SqlAlchemyRoleRepository,
    SqlAlchemyUserRepository,
)
from app.modules.screening.application.evaluation_service import EvaluationService
from app.modules.screening.infrastructure.identity_adapter import IdentityAdapter
from app.modules.screening.infrastructure.repositories import (
    SqlAlchemyEvaluationRepository,
    SqlAlchemyFlagRepository,
    SqlAlchemyOutcomeRepository,
    SqlAlchemyProcessedEventRepository,
    SqlAlchemyProviderReviewRepository,
    SqlAlchemyRecommendationRepository,
    SqlAlchemyRuleMatchRepository,
    SqlAlchemyScoreResultRepository,
)
from app.modules.screening.infrastructure.repositories import (
    SqlAlchemyOutboxRepository as SqlAlchemyEvaluationOutboxRepository,
)
from app.modules.screening.infrastructure.repositories import (
    SqlAlchemyStatusHistoryRepository as SqlAlchemyEvaluationStatusHistoryRepository,
)
from app.modules.screening.infrastructure.screening_definitions_adapter import (
    ScreeningDefinitionsAdapter as EvaluationDefinitionsAdapter,
)
from app.modules.screening.infrastructure.screening_runtime_adapter import ScreeningRuntimeAdapter
from app.modules.screening_runtime.domain.events import ScreeningRuntimeEvent
from app.modules.screening_runtime.domain.models import EventOutbox

_dispatcher: OutboxDispatcher | None = None


async def _deliver_notification(session: AsyncSession, payload: dict) -> None:
    command = payload.get("notificationCommand")
    if not command:
        return  # Pure audit/event row — nothing patient-facing to deliver.

    recipient_user_id = payload.get("recipientUserId")
    if recipient_user_id is None:
        return
    user = await SqlAlchemyUserRepository(session).get_by_id(uuid.UUID(recipient_user_id))
    if user is None:
        return

    channel = payload.get("channel", "EMAIL")
    parameters = {k: v for k, v in payload.items() if k not in {"notificationCommand", "channel", "recipientUserId"}}
    if channel == "SMS" and user.mobile_number:
        await get_sms_adapter().send(destination=user.mobile_number, template_code=command, parameters=parameters)
    elif user.email:
        await get_email_adapter().send(destination=user.email, template_code=command, parameters=parameters)


def _optional_uuid(payload: dict, key: str) -> uuid.UUID | None:
    value = payload.get(key)
    return uuid.UUID(value) if value else None


async def _deliver_response_submitted(session: AsyncSession, event_id: uuid.UUID, payload: dict) -> None:
    identity = IdentityAdapter(
        IdentityQueryService(SqlAlchemyUserRepository(session), SqlAlchemyRoleRepository(session))
    )
    service = EvaluationService(
        SqlAlchemyEvaluationRepository(session),
        SqlAlchemyScoreResultRepository(session),
        SqlAlchemyRuleMatchRepository(session),
        SqlAlchemyOutcomeRepository(session),
        SqlAlchemyFlagRepository(session),
        SqlAlchemyRecommendationRepository(session),
        SqlAlchemyProviderReviewRepository(session),
        SqlAlchemyEvaluationStatusHistoryRepository(session),
        SqlAlchemyProcessedEventRepository(session),
        SqlAlchemyEvaluationOutboxRepository(session),
        EvaluationDefinitionsAdapter(session),
        ScreeningRuntimeAdapter(session),
        identity,
        get_settings(),
    )
    await service.evaluate_response(
        event_id=event_id,
        response_snapshot_id=uuid.UUID(payload["snapshotId"]),
        template_version_id=uuid.UUID(payload["templateVersionId"]),
        patient_id=uuid.UUID(payload["patientId"]),
        dependant_id=_optional_uuid(payload, "dependantId"),
        provider_id=_optional_uuid(payload, "providerId"),
        service_id=_optional_uuid(payload, "serviceId"),
        appointment_id=_optional_uuid(payload, "appointmentId"),
    )


async def _deliver(row: EventOutbox, session: AsyncSession) -> None:
    payload = row.payload or {}
    if row.event_type == ScreeningRuntimeEvent.RESPONSE_SUBMITTED:
        await _deliver_response_submitted(session, row.id, payload)
        return
    await _deliver_notification(session, payload)


def _get_dispatcher() -> OutboxDispatcher:
    global _dispatcher
    if _dispatcher is None:
        _dispatcher = OutboxDispatcher(
            name="screening_runtime", session_factory=get_session_factory(), model=EventOutbox, deliver=_deliver
        )
    return _dispatcher


async def dispatch_once() -> int:
    return await _get_dispatcher().dispatch_once()


async def run_polling_loop(interval_seconds: float = 2.0, stop_event=None) -> None:
    await _get_dispatcher().run_polling_loop(interval_seconds, stop_event)
