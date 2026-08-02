"""FastAPI dependency wiring for the Screening evaluation module. Same
rationale as every other module's `api/deps.py`: each factory builds a
fresh set of repositories/adapters bound to the current request's
`AsyncSession` — never a shared singleton (see the adapter-construction
precedent every other module's `api/deps.py` already follows).
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.database import get_db
from app.core.exceptions import PermissionDeniedError
from app.modules.identity.api.deps import CurrentAuth
from app.modules.identity.application.identity_ports import IdentityQueryService
from app.modules.identity.infrastructure.repositories import (
    SqlAlchemyRoleRepository,
    SqlAlchemyUserRepository,
)
from app.modules.screening.application.backoffice_service import BackOfficeService
from app.modules.screening.application.emergency_acknowledgement_service import (
    EmergencyAcknowledgementService,
)
from app.modules.screening.application.evaluation_service import EvaluationService
from app.modules.screening.application.provider_review_service import ProviderReviewService
from app.modules.screening.application.query_service import ScreeningQueryService
from app.modules.screening.infrastructure.definitions_adapter import get_definitions_adapter
from app.modules.screening.infrastructure.identity_adapter import IdentityAdapter
from app.modules.screening.infrastructure.providers_adapter import ScreeningProvidersAdapter
from app.modules.screening.infrastructure.repositories import (
    SqlAlchemyEmergencyAcknowledgementRepository,
    SqlAlchemyEvaluationRepository,
    SqlAlchemyFlagRepository,
    SqlAlchemyOutboxRepository,
    SqlAlchemyOutcomeRepository,
    SqlAlchemyProcessedEventRepository,
    SqlAlchemyProviderReviewHistoryRepository,
    SqlAlchemyProviderReviewRepository,
    SqlAlchemyRecommendationRepository,
    SqlAlchemyRuleMatchRepository,
    SqlAlchemyScoreResultRepository,
    SqlAlchemyStatusHistoryRepository,
)
from app.modules.screening.infrastructure.screening_runtime_adapter import CompositeResponseSnapshotAdapter

DbSession = Annotated[AsyncSession, Depends(get_db)]
SettingsDep = Annotated[Settings, Depends(get_settings)]


async def flush_and_refresh(db: AsyncSession, *objects) -> None:
    """Call after a route mutates an already-persistent entity (not a
    fresh `add()`) and is about to serialize it in the response. See
    `app.modules.providers.api.deps.flush_and_refresh`'s docstring for why
    this is a hard requirement, not a nice-to-have, under async SQLAlchemy.
    """
    await db.flush()
    for obj in objects:
        await db.refresh(obj)


def _repos(db: AsyncSession) -> dict:
    return {
        "evaluation": SqlAlchemyEvaluationRepository(db),
        "score": SqlAlchemyScoreResultRepository(db),
        "rule_match": SqlAlchemyRuleMatchRepository(db),
        "outcome": SqlAlchemyOutcomeRepository(db),
        "flag": SqlAlchemyFlagRepository(db),
        "recommendation": SqlAlchemyRecommendationRepository(db),
        "provider_review": SqlAlchemyProviderReviewRepository(db),
        "provider_review_history": SqlAlchemyProviderReviewHistoryRepository(db),
        "emergency_ack": SqlAlchemyEmergencyAcknowledgementRepository(db),
        "status_history": SqlAlchemyStatusHistoryRepository(db),
        "processed_event": SqlAlchemyProcessedEventRepository(db),
        "outbox": SqlAlchemyOutboxRepository(db),
    }


def _identity_adapter(db: AsyncSession) -> IdentityAdapter:
    return IdentityAdapter(IdentityQueryService(SqlAlchemyUserRepository(db), SqlAlchemyRoleRepository(db)))


def _providers_adapter(db: AsyncSession) -> ScreeningProvidersAdapter:
    return ScreeningProvidersAdapter(db)


def get_evaluation_service(db: DbSession, settings: SettingsDep) -> EvaluationService:
    r = _repos(db)
    return EvaluationService(
        r["evaluation"],
        r["score"],
        r["rule_match"],
        r["outcome"],
        r["flag"],
        r["recommendation"],
        r["provider_review"],
        r["status_history"],
        r["processed_event"],
        r["outbox"],
        get_definitions_adapter(),
        CompositeResponseSnapshotAdapter(db),
        _identity_adapter(db),
        settings,
    )


def get_provider_review_service(db: DbSession) -> ProviderReviewService:
    r = _repos(db)
    return ProviderReviewService(
        r["provider_review"],
        r["provider_review_history"],
        r["evaluation"],
        r["outcome"],
        r["outbox"],
        CompositeResponseSnapshotAdapter(db),
    )


def get_emergency_acknowledgement_service(db: DbSession) -> EmergencyAcknowledgementService:
    r = _repos(db)
    return EmergencyAcknowledgementService(r["emergency_ack"], r["evaluation"], r["outbox"], _identity_adapter(db))


def get_query_service(db: DbSession) -> ScreeningQueryService:
    r = _repos(db)
    return ScreeningQueryService(
        r["evaluation"], r["score"], r["rule_match"], r["outcome"], r["flag"], r["recommendation"], r["provider_review"]
    )


def get_backoffice_service(db: DbSession, settings: SettingsDep) -> BackOfficeService:
    r = _repos(db)
    return BackOfficeService(
        r["evaluation"],
        r["status_history"],
        r["outcome"],
        r["outbox"],
        get_evaluation_service(db, settings),
        CompositeResponseSnapshotAdapter(db),
    )


async def require_provider_id(auth: CurrentAuth, db: DbSession) -> uuid.UUID:
    provider = await _providers_adapter(db).get_provider_by_user_id(auth.user.id)
    if provider is None:
        raise PermissionDeniedError("No provider profile exists for this account.")
    return provider.id


CurrentProviderId = Annotated[uuid.UUID, Depends(require_provider_id)]
