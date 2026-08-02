"""Consultation clinical observations (spec section 17.3)."""

from __future__ import annotations

import datetime
import uuid

from app.modules.consultations.domain.events import ConsultationEvent
from app.modules.consultations.domain.exceptions import ConsultationError
from app.modules.consultations.domain.models import ConsultationObservation
from app.modules.consultations.domain.repositories import (
    ConsultationRepository,
    ObservationRepository,
    OutboxRepository,
)

_VALUE_FIELDS = {"NUMERIC": "numeric_value", "TEXT": "text_value", "BOOLEAN": "boolean_value", "CODED": "coded_value"}


class ObservationService:
    def __init__(
        self,
        consultation_repo: ConsultationRepository,
        observation_repo: ObservationRepository,
        outbox_repo: OutboxRepository,
    ) -> None:
        self._consultations = consultation_repo
        self._observations = observation_repo
        self._outbox = outbox_repo

    async def list_for_consultation(self, consultation_id: uuid.UUID) -> list[ConsultationObservation]:
        return await self._observations.list_for_consultation(consultation_id)

    async def add(
        self,
        consultation_id: uuid.UUID,
        *,
        provider_id: uuid.UUID,
        code_system: str | None,
        code_system_version: str | None,
        code: str | None,
        display: str,
        value_type: str,
        numeric_value: float | None,
        text_value: str | None,
        boolean_value: bool | None,
        coded_value: dict | None,
        unit_code: str | None,
        source: str,
        source_reference: uuid.UUID | None,
        measured_at: datetime.datetime,
    ) -> ConsultationObservation:
        consultation = await self._consultations.get_by_id(consultation_id)
        if consultation is None:
            raise ConsultationError.for_code("CONSULTATION_NOT_FOUND")
        if consultation.provider_id != provider_id:
            raise ConsultationError.for_code("CONSULTATION_PROVIDER_NOT_AUTHORISED")

        if value_type not in _VALUE_FIELDS:
            raise ConsultationError.for_code("CONSULTATION_OBSERVATION_INVALID")
        values = {"NUMERIC": numeric_value, "TEXT": text_value, "BOOLEAN": boolean_value, "CODED": coded_value}
        provided = [k for k, v in values.items() if v is not None]
        if provided != [value_type]:
            raise ConsultationError.for_code(
                "CONSULTATION_OBSERVATION_INVALID",
                "Exactly one value representation must match the declared value type.",
            )
        if source == "SCREENING_IMPORTED" and source_reference is None:
            raise ConsultationError.for_code(
                "CONSULTATION_OBSERVATION_INVALID", "A screening-imported observation requires a source reference."
            )

        observation = ConsultationObservation(
            consultation_id=consultation_id,
            recorded_by_provider_id=provider_id,
            code_system=code_system,
            code_system_version=code_system_version,
            code=code,
            display=display,
            value_type=value_type,
            numeric_value=numeric_value,
            text_value=text_value,
            boolean_value=boolean_value,
            coded_value=coded_value,
            unit_code=unit_code,
            source=source,
            source_reference=source_reference,
            measured_at=measured_at,
        )
        await self._observations.add(observation)
        await self._outbox.enqueue(
            ConsultationEvent.OBSERVATION_RECORDED,
            {"consultationId": str(consultation_id), "observationId": str(observation.id)},
            aggregate_id=consultation_id,
            aggregate_version=consultation.version,
        )
        return observation
