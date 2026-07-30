"""Versioned nutrition calculation formulas (Nutrition spec 7.7, 19.6,
21.6, 31.8).

Pure and side-effect-free by design — no session, no repositories, no
clock. Everything a formula needs arrives in a `CalculationInputs` and
everything it produces comes back in a `CalculationOutcome`, which is what
makes spec 31.8's two hardest requirements cheap to satisfy:

- **"Reproduction from the stored snapshot yields the same result."**
  `application/calculation_service.py` persists `input_snapshot` and can
  re-run `evaluate()` on it later and compare. That only works because
  evaluation reads nothing but its arguments.
- **"Configuration changes do not alter historical results."** Formula
  constants live in versioned tables keyed by `formula_version`, so adding
  a new version never edits an old one. A record stores the version it ran
  under and replays against that.

Three rules from spec 21.6 shape the design more than the arithmetic does:

1. **Missing inputs produce `NOT_CALCULABLE`, never zero.** Every formula
   declares which inputs it requires; absence short-circuits to
   `NOT_CALCULABLE` with the missing keys named. This matters clinically —
   a "0 kcal target" rendered in a UI is worse than an explicit refusal.
2. **Safety clamps retain raw and final values.** A clamped outcome keeps
   `raw_value` (what the formula said) alongside `final_value` (what is
   safe to act on) and sets `safety_clamped`, so a reviewer can see the
   difference rather than only the sanitised number.
3. **Formula choice is approved configuration, not arbitrary client
   input.** `FORMULAS` is the allowlist; an unrecognised method is
   rejected by the caller before it reaches here.

Demographic inputs (`age_years`, `biological_sex`) are passed in by the
caller rather than read from Identity: Identity has no date-of-birth or sex
field (a known, documented gap), and Nutrition's own assessment-fact
category vocabulary has no demographic slot either. They are captured in
the input snapshot, so a calculation stays reproducible and auditable even
though its demographics were supplied per-request. When Identity grows
those fields, the change is to how the caller populates
`CalculationInputs`, not to anything here.
"""

from __future__ import annotations

import dataclasses
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

# Bumped when any clamp bound, default, or reconciliation tolerance below
# changes. Stored on every record so a historical result can be interpreted
# under the policy it ran under.
CALCULATION_POLICY_VERSION = "2026.1"

_KCAL_PER_G_PROTEIN = Decimal("4")
_KCAL_PER_G_CARBOHYDRATE = Decimal("4")
_KCAL_PER_G_FAT = Decimal("9")

SEX_MALE = "MALE"
SEX_FEMALE = "FEMALE"
_SEX_SPECIFIC = frozenset({SEX_MALE, SEX_FEMALE})


class CalculationStatus:
    COMPLETED = "COMPLETED"
    NOT_CALCULABLE = "NOT_CALCULABLE"
    FAILED = "FAILED"
    SUPERSEDED = "SUPERSEDED"


@dataclasses.dataclass(slots=True)
class CalculationInputs:
    """Everything any formula in this module can consume.

    One flat structure rather than a per-formula shape: it is what gets
    serialised into `input_snapshot`, and a single stable schema means a
    record written today still deserialises after a new formula is added.
    """

    weight_kg: Decimal | None = None
    height_cm: Decimal | None = None
    lean_mass_kg: Decimal | None = None
    age_years: Decimal | None = None
    biological_sex: str | None = None
    activity_factor: Decimal | None = None
    bmr_kcal: Decimal | None = None
    tdee_kcal: Decimal | None = None
    energy_target_kcal: Decimal | None = None
    goal_energy_adjustment_kcal: Decimal | None = None
    grams_per_kg: Decimal | None = None
    fat_percentage_of_energy: Decimal | None = None
    protein_g: Decimal | None = None
    carbohydrate_g: Decimal | None = None
    millilitres_per_kg: Decimal | None = None

    def to_snapshot(self) -> dict:
        """JSON-safe, stable-key-order snapshot. `Decimal` is stringified
        rather than floated so a round trip through JSONB can't lose
        precision — which would break reproduction.
        """
        return {
            key: (str(value) if isinstance(value, Decimal) else value)
            for key, value in sorted(dataclasses.asdict(self).items())
            if value is not None
        }

    @classmethod
    def from_snapshot(cls, snapshot: dict) -> CalculationInputs:
        fields = {f.name: f for f in dataclasses.fields(cls)}
        kwargs: dict = {}
        for key, value in snapshot.items():
            field = fields.get(key)
            if field is None or value is None:
                continue
            if key == "biological_sex":
                kwargs[key] = str(value)
            else:
                try:
                    kwargs[key] = Decimal(str(value))
                except InvalidOperation:
                    continue
        return cls(**kwargs)


@dataclasses.dataclass(slots=True)
class CalculationOutcome:
    status: str
    formula_code: str
    formula_version: str
    unit_code: str
    raw_value: Decimal | None = None
    final_value: Decimal | None = None
    safety_clamped: bool = False
    rounding_strategy: str = "HALF_UP"
    warnings: list[dict] = dataclasses.field(default_factory=list)
    assumptions: dict = dataclasses.field(default_factory=dict)
    missing_inputs: list[str] = dataclasses.field(default_factory=list)

    @property
    def calculable(self) -> bool:
        return self.status == CalculationStatus.COMPLETED

    def result_snapshot(self) -> dict:
        """The spec's required output snapshot (19.6): identifier, version,
        units, precision, rounding, and warnings — plus the explicit
        `derived` label spec 21.6 demands ("BMI, energy estimates, and
        progress projections are labelled as derived and are not
        diagnoses").
        """
        return {
            "status": self.status,
            "formulaCode": self.formula_code,
            "formulaVersion": self.formula_version,
            "policyVersion": CALCULATION_POLICY_VERSION,
            "rawValue": str(self.raw_value) if self.raw_value is not None else None,
            "finalValue": str(self.final_value) if self.final_value is not None else None,
            "unitCode": self.unit_code,
            "roundingStrategy": self.rounding_strategy,
            "safetyClamped": self.safety_clamped,
            "warnings": self.warnings,
            "missingInputs": self.missing_inputs,
            "derived": True,
            "diagnostic": False,
        }


@dataclasses.dataclass(frozen=True, slots=True)
class _Clamp:
    minimum: Decimal | None
    maximum: Decimal | None
    code: str


@dataclasses.dataclass(frozen=True, slots=True)
class Formula:
    """One approved, versioned formula.

    `required` is what makes the `NOT_CALCULABLE`-never-zero rule
    declarative rather than something each `compute` has to remember to
    check. `sex_specific` formulas additionally need a
    `biological_sex` of `MALE` or `FEMALE`; anything else routes to
    `alternative_code`, which is spec 31.8's "configured alternative"
    policy for unknown formula-specific demographic input.
    """

    code: str
    version: str
    calculation_type: str
    unit_code: str
    required: tuple[str, ...]
    compute: object  # Callable[[CalculationInputs], Decimal]
    precision: int = 0
    clamp: _Clamp | None = None
    sex_specific: bool = False
    alternative_code: str | None = None
    assumptions: dict = dataclasses.field(default_factory=dict)


def _quantize(value: Decimal, precision: int) -> Decimal:
    exponent = Decimal(1).scaleb(-precision)
    return value.quantize(exponent, rounding=ROUND_HALF_UP)


# --- formula bodies ----------------------------------------------------------


def _bmi(i: CalculationInputs) -> Decimal:
    height_m = i.height_cm / Decimal("100")
    return i.weight_kg / (height_m * height_m)


def _bmr_mifflin(i: CalculationInputs) -> Decimal:
    base = (
        Decimal("10") * i.weight_kg + Decimal("6.25") * i.height_cm - Decimal("5") * i.age_years
    )
    return base + (Decimal("5") if i.biological_sex == SEX_MALE else Decimal("-161"))


def _bmr_harris_benedict(i: CalculationInputs) -> Decimal:
    if i.biological_sex == SEX_MALE:
        return (
            Decimal("88.362")
            + Decimal("13.397") * i.weight_kg
            + Decimal("4.799") * i.height_cm
            - Decimal("5.677") * i.age_years
        )
    return (
        Decimal("447.593")
        + Decimal("9.247") * i.weight_kg
        + Decimal("3.098") * i.height_cm
        - Decimal("4.330") * i.age_years
    )


def _bmr_katch_mcardle(i: CalculationInputs) -> Decimal:
    return Decimal("370") + Decimal("21.6") * i.lean_mass_kg


def _tdee(i: CalculationInputs) -> Decimal:
    return i.bmr_kcal * i.activity_factor


def _energy_target(i: CalculationInputs) -> Decimal:
    return i.tdee_kcal + i.goal_energy_adjustment_kcal


def _per_kg(i: CalculationInputs) -> Decimal:
    return i.grams_per_kg * i.weight_kg


def _fat_target(i: CalculationInputs) -> Decimal:
    """Fat grams from the energy left after protein and carbohydrate.

    Uses the *remainder* rather than a percentage of total energy so that
    protein + carbohydrate + fat energy reconciles exactly to the energy
    target (spec 21.6's "macro-energy reconciliation must meet a configured
    decimal tolerance" — a remainder makes the residual zero by
    construction, which is inside any tolerance). A remainder can go
    negative when protein and carbohydrate alone already exceed the target;
    the clamp below catches that and warns, rather than emitting negative
    grams of fat.
    """
    protein_energy = i.protein_g * _KCAL_PER_G_PROTEIN
    carbohydrate_energy = i.carbohydrate_g * _KCAL_PER_G_CARBOHYDRATE
    return (i.energy_target_kcal - protein_energy - carbohydrate_energy) / _KCAL_PER_G_FAT


def _hydration_target(i: CalculationInputs) -> Decimal:
    return i.millilitres_per_kg * i.weight_kg


# --- the approved formula allowlist -----------------------------------------
#
# Clamp bounds are ordinary practice ranges, chosen to catch clearly unsafe
# output rather than to encode any single guideline — there is no
# jurisdictional nutrition-policy source in this codebase to derive them
# from, the same gap every other module's tunable defaults document. They
# are versioned with `CALCULATION_POLICY_VERSION` so tightening them later
# doesn't silently reinterpret historical records.

FORMULAS: dict[str, Formula] = {
    "BMI": Formula(
        code="BMI",
        version="2026.1",
        calculation_type="BMI",
        unit_code="kg/m2",
        required=("weight_kg", "height_cm"),
        compute=_bmi,
        precision=1,
        clamp=_Clamp(Decimal("8"), Decimal("100"), "NUTRITION_BMI_OUT_OF_PLAUSIBLE_RANGE"),
        assumptions={"note": "A measurement-derived indicator, not a diagnosis (spec 7.7)."},
    ),
    "BMR_MIFFLIN_ST_JEOR": Formula(
        code="BMR_MIFFLIN_ST_JEOR",
        version="2026.1",
        calculation_type="BMR",
        unit_code="kcal/d",
        required=("weight_kg", "height_cm", "age_years"),
        compute=_bmr_mifflin,
        clamp=_Clamp(Decimal("600"), Decimal("4000"), "NUTRITION_BMR_OUT_OF_PLAUSIBLE_RANGE"),
        sex_specific=True,
        alternative_code="BMR_KATCH_MCARDLE",
    ),
    "BMR_HARRIS_BENEDICT": Formula(
        code="BMR_HARRIS_BENEDICT",
        version="2026.1",
        calculation_type="BMR",
        unit_code="kcal/d",
        required=("weight_kg", "height_cm", "age_years"),
        compute=_bmr_harris_benedict,
        clamp=_Clamp(Decimal("600"), Decimal("4000"), "NUTRITION_BMR_OUT_OF_PLAUSIBLE_RANGE"),
        sex_specific=True,
        alternative_code="BMR_KATCH_MCARDLE",
        assumptions={"revision": "Roza & Shizgal (1984) revised coefficients."},
    ),
    "BMR_KATCH_MCARDLE": Formula(
        code="BMR_KATCH_MCARDLE",
        version="2026.1",
        calculation_type="BMR",
        unit_code="kcal/d",
        required=("lean_mass_kg",),
        compute=_bmr_katch_mcardle,
        clamp=_Clamp(Decimal("600"), Decimal("4000"), "NUTRITION_BMR_OUT_OF_PLAUSIBLE_RANGE"),
        assumptions={"note": "Sex-independent; requires a measured lean-mass value."},
    ),
    "TDEE": Formula(
        code="TDEE",
        version="2026.1",
        calculation_type="TDEE",
        unit_code="kcal/d",
        required=("bmr_kcal", "activity_factor"),
        compute=_tdee,
        clamp=_Clamp(Decimal("800"), Decimal("8000"), "NUTRITION_TDEE_OUT_OF_PLAUSIBLE_RANGE"),
    ),
    "ENERGY_TARGET": Formula(
        code="ENERGY_TARGET",
        version="2026.1",
        calculation_type="ENERGY_TARGET",
        unit_code="kcal/d",
        required=("tdee_kcal", "goal_energy_adjustment_kcal"),
        compute=_energy_target,
        # The floor is the clinically important bound: spec 21.7 asks for
        # aggressive energy deficits to be *detected*, and a clamp that
        # records raw-vs-final is how that detection surfaces.
        clamp=_Clamp(Decimal("1200"), Decimal("8000"), "NUTRITION_ENERGY_TARGET_BELOW_SAFE_FLOOR"),
        assumptions={"note": "Goal adjustment is applied exactly once, here — never again downstream."},
    ),
    "PROTEIN_TARGET": Formula(
        code="PROTEIN_TARGET",
        version="2026.1",
        calculation_type="PROTEIN_TARGET",
        unit_code="g/d",
        required=("grams_per_kg", "weight_kg"),
        compute=_per_kg,
        precision=1,
        clamp=_Clamp(Decimal("20"), Decimal("300"), "NUTRITION_PROTEIN_TARGET_OUT_OF_SAFE_RANGE"),
    ),
    "CARBOHYDRATE_TARGET": Formula(
        code="CARBOHYDRATE_TARGET",
        version="2026.1",
        calculation_type="CARBOHYDRATE_TARGET",
        unit_code="g/d",
        required=("grams_per_kg", "weight_kg"),
        compute=_per_kg,
        precision=1,
        clamp=_Clamp(Decimal("30"), Decimal("1200"), "NUTRITION_CARBOHYDRATE_TARGET_OUT_OF_SAFE_RANGE"),
    ),
    "FAT_TARGET": Formula(
        code="FAT_TARGET",
        version="2026.1",
        calculation_type="FAT_TARGET",
        unit_code="g/d",
        required=("energy_target_kcal", "protein_g", "carbohydrate_g"),
        compute=_fat_target,
        precision=1,
        # A floor of 20 g/d guards the essential-fatty-acid minimum and, more
        # practically here, catches a negative remainder.
        clamp=_Clamp(Decimal("20"), Decimal("400"), "NUTRITION_FAT_TARGET_OUT_OF_SAFE_RANGE"),
        assumptions={"energyCoefficients": {"protein": "4", "carbohydrate": "4", "fat": "9"}},
    ),
    "HYDRATION_TARGET": Formula(
        code="HYDRATION_TARGET",
        version="2026.1",
        calculation_type="HYDRATION_TARGET",
        unit_code="ml/d",
        required=("millilitres_per_kg", "weight_kg"),
        compute=_hydration_target,
        clamp=_Clamp(Decimal("1000"), Decimal("6000"), "NUTRITION_HYDRATION_TARGET_OUT_OF_SAFE_RANGE"),
    ),
}

# Input-level sanity bounds, applied before any formula runs. Distinct from
# the output clamps above: a nonsensical *input* should not be quietly
# clamped into range and then produce a confident-looking result, so these
# only ever warn.
_INPUT_BOUNDS: dict[str, tuple[Decimal, Decimal]] = {
    "weight_kg": (Decimal("2"), Decimal("400")),
    "height_cm": (Decimal("30"), Decimal("260")),
    "lean_mass_kg": (Decimal("2"), Decimal("200")),
    "age_years": (Decimal("0"), Decimal("120")),
    "activity_factor": (Decimal("1.0"), Decimal("2.5")),
    "grams_per_kg": (Decimal("0.1"), Decimal("15")),
    "millilitres_per_kg": (Decimal("10"), Decimal("100")),
}


def evaluate(formula_code: str, inputs: CalculationInputs) -> CalculationOutcome:
    """Runs one approved formula. Never raises for ordinary bad data — a
    missing, implausible, or unusable input is an outcome, not an
    exception, because every one of those cases has to be *stored* as a
    calculation record rather than lost to a 500.
    """
    formula = FORMULAS.get(formula_code)
    if formula is None:
        raise KeyError(f"Unknown formula code: {formula_code}")

    warnings: list[dict] = []
    missing = [name for name in formula.required if getattr(inputs, name) is None]

    if formula.sex_specific and inputs.biological_sex not in _SEX_SPECIFIC:
        # Spec 31.8: "Unknown formula-specific demographic input follows the
        # configured alternative or manual-review policy." Naming the
        # alternative is more useful than a bare refusal.
        missing.append("biological_sex")
        warnings.append(
            {
                "code": "NUTRITION_DEMOGRAPHIC_INPUT_UNAVAILABLE",
                "message": (
                    f"{formula.code} requires a biological sex of MALE or FEMALE. "
                    f"Use {formula.alternative_code} instead, which is sex-independent."
                ),
                "alternativeFormulaCode": formula.alternative_code,
            }
        )

    if missing:
        return CalculationOutcome(
            status=CalculationStatus.NOT_CALCULABLE,
            formula_code=formula.code,
            formula_version=formula.version,
            unit_code=formula.unit_code,
            warnings=warnings,
            assumptions=dict(formula.assumptions),
            missing_inputs=sorted(set(missing)),
        )

    for name, (low, high) in _INPUT_BOUNDS.items():
        value = getattr(inputs, name)
        if value is not None and not (low <= value <= high):
            warnings.append(
                {
                    "code": "NUTRITION_CALCULATION_INPUT_IMPLAUSIBLE",
                    "message": f"{name}={value} is outside the plausible range [{low}, {high}].",
                    "input": name,
                }
            )

    try:
        raw = Decimal(formula.compute(inputs))
    except (InvalidOperation, ZeroDivisionError, ArithmeticError) as exc:
        # Guards spec 31.8's "extreme values cannot overflow or produce
        # NaN/infinity": a division by a zero height, or an overflow, becomes
        # a stored FAILED record instead of an unhandled error.
        return CalculationOutcome(
            status=CalculationStatus.FAILED,
            formula_code=formula.code,
            formula_version=formula.version,
            unit_code=formula.unit_code,
            warnings=[*warnings, {"code": "NUTRITION_CALCULATION_ARITHMETIC_ERROR", "message": str(exc)}],
            assumptions=dict(formula.assumptions),
        )

    if not raw.is_finite():
        return CalculationOutcome(
            status=CalculationStatus.FAILED,
            formula_code=formula.code,
            formula_version=formula.version,
            unit_code=formula.unit_code,
            warnings=[*warnings, {"code": "NUTRITION_CALCULATION_NON_FINITE_RESULT", "message": str(raw)}],
            assumptions=dict(formula.assumptions),
        )

    raw = _quantize(raw, formula.precision)
    final = raw
    clamped = False
    if formula.clamp is not None:
        if formula.clamp.minimum is not None and final < formula.clamp.minimum:
            final = formula.clamp.minimum
            clamped = True
        elif formula.clamp.maximum is not None and final > formula.clamp.maximum:
            final = formula.clamp.maximum
            clamped = True
        if clamped:
            warnings.append(
                {
                    "code": formula.clamp.code,
                    "message": (
                        f"{formula.code} produced {raw} {formula.unit_code}, clamped to {final} "
                        f"{formula.unit_code} by the {CALCULATION_POLICY_VERSION} safety policy."
                    ),
                    "rawValue": str(raw),
                    "finalValue": str(final),
                }
            )

    return CalculationOutcome(
        status=CalculationStatus.COMPLETED,
        formula_code=formula.code,
        formula_version=formula.version,
        unit_code=formula.unit_code,
        raw_value=raw,
        final_value=final,
        safety_clamped=clamped,
        warnings=warnings,
        assumptions=dict(formula.assumptions),
    )


def macro_energy_residual(
    *, energy_target_kcal: Decimal, protein_g: Decimal, carbohydrate_g: Decimal, fat_g: Decimal
) -> Decimal:
    """Signed kcal/day left unaccounted for by the three macro targets.

    Spec 21.6 requires macro-energy reconciliation within a configured
    tolerance. `FAT_TARGET` derives fat from the remainder, so this is zero
    by construction *unless* the fat clamp fired — which is exactly the case
    a reviewer needs flagged, and why this is exposed separately rather than
    asserted internally.
    """
    accounted = (
        protein_g * _KCAL_PER_G_PROTEIN
        + carbohydrate_g * _KCAL_PER_G_CARBOHYDRATE
        + fat_g * _KCAL_PER_G_FAT
    )
    return _quantize(energy_target_kcal - accounted, 2)


# Tolerance for the residual above, in kcal/day. Non-zero because fat grams
# are stored to one decimal place, so re-multiplying by 9 can leave a few
# tenths of a kcal of rounding residue even when nothing was clamped.
MACRO_ENERGY_TOLERANCE_KCAL = Decimal("5")
