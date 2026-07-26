"""Mock implementation of the Agent 2 Runtime Interface (spec section
18.4). Agent 2 (screening runtime responses / assignment & session
management — see
`agent-specs/agent-2-screening-runtime-responses.md`) is a separate,
not-yet-built part of the Screening backend module; spec section 3.3
explicitly excludes "Patient draft answers" and "Assignment or session
management" from what this agent implements.

Same in-memory-mock-behind-a-narrow-interface approach as
`definitions_adapter.py`. `register_snapshot(...)` stands in for "Agent 2
captured and submitted this immutable response" — used by tests and by
the back-office "simulate-response-submitted" endpoint
(`api/backoffice_routes.py`), the same stand-in role Appointments' own
back-office "simulate payment/consultation event" endpoints play for
their missing Payments/Consultation modules.

`create_follow_up_assignment` (spec section 11.5: a provider's "request
more information" may trigger a new assignment through Agent 2) is a
no-op recording stub — there is no real assignment engine to hand this
to yet.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Protocol

from app.modules.screening.domain.definitions import ResponseSnapshot


@dataclass(slots=True, frozen=True)
class FollowUpAssignmentResult:
    assignment_id: uuid.UUID
    template_code: str


class ResponseSnapshotPort(Protocol):
    async def get_response_snapshot(self, snapshot_id: uuid.UUID) -> ResponseSnapshot | None: ...
    async def create_follow_up_assignment(
        self, *, patient_id: uuid.UUID, template_code: str, reason: str | None
    ) -> FollowUpAssignmentResult: ...


class MockResponseSnapshotAdapter:
    def __init__(self) -> None:
        self._snapshots: dict[uuid.UUID, ResponseSnapshot] = {}
        self._follow_ups: list[FollowUpAssignmentResult] = []

    def register_snapshot(self, snapshot: ResponseSnapshot) -> None:
        self._snapshots[snapshot.snapshot_id] = snapshot

    async def get_response_snapshot(self, snapshot_id: uuid.UUID) -> ResponseSnapshot | None:
        return self._snapshots.get(snapshot_id)

    async def create_follow_up_assignment(
        self, *, patient_id: uuid.UUID, template_code: str, reason: str | None
    ) -> FollowUpAssignmentResult:
        result = FollowUpAssignmentResult(assignment_id=uuid.uuid4(), template_code=template_code)
        self._follow_ups.append(result)
        return result

    @property
    def follow_up_assignments(self) -> list[FollowUpAssignmentResult]:
        """Test-only introspection hook — no real Agent 2 to query."""
        return list(self._follow_ups)


_adapter: MockResponseSnapshotAdapter | None = None


def get_response_snapshot_adapter() -> MockResponseSnapshotAdapter:
    global _adapter
    if _adapter is None:
        _adapter = MockResponseSnapshotAdapter()
    return _adapter
