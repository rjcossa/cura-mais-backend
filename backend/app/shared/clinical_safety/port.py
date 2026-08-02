"""Clinical Safety knowledge-base port (Prescriptions spec sections 8.6,
14.8) and a mock adapter standing in for it.

The real module (interaction/contraindication/dose-rule knowledge base)
doesn't exist yet — same mock-first shape as
`app.shared.medication_catalogue.port`. The mock implements two
deterministic, always-on checks (allergy hard stop, duplicate active
ingredient) directly against the caller-supplied snapshot and patient
context, plus a `register_interaction` hook so tests can simulate a
configured drug-drug interaction between two ingredient codes. This is
enough to exercise the full severity/disposition policy matrix (spec 8.7)
without a real knowledge base.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Protocol


@dataclass(slots=True)
class SafetyItemSnapshot:
    item_id: uuid.UUID
    ingredient_codes: list[str]
    route_code: str
    dose_value: float | None
    duration_days: int | None
    as_needed: bool


@dataclass(slots=True)
class SafetyFinding:
    category: str
    finding_code: str
    severity: str  # INFO | WARNING | REQUIRES_ACKNOWLEDGEMENT | OVERRIDE_REQUIRED | HARD_STOP
    message: str
    item_ids: list[uuid.UUID]
    acknowledgement_allowed: bool
    override_allowed: bool
    clinical_detail: dict | None = None


class ClinicalSafetyPort(Protocol):
    async def evaluate_prescription(
        self,
        *,
        items: list[SafetyItemSnapshot],
        allergy_ingredient_codes: list[str],
        clinical_context_available: bool,
    ) -> list[SafetyFinding]: ...

    def get_rule_set_version(self) -> str: ...


@dataclass(slots=True)
class _InteractionRule:
    ingredient_code_a: str
    ingredient_code_b: str
    severity: str
    message: str


class MockClinicalSafetyAdapter:
    _RULE_SET_VERSION = "mock-safety-rules-v1"

    def __init__(self) -> None:
        self._interactions: list[_InteractionRule] = []

    def register_interaction(
        self,
        ingredient_code_a: str,
        ingredient_code_b: str,
        *,
        severity: str = "OVERRIDE_REQUIRED",
        message: str | None = None,
    ) -> None:
        self._interactions.append(
            _InteractionRule(
                ingredient_code_a=ingredient_code_a,
                ingredient_code_b=ingredient_code_b,
                severity=severity,
                message=message
                or f"A configured interaction exists between {ingredient_code_a} and {ingredient_code_b}.",
            )
        )

    def get_rule_set_version(self) -> str:
        return self._RULE_SET_VERSION

    async def evaluate_prescription(
        self,
        *,
        items: list[SafetyItemSnapshot],
        allergy_ingredient_codes: list[str],
        clinical_context_available: bool,
    ) -> list[SafetyFinding]:
        findings: list[SafetyFinding] = []

        if not clinical_context_available:
            findings.append(
                SafetyFinding(
                    category="CLINICAL_CONTEXT_INCOMPLETE",
                    finding_code="CLINICAL_CONTEXT_INCOMPLETE",
                    severity="REQUIRES_ACKNOWLEDGEMENT",
                    message="Patient safety context could not be fully retrieved.",
                    item_ids=[i.item_id for i in items],
                    acknowledgement_allowed=True,
                    override_allowed=False,
                )
            )

        allergy_set = set(allergy_ingredient_codes)
        for item in items:
            matched = allergy_set.intersection(item.ingredient_codes)
            if matched:
                findings.append(
                    SafetyFinding(
                        category="ALLERGY",
                        finding_code="ALLERGY_MATCH",
                        severity="HARD_STOP",
                        message=f"Patient has a recorded allergy to: {', '.join(sorted(matched))}.",
                        item_ids=[item.item_id],
                        acknowledgement_allowed=False,
                        override_allowed=False,
                        clinical_detail={"matchedIngredients": sorted(matched)},
                    )
                )

        seen_ingredients: dict[str, uuid.UUID] = {}
        for item in items:
            for code in item.ingredient_codes:
                if code in seen_ingredients and seen_ingredients[code] != item.item_id:
                    findings.append(
                        SafetyFinding(
                            category="DUPLICATE_THERAPY",
                            finding_code="DUPLICATE_ACTIVE_INGREDIENT",
                            severity="REQUIRES_ACKNOWLEDGEMENT",
                            message=f"Active ingredient {code} appears in more than one item on this prescription.",
                            item_ids=[seen_ingredients[code], item.item_id],
                            acknowledgement_allowed=True,
                            override_allowed=False,
                        )
                    )
                seen_ingredients.setdefault(code, item.item_id)

        for rule in self._interactions:
            matches_a = [i for i in items if rule.ingredient_code_a in i.ingredient_codes]
            matches_b = [i for i in items if rule.ingredient_code_b in i.ingredient_codes]
            if matches_a and matches_b:
                override_allowed = rule.severity == "OVERRIDE_REQUIRED"
                findings.append(
                    SafetyFinding(
                        category="DRUG_INTERACTION",
                        finding_code=f"INTERACTION-{rule.ingredient_code_a}-{rule.ingredient_code_b}",
                        severity=rule.severity,
                        message=rule.message,
                        item_ids=[matches_a[0].item_id, matches_b[0].item_id],
                        acknowledgement_allowed=rule.severity == "REQUIRES_ACKNOWLEDGEMENT",
                        override_allowed=override_allowed,
                    )
                )

        return findings


_adapter: MockClinicalSafetyAdapter | None = None


def get_clinical_safety_adapter() -> MockClinicalSafetyAdapter:
    global _adapter
    if _adapter is None:
        _adapter = MockClinicalSafetyAdapter()
    return _adapter
