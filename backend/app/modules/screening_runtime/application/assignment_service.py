"""Screening assignment lifecycle (spec sections 6, 8, 14, 17, 24.1)."""

from __future__ import annotations

import datetime
import uuid

from app.core.exceptions import ErrorField, NotFoundError, ValidationAppError
from app.modules.screening_runtime.domain.enums import ASSIGNMENT_TERMINAL_STATUSES, AssignmentStatus
from app.modules.screening_runtime.domain.events import ScreeningRuntimeEvent
from app.modules.screening_runtime.domain.exceptions import ScreeningRuntimeError
from app.modules.screening_runtime.domain.models import ScreeningAssignment, ScreeningRuntimeStatusHistory
from app.modules.screening_runtime.domain.repositories import (
    AssignmentRepository,
    OutboxRepository,
    StatusHistoryRepository,
)
from app.modules.screening_runtime.infrastructure.definition_adapter import DefinitionAdapter
from app.modules.screening_runtime.infrastructure.patients_adapter import PatientsAdapter
from app.modules.screening_runtime.infrastructure.providers_adapter import ProvidersAdapter


class AssignmentService:
    def __init__(
        self,
        assignment_repo: AssignmentRepository,
        status_history_repo: StatusHistoryRepository,
        outbox_repo: OutboxRepository,
        definitions: DefinitionAdapter,
        patients: PatientsAdapter,
        providers: ProvidersAdapter,
    ) -> None:
        self._assignments = assignment_repo
        self._status_history = status_history_repo
        self._outbox = outbox_repo
        self._definitions = definitions
        self._patients = patients
        self._providers = providers

    async def create_assignment(
        self,
        *,
        template_version_id: uuid.UUID,
        patient_id: uuid.UUID,
        dependant_id: uuid.UUID | None,
        source_type: str,
        source_reference_id: uuid.UUID | None,
        provider_id: uuid.UUID | None,
        service_id: uuid.UUID | None,
        institution_id: uuid.UUID | None,
        required: bool,
        due_at: datetime.datetime | None,
        maximum_attempts: int,
        completion_policy: str,
        created_by: uuid.UUID,
        now: datetime.datetime,
    ) -> ScreeningAssignment:
        if not await self._definitions.is_version_published(template_version_id):
            raise ScreeningRuntimeError.for_code("SCREENING_ASSIGNMENT_VERSION_NOT_PUBLISHED")

        patient = await self._patients.get_patient(patient_id)
        if patient is None or not patient.active:
            raise NotFoundError("The patient was not found or is not active.")

        if provider_id is not None and await self._providers.get_provider(provider_id) is None:
            raise NotFoundError("The provider was not found.")
        if service_id is not None and await self._providers.get_service(service_id) is None:
            raise NotFoundError("The service was not found.")

        if not await self._definitions.validate_applicability(template_version_id, provider_id, service_id):
            raise ScreeningRuntimeError.for_code(
                "SCREENING_ASSIGNMENT_VERSION_NOT_PUBLISHED",
                "This screening version is not applicable to the given provider/service context.",
            )

        if due_at is not None and due_at <= now:
            raise ValidationAppError([ErrorField(field="dueAt", message="The due date must be in the future.")])

        # Idempotency (spec section 6): source type + source reference +
        # patient + template/version. A concurrent duplicate is still
        # caught at the database level by `ux_screening_assignment_source`
        # — accepted as a rare-race edge case, same trade-off Appointments'
        # own appointment-number generation already documents.
        if source_reference_id is not None:
            existing = await self._assignments.find_active_by_source(
                source_type=source_type,
                source_reference_id=source_reference_id,
                patient_id=patient_id,
                template_version_id=template_version_id,
            )
            if existing is not None:
                return existing

        assignment = ScreeningAssignment(
            template_version_id=template_version_id,
            patient_id=patient_id,
            dependant_id=dependant_id,
            source_type=source_type,
            source_reference_id=source_reference_id,
            provider_id=provider_id,
            service_id=service_id,
            institution_id=institution_id,
            required=required,
            completion_policy=completion_policy,
            status=AssignmentStatus.PENDING.value,
            due_at=due_at,
            maximum_attempts=maximum_attempts,
            created_by=created_by,
        )
        await self._assignments.add(assignment)
        await self._status_history.add(
            ScreeningRuntimeStatusHistory(
                entity_type="ASSIGNMENT",
                entity_id=assignment.id,
                previous_status=None,
                new_status=assignment.status,
                changed_by=created_by,
            )
        )
        await self._outbox.enqueue(
            ScreeningRuntimeEvent.ASSIGNMENT_CREATED,
            {
                "assignmentId": str(assignment.id),
                "patientId": str(patient_id),
                "notificationCommand": "SCREENING_ASSIGNED",
                "channel": "EMAIL",
                "recipientUserId": str(patient_id),
            },
            aggregate_id=assignment.id,
        )
        return assignment

    async def get_assignment(self, assignment_id: uuid.UUID) -> ScreeningAssignment:
        assignment = await self._assignments.get_by_id(assignment_id)
        if assignment is None:
            raise ScreeningRuntimeError.for_code("SCREENING_ASSIGNMENT_NOT_FOUND")
        return assignment

    async def list_for_patient(
        self,
        patient_id: uuid.UUID,
        *,
        status: list[str] | None = None,
        source_type: str | None = None,
        due_before: datetime.datetime | None = None,
        page: int = 0,
        size: int = 20,
    ) -> tuple[list[ScreeningAssignment], int]:
        return await self._assignments.list_for_patient(
            patient_id, status=status, source_type=source_type, due_before=due_before, page=page, size=size
        )

    async def cancel_assignment(
        self,
        assignment: ScreeningAssignment,
        *,
        reason_code: str | None,
        comments: str | None,
        cancelled_by: uuid.UUID,
        now: datetime.datetime,
    ) -> ScreeningAssignment:
        if assignment.status in ASSIGNMENT_TERMINAL_STATUSES:
            raise ScreeningRuntimeError.for_code("SCREENING_ASSIGNMENT_NOT_ACTIVE")

        previous = assignment.status
        assignment.status = AssignmentStatus.CANCELLED.value
        assignment.cancelled_at = now
        await self._status_history.add(
            ScreeningRuntimeStatusHistory(
                entity_type="ASSIGNMENT",
                entity_id=assignment.id,
                previous_status=previous,
                new_status=assignment.status,
                changed_by=cancelled_by,
                reason_code=reason_code,
                comments=comments,
            )
        )
        await self._outbox.enqueue(
            ScreeningRuntimeEvent.ASSIGNMENT_CANCELLED,
            {
                "assignmentId": str(assignment.id),
                "patientId": str(assignment.patient_id),
                "notificationCommand": "SCREENING_ASSIGNMENT_CANCELLED",
                "channel": "EMAIL",
                "recipientUserId": str(assignment.patient_id),
            },
            aggregate_id=assignment.id,
        )
        return assignment

    async def replace_assignment(
        self,
        assignment: ScreeningAssignment,
        *,
        new_template_version_id: uuid.UUID,
        replaced_by: uuid.UUID,
        now: datetime.datetime,
    ) -> ScreeningAssignment:
        # "A started or submitted session must remain on its original
        # version" (spec 8.5) — once an attempt has started, replacement
        # is no longer allowed at all rather than silently detaching the
        # in-progress session from its own answers.
        if assignment.attempts_started > 0 or assignment.status in ASSIGNMENT_TERMINAL_STATUSES:
            raise ScreeningRuntimeError.for_code(
                "SCREENING_ASSIGNMENT_NOT_ACTIVE", "This assignment can no longer be replaced."
            )
        if not await self._definitions.is_version_published(new_template_version_id):
            raise ScreeningRuntimeError.for_code("SCREENING_ASSIGNMENT_VERSION_NOT_PUBLISHED")

        previous = assignment.status
        assignment.status = AssignmentStatus.REPLACED.value
        await self._status_history.add(
            ScreeningRuntimeStatusHistory(
                entity_type="ASSIGNMENT",
                entity_id=assignment.id,
                previous_status=previous,
                new_status=assignment.status,
                changed_by=replaced_by,
            )
        )

        new_assignment = ScreeningAssignment(
            template_version_id=new_template_version_id,
            patient_id=assignment.patient_id,
            dependant_id=assignment.dependant_id,
            source_type=assignment.source_type,
            source_reference_id=assignment.source_reference_id,
            provider_id=assignment.provider_id,
            service_id=assignment.service_id,
            institution_id=assignment.institution_id,
            required=assignment.required,
            completion_policy=assignment.completion_policy,
            status=AssignmentStatus.PENDING.value,
            due_at=assignment.due_at,
            maximum_attempts=assignment.maximum_attempts,
            created_by=replaced_by,
        )
        await self._assignments.add(new_assignment)
        await self._outbox.enqueue(
            ScreeningRuntimeEvent.ASSIGNMENT_REPLACED,
            {
                "oldAssignmentId": str(assignment.id),
                "newAssignmentId": str(new_assignment.id),
                "patientId": str(assignment.patient_id),
            },
            aggregate_id=assignment.id,
        )
        return new_assignment

    async def expire_due_assignments(self, *, now: datetime.datetime) -> int:
        due = await self._assignments.list_due_for_expiry(now=now)
        for assignment in due:
            previous = assignment.status
            assignment.status = AssignmentStatus.EXPIRED.value
            await self._status_history.add(
                ScreeningRuntimeStatusHistory(
                    entity_type="ASSIGNMENT",
                    entity_id=assignment.id,
                    previous_status=previous,
                    new_status=assignment.status,
                )
            )
            await self._outbox.enqueue(
                ScreeningRuntimeEvent.ASSIGNMENT_EXPIRED,
                {"assignmentId": str(assignment.id), "patientId": str(assignment.patient_id)},
                aggregate_id=assignment.id,
            )
        await self._assignments.flush()
        return len(due)

    async def notify_due_soon(self, *, now: datetime.datetime, window: datetime.timedelta) -> int:
        rows = await self._assignments.list_due_soon(now=now, window=window)
        for assignment in rows:
            assignment.due_soon_notified_at = now
            await self._outbox.enqueue(
                "ScreeningAssignmentDueSoon",
                {
                    "assignmentId": str(assignment.id),
                    "notificationCommand": "SCREENING_DUE_SOON",
                    "channel": "EMAIL",
                    "recipientUserId": str(assignment.patient_id),
                },
                aggregate_id=assignment.id,
            )
        await self._assignments.flush()
        return len(rows)

    async def notify_overdue(self, *, now: datetime.datetime) -> int:
        rows = await self._assignments.list_overdue(now=now)
        for assignment in rows:
            assignment.overdue_notified_at = now
            await self._outbox.enqueue(
                "ScreeningAssignmentOverdue",
                {
                    "assignmentId": str(assignment.id),
                    "notificationCommand": "SCREENING_OVERDUE",
                    "channel": "EMAIL",
                    "recipientUserId": str(assignment.patient_id),
                },
                aggregate_id=assignment.id,
            )
        await self._assignments.flush()
        return len(rows)
