"""Pure unit-conversion rules for nutrition measurements (spec 21.1: "Every
measured quantity must include a unit... Unit dimensions must be
compatible before conversion", spec 23.7: "The system must retain both
original and canonical values").

This is deliberately small and local — it is *not* the Food Catalogue's
`convertQuantity` port (spec 19.13), which handles food/serving unit
conversion for plans/recipes (Iteration 3+). Body-measurement units are a
closed, tiny set that doesn't need an external catalogue.

Measurement types with no obvious canonical unit in this build
(`HYDRATION_MARKER`, `RESTING_ENERGY_ESTIMATE`, `TRAINING_DURATION`,
`PERFORMANCE_METRIC`, `BMI`, `CUSTOM`) have no entry in `CANONICAL_UNIT` —
`convert()` passes the reported unit through unchanged (original ==
canonical) for these rather than guessing a canonical system, since the
spec gives no fixed unit for e.g. a coach-defined "performance metric".
"""

from __future__ import annotations

from decimal import Decimal

CANONICAL_UNIT: dict[str, str] = {
    "WEIGHT": "kg",
    "HEIGHT": "cm",
    "WAIST_CIRCUMFERENCE": "cm",
    "HIP_CIRCUMFERENCE": "cm",
    "BODY_FAT_PERCENTAGE": "%",
    "LEAN_MASS": "kg",
    "MUSCLE_MASS": "kg",
}

# (reported_unit, canonical_unit) -> multiplier such that
# canonical_value = reported_value * multiplier.
_CONVERSION_FACTORS: dict[tuple[str, str], Decimal] = {
    ("kg", "kg"): Decimal("1"),
    ("lb", "kg"): Decimal("0.45359237"),
    ("lbs", "kg"): Decimal("0.45359237"),
    ("g", "kg"): Decimal("0.001"),
    ("cm", "cm"): Decimal("1"),
    ("m", "cm"): Decimal("100"),
    ("in", "cm"): Decimal("2.54"),
    ("ft", "cm"): Decimal("30.48"),
    ("%", "%"): Decimal("1"),
}


def convert(measurement_type: str, value: Decimal, unit_code: str) -> tuple[Decimal, str] | None:
    """Returns `(canonical_value, canonical_unit_code)`, or `None` if
    `unit_code` is not a recognised/compatible unit for `measurement_type`
    (caller should raise `NUTRITION_MEASUREMENT_UNIT_INCOMPATIBLE`).
    """
    canonical_unit = CANONICAL_UNIT.get(measurement_type)
    if canonical_unit is None:
        # No fixed canonical system for this type — pass through as-is.
        return value, unit_code
    if unit_code == canonical_unit:
        return value, canonical_unit
    factor = _CONVERSION_FACTORS.get((unit_code, canonical_unit))
    if factor is None:
        return None
    return value * factor, canonical_unit
