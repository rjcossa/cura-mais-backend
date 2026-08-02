"""FastAPI dependency wiring for the Screening Definitions module. Same
rationale as every other module's `api/deps.py`: each factory builds a
fresh set of repositories/adapters bound to the current request's
`AsyncSession`.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.database import get_db
from app.modules.identity.api.deps import (
    CurrentAuth,  # noqa: F401 - re-exported for every route file in this module
)
from app.modules.screening_definitions.application.approval_service import ApprovalService
from app.modules.screening_definitions.application.definition_ports import DefinitionQueryService
from app.modules.screening_definitions.application.evaluation_rule_service import EvaluationRuleService
from app.modules.screening_definitions.application.question_service import QuestionService
from app.modules.screening_definitions.application.scoring_service import ScoringService
from app.modules.screening_definitions.application.section_service import SectionService
from app.modules.screening_definitions.application.template_service import TemplateService
from app.modules.screening_definitions.application.version_service import VersionService
from app.modules.screening_definitions.application.visibility_rule_service import VisibilityRuleService
from app.modules.screening_definitions.infrastructure.providers_adapter import ProvidersAdapter
from app.modules.screening_definitions.infrastructure.repositories import (
    SqlAlchemyApprovalRepository,
    SqlAlchemyEvaluationRuleRepository,
    SqlAlchemyOptionRepository,
    SqlAlchemyOutboxRepository,
    SqlAlchemyQuestionRepository,
    SqlAlchemyRuleActionRepository,
    SqlAlchemyRuleConditionRepository,
    SqlAlchemyScoringDimensionRepository,
    SqlAlchemyScoringRuleRepository,
    SqlAlchemySectionRepository,
    SqlAlchemyStatusHistoryRepository,
    SqlAlchemyTemplateRepository,
    SqlAlchemyVersionRepository,
    SqlAlchemyVisibilityRuleRepository,
)
from app.shared.institution.port import get_institution_adapter

DbSession = Annotated[AsyncSession, Depends(get_db)]
SettingsDep = Annotated[Settings, Depends(get_settings)]


async def flush_and_refresh(db: AsyncSession, *objects) -> None:
    """Call after a route mutates an already-persistent entity (not a
    fresh `add()`) and is about to serialize it in the response. See
    `app.modules.providers.api.deps.flush_and_refresh`'s docstring for why
    this is a hard requirement under async SQLAlchemy.
    """
    await db.flush()
    for obj in objects:
        await db.refresh(obj)


def _repos(db: AsyncSession) -> dict:
    return {
        "template": SqlAlchemyTemplateRepository(db),
        "version": SqlAlchemyVersionRepository(db),
        "section": SqlAlchemySectionRepository(db),
        "question": SqlAlchemyQuestionRepository(db),
        "option": SqlAlchemyOptionRepository(db),
        "visibility": SqlAlchemyVisibilityRuleRepository(db),
        "dimension": SqlAlchemyScoringDimensionRepository(db),
        "scoring_rule": SqlAlchemyScoringRuleRepository(db),
        "evaluation": SqlAlchemyEvaluationRuleRepository(db),
        "condition": SqlAlchemyRuleConditionRepository(db),
        "action": SqlAlchemyRuleActionRepository(db),
        "approval": SqlAlchemyApprovalRepository(db),
        "status_history": SqlAlchemyStatusHistoryRepository(db),
        "outbox": SqlAlchemyOutboxRepository(db),
    }


def get_providers_adapter(db: DbSession) -> ProvidersAdapter:
    return ProvidersAdapter(db)


def get_template_service(db: DbSession) -> TemplateService:
    r = _repos(db)
    return TemplateService(
        r["template"], r["version"], r["status_history"], r["outbox"], ProvidersAdapter(db), get_institution_adapter()
    )


def get_section_service(db: DbSession) -> SectionService:
    r = _repos(db)
    return SectionService(r["section"], r["version"], r["outbox"])


def get_question_service(db: DbSession) -> QuestionService:
    r = _repos(db)
    return QuestionService(
        r["question"],
        r["option"],
        r["section"],
        r["version"],
        r["visibility"],
        r["dimension"],
        r["scoring_rule"],
        r["evaluation"],
        r["condition"],
        r["outbox"],
    )


def get_visibility_rule_service(db: DbSession) -> VisibilityRuleService:
    r = _repos(db)
    return VisibilityRuleService(r["visibility"], r["section"], r["question"], r["version"], r["outbox"])


def get_scoring_service(db: DbSession) -> ScoringService:
    r = _repos(db)
    return ScoringService(r["dimension"], r["scoring_rule"], r["question"], r["version"], r["outbox"])


def get_evaluation_rule_service(db: DbSession) -> EvaluationRuleService:
    r = _repos(db)
    return EvaluationRuleService(
        r["evaluation"], r["condition"], r["action"], r["question"], r["dimension"], r["version"], r["outbox"]
    )


def get_version_service(db: DbSession) -> VersionService:
    r = _repos(db)
    return VersionService(
        r["template"],
        r["version"],
        r["section"],
        r["question"],
        r["option"],
        r["visibility"],
        r["dimension"],
        r["scoring_rule"],
        r["evaluation"],
        r["condition"],
        r["action"],
        r["approval"],
        r["status_history"],
        r["outbox"],
    )


def get_approval_service(db: DbSession) -> ApprovalService:
    r = _repos(db)
    return ApprovalService(r["approval"], r["version"])


def get_definition_query_service(db: DbSession) -> DefinitionQueryService:
    r = _repos(db)
    return DefinitionQueryService(
        r["template"],
        r["version"],
        r["section"],
        r["question"],
        r["option"],
        r["visibility"],
        r["dimension"],
        r["scoring_rule"],
        r["evaluation"],
        r["condition"],
        r["action"],
        ProvidersAdapter(db),
    )
