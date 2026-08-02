"""Public contract for **other** backend modules (spec sections 14, 20.1,
20.2) — mirrors `app.modules.providers.application.provider_ports`
exactly: a narrow, explicitly-named surface other modules call instead of
touching this module's repositories/ORM models directly.

Not wired into the Appointments module yet — this session's mandate is
building Agent 2 itself, and Appointments already has its own (mocked)
`app.shared.screening` eligibility port standing in for the *evaluation*
side (Agent 3). Wiring Appointments' booking flow to call the real
`isRequiredScreeningCompleted`/`createAppointmentScreeningAssignment`
below is a follow-up integration step, the same "additive now, adopted
later" sequence Providers' own `provider_ports.py` went through before
Appointments consumed it.
"""

from __future__ import annotations

import datetime
import uuid
from dataclasses import dataclass

from app.modules.screening_runtime.application.assignment_service import AssignmentService
from app.modules.screening_runtime.domain.enums import AssignmentStatus
from app.modules.screening_runtime.domain.repositories import AssignmentRepository, ResponseSnapshotRepository


@dataclass(slots=True)
class AssignmentSummary:
    id: uuid.UUID
    status: str
    required: bool
    completion_policy: str
    template_version_id: uuid.UUID


class ScreeningRuntimeQueryService:
    def __init__(self, assignment_repo: AssignmentRepository, snapshot_repo: ResponseSnapshotRepository) -> None:
        self._assignments = assignment_repo
        self._snapshots = snapshot_repo

    @staticmethod
    def _to_summary(assignment) -> AssignmentSummary:
        return AssignmentSummary(
            id=assignment.id,
            status=assignment.status,
            required=assignment.required,
            completion_policy=assignment.completion_policy,
            template_version_id=assignment.template_version_id,
        )

    async def get_assignment(self, assignment_id: uuid.UUID) -> AssignmentSummary | None:
        assignment = await self._assignments.get_by_id(assignment_id)
        return self._to_summary(assignment) if assignment else None

    async def get_assignment_by_appointment(self, appointment_id: uuid.UUID) -> AssignmentSummary | None:
        rows = await self._assignments.list_by_source_reference(
            source_type="APPOINTMENT", source_reference_id=appointment_id
        )
        active = [a for a in rows if a.status != AssignmentStatus.REPLACED.value]
        return self._to_summary(active[0]) if active else None

    async def is_assignment_completed(self, assignment_id: uuid.UUID) -> bool:
        assignment = await self._assignments.get_by_id(assignment_id)
        return assignment is not None and assignment.status == AssignmentStatus.COMPLETED.value

    async def is_required_screening_completed(self, appointment_id: uuid.UUID, patient_id: uuid.UUID) -> bool:
        rows = await self._assignments.list_by_source_reference(
            source_type="APPOINTMENT", source_reference_id=appointment_id
        )
        relevant = [
            a for a in rows if a.patient_id == patient_id and a.required and a.status != AssignmentStatus.REPLACED.value
        ]
        if not relevant:
            return True
        return all(a.status == AssignmentStatus.COMPLETED.value for a in relevant)

    async def get_response_snapshot(self, snapshot_id: uuid.UUID) -> dict | None:
        snapshot = await self._snapshots.get_by_id(snapshot_id)
        return snapshot.snapshot_payload if snapshot else None


class ScreeningRuntimeCommandService:
    def __init__(self, assignment_service: AssignmentService, assignment_repo: AssignmentRepository) -> None:
        self._assignment_service = assignment_service
        self._assignments = assignment_repo

    async def create_appointment_screening_assignment(
        self,
        *,
        template_version_id: uuid.UUID,
        patient_id: uuid.UUID,
        appointment_id: uuid.UUID,
        provider_id: uuid.UUID | None,
        service_id: uuid.UUID | None,
        required: bool,
        due_at: datetime.datetime | None,
        completion_policy: str,
        created_by: uuid.UUID,
        now: datetime.datetime,
    ) -> AssignmentSummary:
        assignment = await self._assignment_service.create_assignment(
            template_version_id=template_version_id,
            patient_id=patient_id,
            dependant_id=None,
            source_type="APPOINTMENT",
            source_reference_id=appointment_id,
            provider_id=provider_id,
            service_id=service_id,
            institution_id=None,
            required=required,
            due_at=due_at,
            maximum_attempts=1,
            completion_policy=completion_policy,
            created_by=created_by,
            now=now,
        )
        return ScreeningRuntimeQueryService._to_summary(assignment)

    async def cancel_appointment_screening_assignment(
        self, appointment_id: uuid.UUID, *, cancelled_by: uuid.UUID, now: datetime.datetime
    ) -> None:
        rows = await self._assignments.list_by_source_reference(
            source_type="APPOINTMENT", source_reference_id=appointment_id
        )
        for assignment in rows:
            if assignment.status in {AssignmentStatus.PENDING.value, AssignmentStatus.IN_PROGRESS.value}:
                await self._assignment_service.cancel_assignment(
                    assignment, reason_code="APPOINTMENT_CANCELLED", comments=None, cancelled_by=cancelled_by, now=now
                )
