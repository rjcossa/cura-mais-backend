"""Back-office administration (spec section 12): search, retry, and
administrative escalation. Administrative users must not make clinical
decisions unless they hold an authorised clinical role (spec section 4
principle — enforced by `has_clinical_role` gating any priority/booking
override in `escalate`).

Also hosts `simulate_response_submitted`, the MVP stand-in for the
missing Agent 2 `ScreeningResponseSubmitted` event publisher — the same
"back-office endpoint stands in for a missing upstream publisher"
pattern `app.modules.appointments.application.payment_event_service` /
`consultation_event_service` already established for their own missing
Payments/Consultation modules.
"""

from __future__ import annotations

import datetime
import uuid
from typing import Any

from app.modules.screening.application.evaluation_service import EvaluationService
from app.modules.screening.domain.definitions import ResponseSnapshot
from app.modules.screening.domain.enums import OutcomeSourceType, OutcomeType
from app.modules.screening.domain.exceptions import ScreeningError
from app.modules.screening.domain.models import (
    ScreeningEvaluation,
    ScreeningEvaluationStatusHistory,
    ScreeningOutcome,
)
from app.modules.screening.domain.repositories import (
    EvaluationRepository,
    OutboxRepository,
    OutcomeRepository,
    StatusHistoryRepository,
)
from app.modules.screening.infrastructure.responses_adapter import MockResponseSnapshotAdapter


class BackOfficeService:
    def __init__(
        self,
        evaluation_repo: EvaluationRepository,
        status_history_repo: StatusHistoryRepository,
        outcome_repo: OutcomeRepository,
        outbox_repo: OutboxRepository,
        evaluation_service: EvaluationService,
        responses: MockResponseSnapshotAdapter,
    ) -> None:
        self._evaluations = evaluation_repo
        self._status_history = status_history_repo
        self._outcomes = outcome_repo
        self._outbox = outbox_repo
        self._evaluation_service = evaluation_service
        self._responses = responses

    async def search(
        self,
        *,
        status: str | None = None,
        priority: str | None = None,
        provider_review_required: bool | None = None,
        provider_id: uuid.UUID | None = None,
        patient_id: uuid.UUID | None = None,
        date_from: datetime.datetime | None = None,
        date_to: datetime.datetime | None = None,
        page: int = 0,
        size: int = 20,
    ) -> tuple[list[ScreeningEvaluation], int]:
        return await self._evaluations.search(
            status=status,
            priority=priority,
            provider_review_required=provider_review_required,
            provider_id=provider_id,
            patient_id=patient_id,
            date_from=date_from,
            date_to=date_to,
            page=page,
            size=size,
        )

    async def get_evaluation(self, evaluation_id: uuid.UUID) -> ScreeningEvaluation:
        evaluation = await self._evaluations.get_by_id(evaluation_id)
        if evaluation is None:
            raise ScreeningError.for_code("SCREENING_EVALUATION_NOT_FOUND")
        return evaluation

    async def retry(self, evaluation_id: uuid.UUID) -> ScreeningEvaluation:
        return await self._evaluation_service.retry_failed_evaluation(evaluation_id)

    async def escalate(
        self,
        evaluation_id: uuid.UUID,
        actor_user_id: uuid.UUID,
        *,
        comments: str,
        override_priority: str | None,
        override_booking_eligibility: str | None,
        has_clinical_role: bool,
    ) -> ScreeningEvaluation:
        evaluation = await self._evaluations.get_by_id_for_update(evaluation_id)
        if evaluation is None:
            raise ScreeningError.for_code("SCREENING_EVALUATION_NOT_FOUND")
        if (override_priority or override_booking_eligibility) and not has_clinical_role:
            raise ScreeningError.for_code("SCREENING_ESCALATION_NOT_CLINICAL")

        await self._status_history.add(
            ScreeningEvaluationStatusHistory(
                evaluation_id=evaluation.id,
                previous_status=evaluation.status,
                new_status=evaluation.status,
                changed_by=actor_user_id,
                reason_code="ADMINISTRATIVE_ESCALATION",
                comments=comments,
            )
        )

        if override_priority:
            evaluation.overall_priority = override_priority
            await self._outcomes.add(
                ScreeningOutcome(
                    evaluation_id=evaluation.id,
                    outcome_type=OutcomeType.TRIAGE_PRIORITY.value,
                    outcome_code=override_priority,
                    outcome_value={"priority": override_priority},
                    source_type=OutcomeSourceType.ADMINISTRATIVE.value,
                    source_reference=str(actor_user_id),
                )
            )
        if override_booking_eligibility:
            evaluation.booking_eligibility = override_booking_eligibility
            await self._outcomes.add(
                ScreeningOutcome(
                    evaluation_id=evaluation.id,
                    outcome_type=OutcomeType.BOOKING_ELIGIBILITY.value,
                    outcome_code=override_booking_eligibility,
                    outcome_value={"bookingEligibility": override_booking_eligibility},
                    source_type=OutcomeSourceType.ADMINISTRATIVE.value,
                    source_reference=str(actor_user_id),
                )
            )

        return evaluation

    async def simulate_response_submitted(
        self,
        *,
        event_id: uuid.UUID,
        response_snapshot_id: uuid.UUID,
        template_version_id: uuid.UUID,
        patient_id: uuid.UUID,
        dependant_id: uuid.UUID | None,
        provider_id: uuid.UUID | None,
        service_id: uuid.UUID | None,
        appointment_id: uuid.UUID | None,
        answers: dict[str, Any],
        expected_definition_checksum: str | None,
    ) -> ScreeningEvaluation:
        self._responses.register_snapshot(
            ResponseSnapshot(
                snapshot_id=response_snapshot_id,
                template_version_id=template_version_id,
                patient_id=patient_id,
                answers=answers,
                expected_definition_checksum=expected_definition_checksum,
                dependant_id=dependant_id,
            )
        )
        return await self._evaluation_service.evaluate_response(
            event_id=event_id,
            response_snapshot_id=response_snapshot_id,
            template_version_id=template_version_id,
            patient_id=patient_id,
            dependant_id=dependant_id,
            provider_id=provider_id,
            service_id=service_id,
            appointment_id=appointment_id,
        )
