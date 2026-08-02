"""FastAPI dependency wiring for the Screening Runtime module. Same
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
from app.modules.identity.api.deps import CurrentAuth  # noqa: F401 (re-exported for sibling route modules)
from app.modules.identity.application.identity_ports import IdentityQueryService
from app.modules.identity.infrastructure.repositories import (
    SqlAlchemyRoleRepository,
    SqlAlchemyUserRepository,
)
from app.modules.screening_runtime.application.answer_service import AnswerService
from app.modules.screening_runtime.application.assignment_service import AssignmentService
from app.modules.screening_runtime.application.file_service import FileService
from app.modules.screening_runtime.application.progress_service import ProgressService
from app.modules.screening_runtime.application.screening_runtime_ports import (
    ScreeningRuntimeCommandService,
    ScreeningRuntimeQueryService,
)
from app.modules.screening_runtime.application.session_service import SessionService
from app.modules.screening_runtime.application.submission_service import SubmissionService
from app.modules.screening_runtime.infrastructure.definition_adapter import DefinitionAdapter
from app.modules.screening_runtime.infrastructure.patients_adapter import PatientsAdapter
from app.modules.screening_runtime.infrastructure.providers_adapter import ProvidersAdapter
from app.modules.screening_runtime.infrastructure.repositories import (
    SqlAlchemyAnswerFileRepository,
    SqlAlchemyAnswerRepository,
    SqlAlchemyAssignmentRepository,
    SqlAlchemyOutboxRepository,
    SqlAlchemyResponseSnapshotRepository,
    SqlAlchemySessionRepository,
    SqlAlchemySessionSectionRepository,
    SqlAlchemyStatusHistoryRepository,
)
from app.shared.documents.port import get_document_adapter

DbSession = Annotated[AsyncSession, Depends(get_db)]
SettingsDep = Annotated[Settings, Depends(get_settings)]


async def flush_and_refresh(db: AsyncSession, *objects) -> None:
    """See `app.modules.appointments.api.deps.flush_and_refresh`'s
    docstring for why this is required after mutating an already-
    persistent entity that the response then serializes.
    """
    await db.flush()
    for obj in objects:
        await db.refresh(obj)


def _repos(db: AsyncSession) -> dict:
    return {
        "assignment": SqlAlchemyAssignmentRepository(db),
        "session": SqlAlchemySessionRepository(db),
        "section": SqlAlchemySessionSectionRepository(db),
        "answer": SqlAlchemyAnswerRepository(db),
        "answer_file": SqlAlchemyAnswerFileRepository(db),
        "snapshot": SqlAlchemyResponseSnapshotRepository(db),
        "status_history": SqlAlchemyStatusHistoryRepository(db),
        "outbox": SqlAlchemyOutboxRepository(db),
    }


def _definitions() -> DefinitionAdapter:
    return DefinitionAdapter()


def _patients(db: AsyncSession) -> PatientsAdapter:
    return PatientsAdapter(IdentityQueryService(SqlAlchemyUserRepository(db), SqlAlchemyRoleRepository(db)))


def _providers(db: AsyncSession) -> ProvidersAdapter:
    return ProvidersAdapter(db)


def get_assignment_service(db: DbSession) -> AssignmentService:
    r = _repos(db)
    return AssignmentService(
        r["assignment"], r["status_history"], r["outbox"], _definitions(), _patients(db), _providers(db)
    )


def get_session_service(db: DbSession, settings: SettingsDep) -> SessionService:
    r = _repos(db)
    return SessionService(
        r["session"],
        r["assignment"],
        r["section"],
        r["answer"],
        r["status_history"],
        r["outbox"],
        _definitions(),
        _patients(db),
        settings,
    )


def get_answer_service(db: DbSession) -> AnswerService:
    r = _repos(db)
    return AnswerService(r["assignment"], r["answer"], r["section"], r["outbox"], _definitions())


def get_file_service(db: DbSession) -> FileService:
    r = _repos(db)
    return FileService(
        r["assignment"],
        r["answer_file"],
        r["answer"],
        r["section"],
        r["outbox"],
        _definitions(),
        get_document_adapter(),
    )


def get_progress_service(db: DbSession) -> ProgressService:
    r = _repos(db)
    return ProgressService(r["assignment"], r["answer"], r["answer_file"], _definitions())


def get_submission_service(db: DbSession) -> SubmissionService:
    r = _repos(db)
    return SubmissionService(
        r["answer"],
        r["answer_file"],
        r["section"],
        r["snapshot"],
        r["status_history"],
        r["outbox"],
        _definitions(),
        _patients(db),
    )


def get_screening_runtime_query_service(db: DbSession) -> ScreeningRuntimeQueryService:
    r = _repos(db)
    return ScreeningRuntimeQueryService(r["assignment"], r["snapshot"])


def get_screening_runtime_command_service(db: DbSession) -> ScreeningRuntimeCommandService:
    r = _repos(db)
    return ScreeningRuntimeCommandService(get_assignment_service(db), r["assignment"])
