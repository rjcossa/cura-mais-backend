"""Advisory-target calculation, review, and reproduction (Nutrition spec
13.7, 13.8, 19.6, 21.6).

This service is the bridge between three things that already existed
separately: the pure formulas in `domain/calculations.py`, the real
measurements in `nutrition_measurements`, and the engagement-scoped
authorisation in `application/access.py`. Its job is input resolution,
persistence, and the review state machine — never arithmetic, which stays
in the domain module so it can be reproduced and unit-tested without a
database.

Three decisions worth knowing before changing anything here:

**Inputs come from real measurements, not from the request.** `weight_kg`,
`height_cm`, and `lean_mass_kg` are resolved from this engagement's own
`nutrition_measurements` rows, in canonical units (kg/cm — the conversion
already happened at recording time in `domain/units.py`). The caller may
pin exact rows with `input_measurement_ids`; otherwise the most recent
measurement of each needed type is used. Either way the measurement ids
land in `input_snapshot`, satisfying spec 31.8's "formula/version and input
IDs are stored". What the caller *does* supply directly is demographics
(age, sex) and policy dials (activity factor, grams per kilogram, goal
adjustment) — the former because Identity has no such fields, the latter
because they are per-patient professional judgement with no policy table to
read them from.

**Chained calculations read prior records, not recomputed values.** TDEE
consumes the engagement's latest usable `BMR` record; `ENERGY_TARGET`
consumes the latest `TDEE`; `FAT_TARGET` consumes `ENERGY_TARGET` plus the
latest protein and carbohydrate targets. This is what makes a professional
override actually take effect downstream — override the BMR and the next
TDEE uses the overridden number — and it is why
`get_latest` deliberately excludes `REJECTED`/`SUPERSEDED`/failed records
but *includes* `OVERRIDDEN` ones. The alternative (recomputing the whole
chain in one call) would silently discard the override.

**A missing input is a stored `NOT_CALCULABLE` record, not an error.**
Spec 21.6 is explicit that missing inputs must not produce zero, and 26.2
gives `NUTRITION_CALCULATION_INPUT_MISSING` as an error code — but
returning only an error would leave no trace that a calculation was
attempted and why it couldn't complete. So the record is written with
`calculation_status=NOT_CALCULABLE`, `review_status=PENDING`, and the
missing input names in `result_snapshot`, and the endpoint returns it
successfully. The error code is still used, for the genuinely
client-fixable cases (an unapproved formula, an unsupported type, a bad
override).

Not built here: `calculateRecipeNutrition`/`calculatePlanNutrition` (spec
19.6) need a Food Catalogue adapter and the plan aggregate, neither of
which exists — see NUTRITION_MODULE_HANDOFF.md. Their calculation types are
declared in the CHECK constraint but never written.
"""

from __future__ import annotations

import datetime
import hashlib
import json
import uuid
from decimal import Decimal

from app.modules.nutrition.application import access
from app.modules.nutrition.domain import calculations
from app.modules.nutrition.domain.calculations import (
    CALCULATION_POLICY_VERSION,
    CalculationInputs,
    CalculationOutcome,
)
from app.modules.nutrition.domain.enums import (
    CALCULATION_REVIEW_REQUIRED_STATUSES,
    ActorType,
    CalculationReviewDecision,
    CalculationReviewStatus,
)
from app.modules.nutrition.domain.events import NutritionEvent
from app.modules.nutrition.domain.exceptions import NutritionError
from app.modules.nutrition.domain.models import (
    NutritionAuditEvent,
    NutritionCalculationRecord,
    NutritionEngagement,
)

# Which measurement type supplies which formula input. Measurements are
# already stored in canonical units (kg/cm) by `domain/units.py`, so no
# conversion happens here — reading `canonical_value` is the whole point of
# that column existing.
_MEASUREMENT_INPUTS: dict[str, str] = {
    "weight_kg": "WEIGHT",
    "height_cm": "HEIGHT",
    "lean_mass_kg": "LEAN_MASS",
}

# Which earlier calculation type each chained formula input reads from.
_CHAINED_INPUTS: dict[str, str] = {
    "bmr_kcal": "BMR",
    "tdee_kcal": "TDEE",
    "energy_target_kcal": "ENERGY_TARGET",
    "protein_g": "PROTEIN_TARGET",
    "carbohydrate_g": "CARBOHYDRATE_TARGET",
}

# `calculation_type` -> the formula used when the caller names no method.
# BMR has no default: choosing between Mifflin-St Jeor, Harris-Benedict, and
# Katch-McArdle is a clinical decision with different input requirements, and
# picking one silently would hide that from the professional making it.
_DEFAULT_FORMULA: dict[str, str] = {
    "BMI": "BMI",
    "TDEE": "TDEE",
    "ENERGY_TARGET": "ENERGY_TARGET",
    "PROTEIN_TARGET": "PROTEIN_TARGET",
    "CARBOHYDRATE_TARGET": "CARBOHYDRATE_TARGET",
    "FAT_TARGET": "FAT_TARGET",
    "HYDRATION_TARGET": "HYDRATION_TARGET",
}

_SUBJECT_TYPE = "NUTRITION_ENGAGEMENT"


def _input_hash(snapshot: dict) -> str:
    """Stable hash of the input snapshot (spec 23.8's `input_hash`).

    `sort_keys` plus `separators` makes the encoding canonical, so the same
    inputs always hash the same regardless of dict ordering — otherwise the
    hash couldn't be used to recognise an identical re-run.
    """
    encoded = json.dumps(snapshot, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


class NutritionCalculationService:
    def __init__(self, engagements, members, measurements, calculations_repo, audit, outbox) -> None:
        self._engagements = engagements
        self._members = members
        self._measurements = measurements
        self._calculations = calculations_repo
        self._audit = audit
        self._outbox = outbox

    # --- calculate ----------------------------------------------------------

    async def calculate(
        self,
        engagement_id: uuid.UUID,
        *,
        actor_user_id: uuid.UUID,
        calculation_type: str,
        method: str | None,
        input_measurement_ids: list[uuid.UUID],
        age_years: Decimal | None,
        biological_sex: str | None,
        activity_factor: Decimal | None,
        goal_energy_adjustment_kcal: Decimal | None,
        grams_per_kg: Decimal | None,
        millilitres_per_kg: Decimal | None,
        now: datetime.datetime,
    ) -> NutritionCalculationRecord:
        engagement = await self._require_engagement(engagement_id)
        # Read access first, then the narrower write check — the module's
        # established 404-before-403 ordering (see the engagement service and
        # NUTRITION_MODULE_HANDOFF.md's decision 8). An *unrelated*
        # nutritionist gets 404 and never learns the engagement exists; a
        # related-but-lesser care-team member gets the 403 below, which is
        # the genuinely informative answer for them.
        await access.require_read_access(engagement, self._members, actor_user_id)
        access.require_primary_nutritionist(engagement, actor_user_id)

        formula_code = self._resolve_formula(calculation_type, method)
        formula = calculations.FORMULAS[formula_code]

        inputs, measurement_refs = await self._resolve_inputs(
            engagement,
            formula=formula,
            input_measurement_ids=input_measurement_ids,
            age_years=age_years,
            biological_sex=biological_sex,
            activity_factor=activity_factor,
            goal_energy_adjustment_kcal=goal_energy_adjustment_kcal,
            grams_per_kg=grams_per_kg,
            millilitres_per_kg=millilitres_per_kg,
        )
        outcome = calculations.evaluate(formula_code, inputs)

        snapshot = inputs.to_snapshot()
        # Kept beside the values rather than inside them so the hash covers
        # provenance too: the same weight sourced from a different
        # measurement row is not the same input.
        snapshot["_measurementRefs"] = {key: str(value) for key, value in measurement_refs.items()}

        record = NutritionCalculationRecord(
            engagement_id=engagement.id,
            subject_type=_SUBJECT_TYPE,
            subject_id=engagement.id,
            calculation_type=formula.calculation_type,
            formula_code=formula.code,
            formula_version=formula.version,
            policy_version=CALCULATION_POLICY_VERSION,
            input_snapshot=snapshot,
            input_hash=_input_hash(snapshot),
            assumptions_snapshot=outcome.assumptions,
            raw_result_value=outcome.raw_value,
            final_result_value=outcome.final_value,
            result_unit_code=outcome.unit_code,
            result_snapshot=outcome.result_snapshot(),
            rounding_strategy=outcome.rounding_strategy,
            calculation_status=outcome.status,
            warnings=outcome.warnings,
            safety_clamped=outcome.safety_clamped,
            review_status=self._initial_review_status(outcome),
            calculated_by_type=ActorType.PROVIDER.value,
            calculated_by_id=actor_user_id,
            calculated_at=now,
        )

        previous = await self._calculations.get_latest(engagement.id, calculation_type=formula.calculation_type)
        if previous is not None:
            record.supersedes_calculation_id = previous.id
        await self._calculations.add(record)
        if outcome.calculable:
            # Only a usable result supersedes its predecessors — a
            # NOT_CALCULABLE attempt must not invalidate a good earlier
            # number that downstream calculations are still reading.
            await self._calculations.supersede_open_of_type(
                engagement.id, calculation_type=formula.calculation_type, except_id=record.id
            )

        await self._audit_write("NUTRITION_CALCULATION_CREATE", actor_user_id, engagement, record)
        await self._outbox.enqueue(
            NutritionEvent.CALCULATION_COMPLETED,
            {
                "engagementId": str(engagement.id),
                "calculationId": str(record.id),
                "calculationType": record.calculation_type,
                "formulaCode": record.formula_code,
                "status": record.calculation_status,
                "safetyClamped": record.safety_clamped,
                "reviewStatus": record.review_status,
            },
            aggregate_id=engagement.id,
        )
        return record

    # --- review -------------------------------------------------------------

    async def review(
        self,
        calculation_id: uuid.UUID,
        *,
        actor_user_id: uuid.UUID,
        reviewer_provider_id: uuid.UUID | None,
        decision: str,
        override_value: Decimal | None,
        override_unit_code: str | None,
        override_reason_code: str | None,
        rationale: str | None,
        now: datetime.datetime,
    ) -> NutritionCalculationRecord:
        """Spec 13.8. `ACCEPT` / `ACCEPT_WITH_OVERRIDE` / `REJECT`.

        An override still has to pass the formula's own safety clamp (spec
        21.6: "Manual targets must still pass safety thresholds", and 31.8's
        "manual target or override still passes safety validation"). That is
        the one place a professional's judgement is *not* the final word —
        overriding an energy target to 400 kcal/day is refused outright
        rather than clamped, because silently clamping an explicit
        professional instruction would be worse than rejecting it.
        """
        record = await self._calculations.get_by_id_for_update(calculation_id)
        if record is None:
            raise NutritionError.for_code("NUTRITION_CALCULATION_NOT_FOUND")

        engagement = await self._require_engagement(record.engagement_id)
        await access.require_read_access(engagement, self._members, actor_user_id)
        access.require_primary_nutritionist(engagement, actor_user_id)

        if record.review_status not in {
            CalculationReviewStatus.NOT_REQUIRED.value,
            CalculationReviewStatus.PENDING.value,
        }:
            raise NutritionError.for_code("NUTRITION_CALCULATION_ALREADY_REVIEWED")

        if decision == CalculationReviewDecision.ACCEPT.value:
            record.review_status = CalculationReviewStatus.ACCEPTED.value
        elif decision == CalculationReviewDecision.REJECT.value:
            record.review_status = CalculationReviewStatus.REJECTED.value
        elif decision == CalculationReviewDecision.ACCEPT_WITH_OVERRIDE.value:
            if override_value is None or not override_reason_code:
                raise NutritionError.for_code("NUTRITION_CALCULATION_OVERRIDE_INVALID")
            self._assert_override_within_safe_range(record, override_value)
            record.review_status = CalculationReviewStatus.OVERRIDDEN.value
            record.override_value = override_value
            record.override_unit_code = override_unit_code or record.result_unit_code
            record.override_reason_code = override_reason_code
            record.override_rationale_encrypted = rationale
            record.overridden_by = actor_user_id
            record.overridden_at = now
            # The override becomes the operative value, so downstream
            # chained calculations pick it up through `final_result_value`
            # without every consumer having to know about overrides. The
            # pre-override number stays in `raw_result_value` and in
            # `result_snapshot`.
            record.final_result_value = override_value
        else:
            raise NutritionError.for_code("NUTRITION_CALCULATION_OVERRIDE_INVALID", message="Unknown review decision.")

        record.reviewed_by_user_id = actor_user_id
        record.reviewed_by_provider_id = reviewer_provider_id
        record.reviewed_at = now
        record.result_snapshot = {
            **record.result_snapshot,
            "reviewStatus": record.review_status,
            "reviewedAt": now.isoformat(),
            "operativeValue": str(record.final_result_value) if record.final_result_value is not None else None,
            "manuallyOverridden": record.review_status == CalculationReviewStatus.OVERRIDDEN.value,
        }

        await self._audit_write("NUTRITION_CALCULATION_REVIEW", actor_user_id, engagement, record)
        await self._outbox.enqueue(
            NutritionEvent.CALCULATION_OVERRIDDEN
            if record.review_status == CalculationReviewStatus.OVERRIDDEN.value
            else NutritionEvent.CALCULATION_REVIEWED,
            {
                "engagementId": str(engagement.id),
                "calculationId": str(record.id),
                "reviewStatus": record.review_status,
                "decision": decision,
            },
            aggregate_id=engagement.id,
        )
        return record

    def _assert_override_within_safe_range(self, record: NutritionCalculationRecord, value: Decimal) -> None:
        formula = calculations.FORMULAS.get(record.formula_code)
        clamp = formula.clamp if formula is not None else None
        if clamp is None:
            return
        if (clamp.minimum is not None and value < clamp.minimum) or (
            clamp.maximum is not None and value > clamp.maximum
        ):
            raise NutritionError.for_code(
                "NUTRITION_CALCULATION_OVERRIDE_UNSAFE",
                details={
                    "overrideValue": str(value),
                    "safeMinimum": str(clamp.minimum) if clamp.minimum is not None else None,
                    "safeMaximum": str(clamp.maximum) if clamp.maximum is not None else None,
                    "unitCode": record.result_unit_code,
                },
            )

    # --- reproduce ----------------------------------------------------------

    async def reproduce(
        self, calculation_id: uuid.UUID, *, actor_user_id: uuid.UUID
    ) -> tuple[NutritionCalculationRecord, CalculationOutcome]:
        """Re-runs a stored calculation from its own `input_snapshot` and
        checks it still produces the recorded raw result (spec 19.6's
        `reproduceCalculation`, spec 31.8's "reproduction from the stored
        snapshot yields the same result").

        This is a read-only verification, not a new record — the point is to
        prove the stored result is still explainable, so writing a fresh row
        would defeat it. Compares `raw_result_value` rather than
        `final_result_value` because the latter can carry a professional
        override, which no formula could ever reproduce.

        A mismatch means a formula body changed without its version being
        bumped, which is a real defect rather than a data problem — hence a
        409 with both numbers, not a silent correction.
        """
        record = await self._calculations.get_by_id(calculation_id)
        if record is None:
            raise NutritionError.for_code("NUTRITION_CALCULATION_NOT_FOUND")
        engagement = await self._require_engagement(record.engagement_id)
        await access.require_read_access(engagement, self._members, actor_user_id)

        snapshot = {key: value for key, value in record.input_snapshot.items() if not key.startswith("_")}
        outcome = calculations.evaluate(record.formula_code, CalculationInputs.from_snapshot(snapshot))

        recorded_raw = None if record.raw_result_value is None else Decimal(str(record.raw_result_value))
        if outcome.status != record.calculation_status or outcome.raw_value != recorded_raw:
            raise NutritionError.for_code(
                "NUTRITION_CALCULATION_NOT_REPRODUCIBLE",
                details={
                    "recordedStatus": record.calculation_status,
                    "recomputedStatus": outcome.status,
                    "recordedRawValue": str(recorded_raw) if recorded_raw is not None else None,
                    "recomputedRawValue": str(outcome.raw_value) if outcome.raw_value is not None else None,
                    "formulaCode": record.formula_code,
                    "formulaVersion": record.formula_version,
                },
            )
        return record, outcome

    # --- reads --------------------------------------------------------------

    async def get_for_actor(self, calculation_id: uuid.UUID, *, actor_user_id: uuid.UUID) -> NutritionCalculationRecord:
        record = await self._calculations.get_by_id(calculation_id)
        if record is None:
            raise NutritionError.for_code("NUTRITION_CALCULATION_NOT_FOUND")
        engagement = await self._require_engagement(record.engagement_id)
        await access.require_read_access(engagement, self._members, actor_user_id)
        return record

    async def list_for_engagement(
        self, engagement_id: uuid.UUID, *, actor_user_id: uuid.UUID, calculation_type: str | None
    ) -> list[NutritionCalculationRecord]:
        engagement = await self._require_engagement(engagement_id)
        await access.require_read_access(engagement, self._members, actor_user_id)
        return await self._calculations.list_for_engagement(engagement_id, calculation_type=calculation_type)

    async def macro_reconciliation(
        self, engagement_id: uuid.UUID, *, actor_user_id: uuid.UUID
    ) -> dict:
        """Checks that the engagement's current protein/carbohydrate/fat
        targets account for its energy target within tolerance (spec 21.6).

        Reported rather than enforced: the residual only goes out of
        tolerance when the fat clamp fired, and that is information a
        nutritionist needs, not a reason to refuse to show them their own
        targets.
        """
        engagement = await self._require_engagement(engagement_id)
        await access.require_read_access(engagement, self._members, actor_user_id)

        latest = {}
        for calculation_type in ("ENERGY_TARGET", "PROTEIN_TARGET", "CARBOHYDRATE_TARGET", "FAT_TARGET"):
            latest[calculation_type] = await self._calculations.get_latest(
                engagement_id, calculation_type=calculation_type
            )
        missing = [name for name, record in latest.items() if record is None]
        if missing:
            return {"reconcilable": False, "missing": missing}

        residual = calculations.macro_energy_residual(
            energy_target_kcal=Decimal(str(latest["ENERGY_TARGET"].final_result_value)),
            protein_g=Decimal(str(latest["PROTEIN_TARGET"].final_result_value)),
            carbohydrate_g=Decimal(str(latest["CARBOHYDRATE_TARGET"].final_result_value)),
            fat_g=Decimal(str(latest["FAT_TARGET"].final_result_value)),
        )
        return {
            "reconcilable": True,
            "residualKcal": str(residual),
            "toleranceKcal": str(calculations.MACRO_ENERGY_TOLERANCE_KCAL),
            "withinTolerance": abs(residual) <= calculations.MACRO_ENERGY_TOLERANCE_KCAL,
            "calculationIds": {name: str(record.id) for name, record in latest.items()},
        }

    # --- internals ----------------------------------------------------------

    def _resolve_formula(self, calculation_type: str, method: str | None) -> str:
        """Spec 21.6: "Formula choice must be approved configuration, not
        arbitrary client input." The client names a method; this maps it onto
        the `FORMULAS` allowlist and rejects anything else, and additionally
        rejects a method whose own `calculation_type` disagrees with the
        requested one (so `calculationType=BMI, method=TDEE` can't produce a
        record mislabelled as a BMI).
        """
        if method:
            candidate = method if method in calculations.FORMULAS else f"BMR_{method}"
            formula = calculations.FORMULAS.get(candidate)
            if formula is None:
                raise NutritionError.for_code(
                    "NUTRITION_CALCULATION_FORMULA_NOT_APPROVED",
                    details={"method": method, "approvedMethods": sorted(calculations.FORMULAS)},
                )
            if formula.calculation_type != calculation_type:
                raise NutritionError.for_code(
                    "NUTRITION_CALCULATION_FORMULA_NOT_APPROVED",
                    message=f"{formula.code} produces a {formula.calculation_type}, not a {calculation_type}.",
                    details={"method": method, "calculationType": calculation_type},
                )
            return formula.code

        default = _DEFAULT_FORMULA.get(calculation_type)
        if default is None:
            raise NutritionError.for_code(
                "NUTRITION_CALCULATION_TYPE_NOT_SUPPORTED",
                message=(
                    f"{calculation_type} needs an explicit method."
                    if calculation_type == "BMR"
                    else f"{calculation_type} is not calculable in this build."
                ),
                details={"calculationType": calculation_type, "supportedTypes": sorted(_DEFAULT_FORMULA) + ["BMR"]},
            )
        return default

    async def _resolve_inputs(
        self,
        engagement: NutritionEngagement,
        *,
        formula,
        input_measurement_ids: list[uuid.UUID],
        age_years: Decimal | None,
        biological_sex: str | None,
        activity_factor: Decimal | None,
        goal_energy_adjustment_kcal: Decimal | None,
        grams_per_kg: Decimal | None,
        millilitres_per_kg: Decimal | None,
    ) -> tuple[CalculationInputs, dict[str, uuid.UUID]]:
        inputs = CalculationInputs(
            age_years=age_years,
            biological_sex=biological_sex.upper() if biological_sex else None,
            activity_factor=activity_factor,
            goal_energy_adjustment_kcal=goal_energy_adjustment_kcal,
            grams_per_kg=grams_per_kg,
            millilitres_per_kg=millilitres_per_kg,
        )
        refs: dict[str, uuid.UUID] = {}

        pinned = await self._load_pinned_measurements(engagement, input_measurement_ids)

        for field_name, measurement_type in _MEASUREMENT_INPUTS.items():
            if field_name not in formula.required:
                continue
            measurement = pinned.get(measurement_type)
            if measurement is None:
                measurement = await self._latest_measurement(engagement.id, measurement_type)
            if measurement is not None:
                setattr(inputs, field_name, Decimal(str(measurement.canonical_value)))
                refs[field_name] = measurement.id

        for field_name, calculation_type in _CHAINED_INPUTS.items():
            if field_name not in formula.required:
                continue
            prior = await self._calculations.get_latest(engagement.id, calculation_type=calculation_type)
            if prior is not None and prior.final_result_value is not None:
                setattr(inputs, field_name, Decimal(str(prior.final_result_value)))
                refs[field_name] = prior.id

        # A goal adjustment of zero is meaningful (maintenance), so absence
        # has to default rather than be treated as missing — otherwise every
        # maintenance-energy calculation would come back NOT_CALCULABLE.
        if "goal_energy_adjustment_kcal" in formula.required and inputs.goal_energy_adjustment_kcal is None:
            inputs.goal_energy_adjustment_kcal = Decimal("0")

        return inputs, refs

    async def _load_pinned_measurements(
        self, engagement: NutritionEngagement, measurement_ids: list[uuid.UUID]
    ) -> dict:
        """Resolves caller-pinned measurement ids, keyed by measurement type.

        Ids belonging to a different engagement are ignored rather than
        rejected: accepting them would leak another patient's measurement
        into this patient's calculation, and a 404 would confirm the id
        exists. The formula then falls back to the latest own-engagement
        measurement, or reports the input missing.
        """
        pinned: dict = {}
        for measurement_id in measurement_ids:
            measurement = await self._measurements.get_by_id(measurement_id)
            if measurement is None or measurement.engagement_id != engagement.id:
                continue
            pinned[measurement.measurement_type] = measurement
        return pinned

    async def _latest_measurement(self, engagement_id: uuid.UUID, measurement_type: str):
        rows = await self._measurements.list_for_engagement(engagement_id, measurement_type=measurement_type)
        return rows[0] if rows else None  # repository orders by measured_at DESC

    @staticmethod
    def _initial_review_status(outcome: CalculationOutcome) -> str:
        """Spec 19.6: "advisory until reviewed where policy requires
        professional review". A clamped, non-calculable, or failed outcome
        is exactly such a case — the number a professional would act on is
        not the number the formula produced.
        """
        if outcome.status in CALCULATION_REVIEW_REQUIRED_STATUSES or outcome.safety_clamped:
            return CalculationReviewStatus.PENDING.value
        return CalculationReviewStatus.NOT_REQUIRED.value

    async def _require_engagement(self, engagement_id: uuid.UUID) -> NutritionEngagement:
        engagement = await self._engagements.get_by_id(engagement_id)
        if engagement is None:
            raise NutritionError.for_code("NUTRITION_ENGAGEMENT_NOT_FOUND")
        return engagement

    async def _audit_write(
        self,
        event_type: str,
        actor_user_id: uuid.UUID,
        engagement: NutritionEngagement,
        record: NutritionCalculationRecord,
    ) -> None:
        await self._audit.add(
            NutritionAuditEvent(
                event_type=event_type,
                action=event_type,
                actor_user_id=actor_user_id,
                engagement_id=engagement.id,
                patient_id=engagement.patient_id,
                subject_type="NUTRITION_CALCULATION_RECORD",
                subject_id=record.id,
                outcome="SUCCESS",
                audit_metadata={
                    "calculationType": record.calculation_type,
                    "formulaCode": record.formula_code,
                    "calculationStatus": record.calculation_status,
                    "reviewStatus": record.review_status,
                    "safetyClamped": record.safety_clamped,
                },
            )
        )
