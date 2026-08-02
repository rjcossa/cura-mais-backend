"""Plan nutrient aggregation and plan validation (Nutrition spec 14,
19.6's `calculatePlanNutrition`, 23.12).

Pure, session-free and clock-free, exactly like `domain/calculations.py`
and `domain/recipe_nutrients.py`: everything arrives as arguments, nothing
is read from a database or a clock, so a stored result can be re-derived
and every rule below is unit-testable without Postgres.

**Aggregation sums stored snapshots, it does not re-derive from
ingredients.** A `RECIPE` item contributes its recipe version's *frozen*
`nutrient_summary.perServing`, scaled by `servings`. Re-aggregating from
the recipe's ingredient rows would re-read the Food Catalogue and so
reintroduce precisely the drift the recipe snapshot exists to prevent: a
plan published in March must not silently restate itself in June because
a food's composition record was revised. The recipe already did the
catalogue work and froze the answer; this layer's job is arithmetic on
those answers.

**Why `PLAN_NUTRIENTS` *is* a fit for `nutrition_calculation_records`,
unlike `RECIPE_NUTRIENTS`.** That table is engagement-scoped and
single-valued. A plan is engagement-scoped (it belongs to one care
relationship), and headlining on mean daily energy is defensible — it is
the number a professional actually reasons about. A recipe was neither.
See `recipe_nutrients.py`'s docstring for the other half of that argument.

**Per-day means, not totals.** A 7-day and a 14-day plan holding the same
pattern must compare equal, so the headline is the mean day. Totals are
kept alongside for anyone who wants them, but every target comparison runs
against the daily mean, because that is what a target like "2,000 kcal"
means.

Validation is here too, rather than in the service, for the same reason:
the rules are the domain, and a rule that can only be exercised through
HTTP is a rule nobody will test at the edges.
"""

from __future__ import annotations

import dataclasses
from decimal import ROUND_HALF_UP, Decimal

from app.modules.nutrition.domain.enums import PlanFindingSeverity, PlanItemType, PlanValidationStatus
from app.shared.food_catalogue.port import NUTRIENT_UNITS

# Bumped when the aggregation rules, rounding, or validation vocabulary
# below change. Stored on every plan version so a historical summary can be
# read under the policy it was computed with.
PLAN_NUTRIENT_POLICY_VERSION = "2026.1"
PLAN_NUTRIENT_FORMULA_CODE = "PLAN_NUTRIENT_AGGREGATION"
PLAN_NUTRIENT_FORMULA_VERSION = "1.0"

_DEFAULT_PRECISION = 2
_PRECISION = {"ENERGY_KCAL": 0, "SODIUM_MG": 0}

# A daily total this far either side of a target is reported as a warning
# rather than silently accepted. Deliberately generous: a plan is a pattern,
# not a prescription to the gram, and a nutritionist who is warned about
# every 2% deviation stops reading warnings.
_TARGET_TOLERANCE = Decimal("0.10")


class PlanNutrientStatus:
    COMPLETED = "COMPLETED"
    NOT_CALCULABLE = "NOT_CALCULABLE"


class PlanFindingCode:
    """The validation vocabulary. Kept as codes rather than bare strings so
    a consumer can branch on them, and so the set is enumerable in one place.
    """

    NO_DAYS = "PLAN_HAS_NO_DAYS"
    DAY_WITHOUT_MEALS = "PLAN_DAY_HAS_NO_MEALS"
    MEAL_WITHOUT_ITEMS = "PLAN_MEAL_HAS_NO_ITEMS"
    DAY_COUNT_MISMATCH = "PLAN_DAY_COUNT_DOES_NOT_MATCH_DURATION"
    RECIPE_NOT_PUBLISHED = "PLAN_ITEM_RECIPE_NOT_PUBLISHED"
    ITEM_NOT_CALCULABLE = "PLAN_ITEM_NUTRIENTS_NOT_CALCULABLE"
    ALLERGEN_CONFLICT = "PLAN_ITEM_ALLERGEN_CONFLICT"
    ALTERNATIVE_ALLERGEN_CONFLICT = "PLAN_ALTERNATIVE_ALLERGEN_CONFLICT"
    NO_TARGETS = "PLAN_HAS_NO_TARGETS"
    TARGET_BELOW_MINIMUM = "PLAN_DAILY_MEAN_BELOW_TARGET_MINIMUM"
    TARGET_ABOVE_MAXIMUM = "PLAN_DAILY_MEAN_ABOVE_TARGET_MAXIMUM"
    TARGET_OFF_PREFERRED = "PLAN_DAILY_MEAN_OFF_PREFERRED_TARGET"
    TARGET_NOT_MEASURED = "PLAN_TARGET_HAS_NO_MATCHING_NUTRIENT"


@dataclasses.dataclass(slots=True)
class PlanItemNutrients:
    """One plan item or alternative, already resolved by the caller.

    `per_serving`/`servings` come from a recipe version's frozen summary;
    `nutrients` is the resolved absolute contribution for a `FOOD` item.
    `calculable` is False when the item's source could not be priced — the
    caller passes that through rather than substituting zero, so validation
    can name it (spec 21.6).
    """

    item_id: str
    item_type: str
    label: str
    nutrients: dict[str, Decimal]
    allergens: tuple[str, ...] = ()
    calculable: bool = True
    recipe_version_published: bool = True


@dataclasses.dataclass(slots=True)
class PlanMealInput:
    meal_id: str
    meal_code: str
    items: list[PlanItemNutrients] = dataclasses.field(default_factory=list)


@dataclasses.dataclass(slots=True)
class PlanDayInput:
    day_id: str
    day_number: int
    meals: list[PlanMealInput] = dataclasses.field(default_factory=list)


@dataclasses.dataclass(slots=True)
class PlanTargetInput:
    target_code: str
    unit_code: str
    minimum_value: Decimal | None
    preferred_value: Decimal | None
    maximum_value: Decimal | None


@dataclasses.dataclass(slots=True)
class Finding:
    severity: str
    code: str
    message: str
    subject_type: str | None = None
    subject_id: str | None = None
    details: dict = dataclasses.field(default_factory=dict)


@dataclasses.dataclass(slots=True)
class PlanNutrientOutcome:
    status: str
    day_count: int
    totals: dict[str, Decimal] = dataclasses.field(default_factory=dict)
    daily_mean: dict[str, Decimal] = dataclasses.field(default_factory=dict)
    per_day: list[dict] = dataclasses.field(default_factory=list)
    allergens: list[str] = dataclasses.field(default_factory=list)
    unresolved_items: list[str] = dataclasses.field(default_factory=list)

    @property
    def calculable(self) -> bool:
        return self.status == PlanNutrientStatus.COMPLETED

    def summary_snapshot(self) -> dict:
        """What lands in `nutrition_plan_versions.nutrient_summary`."""
        return {
            "status": self.status,
            "policyVersion": PLAN_NUTRIENT_POLICY_VERSION,
            "formulaCode": PLAN_NUTRIENT_FORMULA_CODE,
            "formulaVersion": PLAN_NUTRIENT_FORMULA_VERSION,
            "dayCount": self.day_count,
            "units": {code: NUTRIENT_UNITS.get(code, "") for code in sorted(self.daily_mean)},
            "total": {code: str(value) for code, value in sorted(self.totals.items())},
            "dailyMean": {code: str(value) for code, value in sorted(self.daily_mean.items())},
            "allergens": self.allergens,
            "unresolvedItems": self.unresolved_items,
            # Same label spec 21.6 requires of every calculated value: this
            # is derived from composition tables via recipe snapshots, not
            # from an assay of what the patient actually ate.
            "derived": True,
            "diagnostic": False,
        }

    def computation_snapshot(self) -> dict:
        """Enough to re-derive the summary without re-reading any recipe or
        the catalogue — the reason a published plan's numbers stay stable.
        """
        return {
            "policyVersion": PLAN_NUTRIENT_POLICY_VERSION,
            "formulaCode": PLAN_NUTRIENT_FORMULA_CODE,
            "formulaVersion": PLAN_NUTRIENT_FORMULA_VERSION,
            "days": self.per_day,
        }


def _quantize(value: Decimal, nutrient_code: str) -> Decimal:
    precision = _PRECISION.get(nutrient_code, _DEFAULT_PRECISION)
    return value.quantize(Decimal(1).scaleb(-precision), rounding=ROUND_HALF_UP)


def aggregate(days: list[PlanDayInput]) -> PlanNutrientOutcome:
    """Sum every day's items, then divide once at the end.

    Dividing once rather than rounding each day to the mean first is the
    same discipline `recipe_nutrients.aggregate` applies to servings:
    rounding early lets error accumulate across a long plan.
    """
    if not days:
        return PlanNutrientOutcome(status=PlanNutrientStatus.NOT_CALCULABLE, day_count=0)

    totals: dict[str, Decimal] = {}
    per_day: list[dict] = []
    allergens: set[str] = set()
    unresolved: list[str] = []

    for day in sorted(days, key=lambda d: d.day_number):
        day_totals: dict[str, Decimal] = {}
        for meal in day.meals:
            for item in meal.items:
                allergens.update(item.allergens)
                if not item.calculable:
                    unresolved.append(item.label)
                    continue
                for code, value in item.nutrients.items():
                    day_totals[code] = day_totals.get(code, Decimal(0)) + value

        for code, value in day_totals.items():
            totals[code] = totals.get(code, Decimal(0)) + value

        per_day.append(
            {
                "dayId": day.day_id,
                "dayNumber": day.day_number,
                "total": {code: str(_quantize(value, code)) for code, value in sorted(day_totals.items())},
            }
        )

    # An unpriceable item makes the whole plan not calculable, exactly as an
    # unconvertible ingredient does for a recipe: a plan quietly under-
    # reporting energy because one item failed to resolve is the silent-zero
    # failure spec 21.6 forbids.
    if unresolved:
        return PlanNutrientOutcome(
            status=PlanNutrientStatus.NOT_CALCULABLE,
            day_count=len(days),
            per_day=per_day,
            allergens=sorted(allergens),
            unresolved_items=unresolved,
        )

    day_count = len(days)
    daily_mean = {code: _quantize(value / Decimal(day_count), code) for code, value in totals.items()}

    return PlanNutrientOutcome(
        status=PlanNutrientStatus.COMPLETED,
        day_count=day_count,
        totals={code: _quantize(value, code) for code, value in totals.items()},
        daily_mean=daily_mean,
        per_day=per_day,
        allergens=sorted(allergens),
    )


def _target_findings(outcome: PlanNutrientOutcome, targets: list[PlanTargetInput]) -> list[Finding]:
    findings: list[Finding] = []
    for target in sorted(targets, key=lambda t: t.target_code):
        actual = outcome.daily_mean.get(target.target_code)
        if actual is None:
            findings.append(
                Finding(
                    severity=PlanFindingSeverity.INFO.value,
                    code=PlanFindingCode.TARGET_NOT_MEASURED,
                    message=(
                        f"The plan sets a {target.target_code} target, but nothing in it contributes "
                        f"that nutrient, so the target cannot be checked."
                    ),
                    subject_type="TARGET",
                    details={"targetCode": target.target_code},
                )
            )
            continue

        base = {"targetCode": target.target_code, "unitCode": target.unit_code, "dailyMean": str(actual)}

        if target.minimum_value is not None and actual < target.minimum_value:
            findings.append(
                Finding(
                    severity=PlanFindingSeverity.WARNING.value,
                    code=PlanFindingCode.TARGET_BELOW_MINIMUM,
                    message=(
                        f"The plan averages {actual} {target.unit_code} of {target.target_code} per day, "
                        f"below the minimum target of {target.minimum_value}."
                    ),
                    subject_type="TARGET",
                    details={**base, "minimumValue": str(target.minimum_value)},
                )
            )
        elif target.maximum_value is not None and actual > target.maximum_value:
            findings.append(
                Finding(
                    severity=PlanFindingSeverity.WARNING.value,
                    code=PlanFindingCode.TARGET_ABOVE_MAXIMUM,
                    message=(
                        f"The plan averages {actual} {target.unit_code} of {target.target_code} per day, "
                        f"above the maximum target of {target.maximum_value}."
                    ),
                    subject_type="TARGET",
                    details={**base, "maximumValue": str(target.maximum_value)},
                )
            )
        elif target.preferred_value is not None and target.preferred_value > 0:
            drift = abs(actual - target.preferred_value) / target.preferred_value
            if drift > _TARGET_TOLERANCE:
                findings.append(
                    Finding(
                        severity=PlanFindingSeverity.INFO.value,
                        code=PlanFindingCode.TARGET_OFF_PREFERRED,
                        message=(
                            f"The plan averages {actual} {target.unit_code} of {target.target_code} per day "
                            f"against a preferred {target.preferred_value}."
                        ),
                        subject_type="TARGET",
                        details={
                            **base,
                            "preferredValue": str(target.preferred_value),
                            "toleranceFraction": str(_TARGET_TOLERANCE),
                        },
                    )
                )
    return findings


def validate(
    *,
    days: list[PlanDayInput],
    targets: list[PlanTargetInput],
    outcome: PlanNutrientOutcome,
    duration_days: int,
    patient_allergens: frozenset[str],
    alternatives: dict[str, list[PlanItemNutrients]] | None = None,
) -> tuple[str, list[Finding]]:
    """Check a draft plan and return `(validation_status, findings)`.

    Severity is the whole design here, so it is worth being explicit:

    - **ERROR** means the plan cannot be given to *this* patient at all — an
      allergen they react to, a recipe version that is no longer published,
      an item whose nutrients could not be resolved, or a structurally empty
      plan. Errors block publication.
    - **WARNING** means a professional judgement call the nutritionist
      should see but is entitled to overrule — a daily mean outside a
      target's range. Warnings do not block publication.
    - **INFO** is context, never a blocker.

    Allergen conflicts are errors, including on alternatives: an
    alternative that reintroduces an allergen the primary item avoided is
    arguably *more* dangerous than a primary item carrying it, because
    nobody is looking at it.
    """
    findings: list[Finding] = []
    alternatives = alternatives or {}

    if not days:
        findings.append(
            Finding(
                severity=PlanFindingSeverity.ERROR.value,
                code=PlanFindingCode.NO_DAYS,
                message="The plan has no days, so there is nothing to follow.",
            )
        )

    if days and len(days) != duration_days:
        findings.append(
            Finding(
                severity=PlanFindingSeverity.WARNING.value,
                code=PlanFindingCode.DAY_COUNT_MISMATCH,
                message=(f"The plan declares a duration of {duration_days} days but defines {len(days)}."),
                details={"durationDays": duration_days, "definedDays": len(days)},
            )
        )

    for day in sorted(days, key=lambda d: d.day_number):
        if not day.meals:
            findings.append(
                Finding(
                    severity=PlanFindingSeverity.ERROR.value,
                    code=PlanFindingCode.DAY_WITHOUT_MEALS,
                    message=f"Day {day.day_number} has no meals.",
                    subject_type="DAY",
                    subject_id=day.day_id,
                )
            )
            continue

        for meal in day.meals:
            if not meal.items:
                findings.append(
                    Finding(
                        severity=PlanFindingSeverity.ERROR.value,
                        code=PlanFindingCode.MEAL_WITHOUT_ITEMS,
                        message=f"{meal.meal_code} on day {day.day_number} has nothing in it.",
                        subject_type="MEAL",
                        subject_id=meal.meal_id,
                    )
                )
                continue

            for item in meal.items:
                findings.extend(_item_findings(item, patient_allergens, subject_type="ITEM"))
                for alternative in alternatives.get(item.item_id, []):
                    findings.extend(
                        _item_findings(
                            alternative,
                            patient_allergens,
                            subject_type="ALTERNATIVE",
                            allergen_code=PlanFindingCode.ALTERNATIVE_ALLERGEN_CONFLICT,
                        )
                    )

    if not targets:
        findings.append(
            Finding(
                severity=PlanFindingSeverity.WARNING.value,
                code=PlanFindingCode.NO_TARGETS,
                message="The plan sets no nutrient targets, so nothing checks whether it meets the patient's needs.",
            )
        )
    elif outcome.calculable:
        findings.extend(_target_findings(outcome, targets))

    error_count = sum(1 for f in findings if f.severity == PlanFindingSeverity.ERROR.value)
    warning_count = sum(1 for f in findings if f.severity == PlanFindingSeverity.WARNING.value)

    if error_count:
        status = PlanValidationStatus.FAILED.value
    elif warning_count:
        status = PlanValidationStatus.PASSED_WITH_WARNINGS.value
    else:
        status = PlanValidationStatus.PASSED.value

    return status, findings


def _item_findings(
    item: PlanItemNutrients,
    patient_allergens: frozenset[str],
    *,
    subject_type: str,
    allergen_code: str = PlanFindingCode.ALLERGEN_CONFLICT,
) -> list[Finding]:
    findings: list[Finding] = []

    if item.item_type == PlanItemType.RECIPE.value and not item.recipe_version_published:
        findings.append(
            Finding(
                severity=PlanFindingSeverity.ERROR.value,
                code=PlanFindingCode.RECIPE_NOT_PUBLISHED,
                message=(
                    f"'{item.label}' references a recipe version that is no longer published, "
                    f"so the patient could not be shown it."
                ),
                subject_type=subject_type,
                subject_id=item.item_id,
            )
        )

    if not item.calculable:
        findings.append(
            Finding(
                severity=PlanFindingSeverity.ERROR.value,
                code=PlanFindingCode.ITEM_NOT_CALCULABLE,
                message=f"The nutrients of '{item.label}' could not be resolved.",
                subject_type=subject_type,
                subject_id=item.item_id,
            )
        )

    conflicts = sorted(set(item.allergens) & patient_allergens)
    if conflicts:
        findings.append(
            Finding(
                severity=PlanFindingSeverity.ERROR.value,
                code=allergen_code,
                message=(
                    f"'{item.label}' contains {', '.join(conflicts)}, which this patient is recorded as reacting to."
                ),
                subject_type=subject_type,
                subject_id=item.item_id,
                details={"allergens": conflicts},
            )
        )

    return findings
