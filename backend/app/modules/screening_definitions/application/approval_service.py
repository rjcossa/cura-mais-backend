"""Review assignment and checklist tracking (spec section 14) — the
supporting trail a reviewer may use before deciding. The decision itself
(approve/reject) is `version_service.py`'s responsibility; see that
module's docstring for why the two are split this way.
"""

from __future__ import annotations

import uuid

from app.modules.screening_definitions.domain.exceptions import ScreeningDefinitionError
from app.modules.screening_definitions.domain.models import ScreeningTemplateApproval
from app.modules.screening_definitions.domain.repositories import ApprovalRepository, VersionRepository


class ApprovalService:
    def __init__(self, approval_repo: ApprovalRepository, version_repo: VersionRepository) -> None:
        self._approvals = approval_repo
        self._versions = version_repo

    async def _require_version(self, version_id: uuid.UUID) -> None:
        if await self._versions.get_by_id(version_id) is None:
            raise ScreeningDefinitionError.for_code("SCREENING_VERSION_NOT_FOUND")

    async def get_status(self, version_id: uuid.UUID) -> dict:
        await self._require_version(version_id)
        history = await self._approvals.list_for_version(version_id)
        latest = await self._approvals.get_latest_for_version(version_id)
        return {"version_id": version_id, "latest": latest, "history": history}

    async def assign_reviewer(self, version_id: uuid.UUID, *, reviewer_id: uuid.UUID) -> ScreeningTemplateApproval:
        await self._require_version(version_id)
        approval = ScreeningTemplateApproval(version_id=version_id, reviewer_id=reviewer_id, decision=None)
        await self._approvals.add(approval)
        return approval

    async def record_checklist(
        self, version_id: uuid.UUID, *, actor_id: uuid.UUID, checklist_results: dict, comments: str | None
    ) -> ScreeningTemplateApproval:
        await self._require_version(version_id)
        latest = await self._approvals.get_latest_for_version(version_id)
        if latest is not None and latest.decision is None:
            latest.checklist_results = checklist_results
            if comments is not None:
                latest.comments = comments
            return latest

        approval = ScreeningTemplateApproval(
            version_id=version_id,
            reviewer_id=actor_id,
            decision=None,
            checklist_results=checklist_results,
            comments=comments,
        )
        await self._approvals.add(approval)
        return approval
