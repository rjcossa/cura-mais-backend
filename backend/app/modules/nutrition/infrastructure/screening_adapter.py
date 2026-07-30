"""Screening Runtime module integration (Nutrition spec 12.1's
`screeningResponseId`, spec 21's `getScreeningSubmission` port). Real
adapter constructed fresh per call site with the caller's session, calling
`screening_runtime`'s own repository directly (a real module-to-real
module call, no port needed — same precedent
`app.modules.prescriptions.infrastructure.consultations_adapter` already
set for calling directly into Consultations).

`screening_runtime` is confirmed real in this codebase (unlike Consent or
the Food and Nutrient Catalogue — see NUTRITION_MODULE_HANDOFF.md
architecture decision 1), so `screeningResponseId` is now validated for
existence and patient ownership at assessment creation instead of being
accepted as a bare, unchecked UUID.
"""

from __future__ import annotations

import datetime
import uuid
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.screening_runtime.infrastructure.repositories import SqlAlchemyResponseSnapshotRepository


@dataclass(slots=True)
class ScreeningSubmissionSummary:
    snapshot_id: uuid.UUID
    patient_id: uuid.UUID
    dependant_id: uuid.UUID | None
    submitted_at: datetime.datetime


class ScreeningAdapter:
    def __init__(self, session: AsyncSession) -> None:
        self._snapshots = SqlAlchemyResponseSnapshotRepository(session)

    async def get_submission(self, screening_response_id: uuid.UUID) -> ScreeningSubmissionSummary | None:
        snapshot = await self._snapshots.get_by_id(screening_response_id)
        if snapshot is None:
            return None
        return ScreeningSubmissionSummary(
            snapshot_id=snapshot.id,
            patient_id=snapshot.patient_id,
            dependant_id=snapshot.dependant_id,
            submitted_at=snapshot.submitted_at,
        )
