"""Real adapter into the Screening Runtime module, satisfying
`app.modules.screening.infrastructure.responses_adapter.ResponseSnapshotPort`
for real — constructed fresh per call site, bound to the caller's
`AsyncSession` (see `app.modules.appointments.infrastructure.providers_adapter`
for the precedent this follows). `MockResponseSnapshotAdapter`/
`get_response_snapshot_adapter()` are left untouched — still what
`api/deps.py`'s `get_evaluation_service`/`get_provider_review_service`/
`get_backoffice_service` are wired to (existing tests exercise those via
real HTTP and rely on the mock singleton — see
`test_screening_provider_review_backoffice.py`'s direct inspection of
`get_response_snapshot_adapter().follow_up_assignments`). This adapter is
consumed only by the new `ScreeningResponseSubmitted` dispatcher delivery
path (`screening_runtime`'s `outbox_dispatcher.py`) and by integration
tests that construct `EvaluationService` directly, the same way
`tests/test_screening_evaluation.py` already constructs it manually
against the mock adapters.

`ScreeningResponseSnapshot.snapshot_payload["answers"]` is a *list* of
per-question dicts (`questionCode`/`questionType`/`answer`/`visible`/
`answeredAt` — see `screening_runtime`'s
`submission_service.py::_build_snapshot_payload`), already filtered down
to only the questions visible at submission time. `ResponseSnapshot.
answers` needs a flat `{questionCode: value}` mapping instead (what
`domain/engine.py`'s scoring/rule evaluation indexes directly) — this
adapter does that one reshape; every other `ResponseSnapshot` field maps
1:1 from `ScreeningResponseSnapshot`'s own columns.

`create_follow_up_assignment` deliberately raises rather than fabricating
a result: turning it into a real call means resolving `template_code` to
a currently-published version through Screening Definitions *and*
deciding assignment defaults (`required`, `completion_policy`, `due_at`)
that this port's narrow signature doesn't carry — a small design
decision of its own, not a mechanical translation, and out of scope for
this integration pass (nothing wired for real calls this method today —
`provider_review_service.py`'s "request more information" flow still
runs through `get_provider_review_service`'s mock wiring).
"""

from __future__ import annotations

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.screening.domain.definitions import ResponseSnapshot
from app.modules.screening.infrastructure.responses_adapter import FollowUpAssignmentResult
from app.modules.screening_runtime.domain.models import ScreeningResponseSnapshot
from app.modules.screening_runtime.infrastructure.repositories import SqlAlchemyResponseSnapshotRepository


class ScreeningRuntimeAdapter:
    def __init__(self, session: AsyncSession) -> None:
        self._snapshots = SqlAlchemyResponseSnapshotRepository(session)

    async def get_response_snapshot(self, snapshot_id: uuid.UUID) -> ResponseSnapshot | None:
        snapshot = await self._snapshots.get_by_id(snapshot_id)
        if snapshot is None:
            return None
        return _translate(snapshot)

    async def create_follow_up_assignment(
        self, *, patient_id: uuid.UUID, template_code: str, reason: str | None
    ) -> FollowUpAssignmentResult:
        raise NotImplementedError(
            "Creating a real Screening Runtime follow-up assignment from Screening Evaluation needs its own "
            "design pass (resolving template_code to a published version, and choosing assignment defaults) — "
            "see this adapter's module docstring."
        )


def _translate(snapshot: ScreeningResponseSnapshot) -> ResponseSnapshot:
    answers = {a["questionCode"]: a["answer"] for a in snapshot.snapshot_payload.get("answers", [])}
    return ResponseSnapshot(
        snapshot_id=snapshot.id,
        template_version_id=snapshot.template_version_id,
        patient_id=snapshot.patient_id,
        answers=answers,
        expected_definition_checksum=snapshot.definition_checksum,
        dependant_id=snapshot.dependant_id,
    )
