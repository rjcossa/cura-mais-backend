"""Measurement recording (Nutrition spec 13.4-13.6).

`measured_timezone` isn't a field in spec 13.4/13.5's own request
examples (only `measuredAt` as an offset-aware ISO instant) — it's
defaulted from `engagement.patient_timezone` (always present, since
engagement creation requires it) rather than asking the caller to repeat
it on every measurement.

No `correctMeasurement` here — spec section 13's public API list
(13.1-13.8) has no measurement-correction endpoint (only create and
list); the internal `NutritionMeasurementService.correctMeasurement`
(spec 19.5) has no corresponding public route yet.
"""

from __future__ import annotations

import datetime
import uuid
from decimal import Decimal

from app.modules.nutrition.application import access
from app.modules.nutrition.domain import units
from app.modules.nutrition.domain.events import NutritionEvent
from app.modules.nutrition.domain.exceptions import NutritionError
from app.modules.nutrition.domain.models import NutritionAuditEvent, NutritionMeasurement
from app.modules.nutrition.domain.repositories import (
    NutritionAuditRepository,
    NutritionEngagementMemberRepository,
    NutritionEngagementRepository,
    NutritionMeasurementRepository,
    OutboxRepository,
)


class NutritionMeasurementService:
    def __init__(
        self,
        measurements: NutritionMeasurementRepository,
        engagements: NutritionEngagementRepository,
        members: NutritionEngagementMemberRepository,
        audit: NutritionAuditRepository,
        outbox: OutboxRepository,
    ) -> None:
        self._measurements = measurements
        self._engagements = engagements
        self._members = members
        self._audit = audit
        self._outbox = outbox

    async def record_professional(
        self,
        engagement_id: uuid.UUID,
        *,
        actor_user_id: uuid.UUID,
        measurement_type: str,
        value: Decimal,
        unit_code: str,
        measured_at: datetime.datetime,
        method_code: str | None,
        verification_status: str,
        goal_id: uuid.UUID | None,
    ) -> NutritionMeasurement:
        engagement = await self._require_engagement(engagement_id)
        access.require_primary_nutritionist(engagement, actor_user_id)
        measurement = await self._build(
            engagement,
            measurement_type=measurement_type,
            value=value,
            unit_code=unit_code,
            measured_at=measured_at,
            method_code=method_code,
            source_type="NUTRITIONIST_MEASURED",
            verification_status=verification_status,
            goal_id=goal_id,
            recorded_by_user_id=None,
            recorded_by_provider_id=engagement.primary_nutritionist_provider_id,
        )
        await self._save(measurement, engagement, actor_user_id)
        return measurement

    async def submit_patient(
        self,
        engagement_id: uuid.UUID,
        *,
        actor_user_id: uuid.UUID,
        measurement_type: str,
        value: Decimal,
        unit_code: str,
        measured_at: datetime.datetime,
        goal_id: uuid.UUID | None,
    ) -> NutritionMeasurement:
        engagement = await self._require_engagement(engagement_id)
        if not access.is_patient(engagement, actor_user_id):
            raise NutritionError.for_code("NUTRITION_ENGAGEMENT_NOT_FOUND")
        measurement = await self._build(
            engagement,
            measurement_type=measurement_type,
            value=value,
            unit_code=unit_code,
            measured_at=measured_at,
            method_code=None,
            source_type="CLIENT_REPORTED",
            verification_status="UNVERIFIED",
            goal_id=goal_id,
            recorded_by_user_id=actor_user_id,
            recorded_by_provider_id=None,
        )
        await self._save(measurement, engagement, actor_user_id)
        return measurement

    async def list_for_engagement(
        self,
        engagement_id: uuid.UUID,
        *,
        actor_user_id: uuid.UUID,
        measurement_type: str | None = None,
        date_from: datetime.datetime | None = None,
        date_to: datetime.datetime | None = None,
        source_type: str | None = None,
    ) -> list[NutritionMeasurement]:
        engagement = await self._require_engagement(engagement_id)
        await access.require_read_access(engagement, self._members, actor_user_id)
        return await self._measurements.list_for_engagement(
            engagement_id,
            measurement_type=measurement_type,
            date_from=date_from,
            date_to=date_to,
            source_type=source_type,
        )

    # --- internal helpers ----------------------------------------------

    async def _build(
        self,
        engagement,
        *,
        measurement_type: str,
        value: Decimal,
        unit_code: str,
        measured_at: datetime.datetime,
        method_code: str | None,
        source_type: str,
        verification_status: str,
        goal_id: uuid.UUID | None,
        recorded_by_user_id: uuid.UUID | None,
        recorded_by_provider_id: uuid.UUID | None,
    ) -> NutritionMeasurement:
        if engagement.status != "ACTIVE":
            raise NutritionError.for_code("NUTRITION_ENGAGEMENT_NOT_ACTIVE")

        converted = units.convert(measurement_type, value, unit_code)
        if converted is None:
            raise NutritionError.for_code("NUTRITION_MEASUREMENT_UNIT_INCOMPATIBLE")
        canonical_value, canonical_unit_code = converted

        return NutritionMeasurement(
            engagement_id=engagement.id,
            patient_id=engagement.patient_id,
            dependant_id=None,
            goal_id=goal_id,
            measurement_type=measurement_type,
            original_value=value,
            original_unit_code=unit_code,
            canonical_value=canonical_value,
            canonical_unit_code=canonical_unit_code,
            method_code=method_code,
            source_type=source_type,
            verification_status=verification_status,
            measured_at=measured_at,
            measured_timezone=engagement.patient_timezone,
            recorded_by_user_id=recorded_by_user_id,
            recorded_by_provider_id=recorded_by_provider_id,
        )

    async def _save(self, measurement: NutritionMeasurement, engagement, actor_user_id: uuid.UUID) -> None:
        await self._measurements.add(measurement)
        await self._audit.add(
            NutritionAuditEvent(
                event_type="NUTRITION_MEASUREMENT_RECORD",
                action="NUTRITION_MEASUREMENT_RECORD",
                actor_user_id=actor_user_id,
                engagement_id=engagement.id,
                patient_id=engagement.patient_id,
                subject_type="NUTRITION_MEASUREMENT",
                subject_id=measurement.id,
                outcome="SUCCESS",
                reason_code=measurement.measurement_type,
            )
        )
        await self._outbox.enqueue(
            NutritionEvent.MEASUREMENT_RECORDED,
            {
                "measurementId": str(measurement.id),
                "engagementId": str(engagement.id),
                "measurementType": measurement.measurement_type,
                "sourceType": measurement.source_type,
            },
            aggregate_id=measurement.id,
            aggregate_type="NutritionMeasurement",
        )

    async def _require_engagement(self, engagement_id: uuid.UUID):
        engagement = await self._engagements.get_by_id(engagement_id)
        if engagement is None:
            raise NutritionError.for_code("NUTRITION_ENGAGEMENT_NOT_FOUND")
        return engagement
