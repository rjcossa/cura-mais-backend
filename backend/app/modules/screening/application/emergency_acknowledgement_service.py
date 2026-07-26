"""Emergency acknowledgement (spec section 10)."""

from __future__ import annotations

import uuid

from app.modules.screening.domain.events import ScreeningEvent
from app.modules.screening.domain.exceptions import ScreeningError
from app.modules.screening.domain.models import ScreeningEmergencyAcknowledgement, ScreeningEvaluation
from app.modules.screening.domain.repositories import (
    EmergencyAcknowledgementRepository,
    EvaluationRepository,
    OutboxRepository,
)
from app.modules.screening.infrastructure.identity_adapter import IdentityPort

_DEFAULT_SELECTED_ACTION = "SEEK_EMERGENCY_HELP"


class EmergencyAcknowledgementService:
    def __init__(
        self,
        ack_repo: EmergencyAcknowledgementRepository,
        evaluation_repo: EvaluationRepository,
        outbox_repo: OutboxRepository,
        identity: IdentityPort,
    ) -> None:
        self._acks = ack_repo
        self._evaluations = evaluation_repo
        self._outbox = outbox_repo
        self._identity = identity

    async def acknowledge(
        self,
        evaluation_id: uuid.UUID,
        acknowledging_user_id: uuid.UUID,
        *,
        acknowledged: bool,
        selected_action: str | None,
        displayed_emergency_contact_code: str | None,
        ip_address: str | None,
        user_agent: str | None,
    ) -> tuple[ScreeningEmergencyAcknowledgement, ScreeningEvaluation]:
        evaluation = await self._evaluations.get_by_id(evaluation_id)
        if evaluation is None:
            raise ScreeningError.for_code("SCREENING_EVALUATION_NOT_FOUND")

        # Spec section 10: "Only the patient or authorised respondent may
        # acknowledge" — see `IdentityAdapter.can_user_acknowledge`'s
        # docstring for the current self-only limitation.
        if not await self._identity.can_user_acknowledge(acknowledging_user_id, evaluation.patient_id):
            raise ScreeningError.for_code("SCREENING_ACKNOWLEDGEMENT_NOT_PERMITTED")
        if not evaluation.emergency_acknowledgement_required:
            raise ScreeningError.for_code("SCREENING_EMERGENCY_ACKNOWLEDGEMENT_NOT_REQUIRED")

        existing = await self._acks.list_for_evaluation(evaluation_id)
        if existing:
            raise ScreeningError.for_code("SCREENING_EMERGENCY_ACKNOWLEDGEMENT_ALREADY_RECORDED")

        # The exact guidance version displayed must be stored (spec
        # section 10) — `evaluation_engine_version` pins exactly which
        # engine/definition version produced the guidance shown to the
        # patient at acknowledgement time.
        ack = ScreeningEmergencyAcknowledgement(
            evaluation_id=evaluation_id,
            acknowledged_by_user_id=acknowledging_user_id,
            respondent_type="PATIENT",
            selected_action=selected_action or _DEFAULT_SELECTED_ACTION,
            guidance_code=displayed_emergency_contact_code or selected_action or _DEFAULT_SELECTED_ACTION,
            guidance_version=evaluation.evaluation_engine_version,
            ip_address=ip_address,
            user_agent=user_agent,
        )
        await self._acks.add(ack)

        # Booking remains blocked when the evaluation requires it —
        # acknowledgement never mutates `booking_eligibility` (spec
        # section 10: "Acknowledgement does not mean the emergency is
        # resolved... booking remains blocked when the evaluation
        # requires it. Notification/escalation policies run
        # independently of acknowledgement.").
        await self._outbox.enqueue(
            ScreeningEvent.EMERGENCY_ACKNOWLEDGED,
            {"evaluationId": str(evaluation.id), "acknowledgementId": str(ack.id), "acknowledged": acknowledged},
            aggregate_id=evaluation.id,
        )

        return ack, evaluation
