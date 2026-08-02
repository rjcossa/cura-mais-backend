"""Real adapter into the Screening Runtime module, satisfying
`app.modules.screening.infrastructure.responses_adapter.ResponseSnapshotPort`
for real — constructed fresh per call site, bound to the caller's
`AsyncSession` (see `app.modules.appointments.infrastructure.providers_adapter`
for the precedent this follows). Consumed by `screening_runtime`'s
`ScreeningResponseSubmitted` dispatcher delivery path, and — since
2026-08-01 — by every HTTP route too, through
`CompositeResponseSnapshotAdapter` below.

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
decision of its own, not a mechanical translation. It remains the one
genuinely unbuilt part of this integration, which is why the composite
below still routes that single method to the simulation registry.
"""

from __future__ import annotations

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.screening.domain.definitions import ResponseSnapshot
from app.modules.screening.infrastructure.responses_adapter import (
    FollowUpAssignmentResult,
    get_response_snapshot_adapter,
)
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


class CompositeResponseSnapshotAdapter:
    """What `api/deps.py` wires every Screening Evaluation service to.

    Answers `get_response_snapshot` from Screening Runtime's real submitted
    snapshots, and falls back to the in-memory simulation registry only for
    ids Screening Runtime does not know about. Real data therefore always
    wins; the registry can no longer shadow or fabricate a real patient's
    screening — which is what it did while it was the *only* source, letting
    the evaluation engine score answers that no patient ever submitted.

    Two capabilities still route to the registry, both deliberately:

    - `register_snapshot`, used solely by the back-office
      `POST .../simulate-response-submitted` stand-in endpoint (spec section
      18.4). Registering a simulated snapshot cannot overwrite a real one,
      because real lookups are tried first.
    - `create_follow_up_assignment`, which has no real implementation yet —
      see this module's docstring for what building it requires.

    Constructed fresh per call site with the caller's session; the registry
    it delegates to is a process-wide singleton, which is acceptable for a
    dev-only stand-in and matches what it already was.
    """

    def __init__(self, session: AsyncSession) -> None:
        self._runtime = ScreeningRuntimeAdapter(session)
        self._simulated = get_response_snapshot_adapter()

    async def get_response_snapshot(self, snapshot_id: uuid.UUID) -> ResponseSnapshot | None:
        real = await self._runtime.get_response_snapshot(snapshot_id)
        if real is not None:
            return real
        return await self._simulated.get_response_snapshot(snapshot_id)

    def register_snapshot(self, snapshot: ResponseSnapshot) -> None:
        self._simulated.register_snapshot(snapshot)

    async def create_follow_up_assignment(
        self, *, patient_id: uuid.UUID, template_code: str, reason: str | None
    ) -> FollowUpAssignmentResult:
        return await self._simulated.create_follow_up_assignment(
            patient_id=patient_id, template_code=template_code, reason=reason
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
