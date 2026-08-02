"""Registers a couple of ready-to-use published screening definitions into
the in-memory Agent 1 mock at app startup (spec section 20.3's
`getPublishedDefinition` etc.), so the `.http` manual test collection has
real, stable `versionId`s to assign against without a real authoring
module to create them through. Purely a development/manual-testing
convenience — automated tests build their own definitions via
`tests/conftest.py`'s `register_sample_screening_definition` helper so
each test gets an isolated, purpose-built definition instead of sharing
this global one.
"""

from __future__ import annotations

import uuid

from app.shared.screening_definitions.port import (
    PublishedDefinition,
    PublishedOption,
    PublishedQuestion,
    PublishedSection,
    VisibilityCondition,
    VisibilityRule,
    get_screening_definition_adapter,
)

GENERAL_PRE_CONSULTATION_VERSION_ID = uuid.UUID("50aab17b-e5bf-4ee0-b209-1ed56cf7f16e")
GENERAL_PRE_CONSULTATION_TEMPLATE_ID = uuid.UUID("f978ecef-c74f-4abf-ab1d-22dccd5f4780")


def _build_general_pre_consultation() -> PublishedDefinition:
    return PublishedDefinition(
        template_id=GENERAL_PRE_CONSULTATION_TEMPLATE_ID,
        version_id=GENERAL_PRE_CONSULTATION_VERSION_ID,
        version_number=1,
        template_code="GENERAL_PRE_CONSULTATION",
        name="General Pre-Consultation Screening",
        default_language="pt-MZ",
        checksum="sample-general-pre-consultation-v1",
        emergency_disclaimer={
            "pt-MZ": (
                "Esta plataforma nao e um servico de emergencia. "
                "Em caso de emergencia, contacte os servicos de emergencia locais."
            ),
            "en": "This platform is not an emergency service. In an emergency, contact your local emergency services.",
        },
        sections=[
            PublishedSection(
                code="CURRENT_SYMPTOMS", title={"pt-MZ": "Sintomas actuais", "en": "Current symptoms"}, display_order=1
            ),
            PublishedSection(
                code="MEDICATION_HISTORY", title={"pt-MZ": "Medicacao", "en": "Medication"}, display_order=2
            ),
        ],
        questions=[
            PublishedQuestion(
                id=uuid.uuid4(),
                code="CHEST_PAIN",
                question_type="YES_NO",
                section_code="CURRENT_SYMPTOMS",
                prompt={"pt-MZ": "Tem dor no peito?", "en": "Do you have chest pain?"},
                required=True,
                display_order=1,
            ),
            PublishedQuestion(
                id=uuid.uuid4(),
                code="SHORTNESS_OF_BREATH",
                question_type="YES_NO",
                section_code="CURRENT_SYMPTOMS",
                prompt={"pt-MZ": "Tem falta de ar?", "en": "Are you short of breath?"},
                required=True,
                display_order=2,
            ),
            PublishedQuestion(
                id=uuid.uuid4(),
                code="SYMPTOM_SEVERITY",
                question_type="SINGLE_CHOICE",
                section_code="CURRENT_SYMPTOMS",
                prompt={"pt-MZ": "Qual a gravidade dos sintomas?", "en": "How severe are your symptoms?"},
                required=True,
                display_order=3,
                options=[
                    PublishedOption(value_code="MILD", label={"pt-MZ": "Ligeiro", "en": "Mild"}, display_order=1),
                    PublishedOption(
                        value_code="MODERATE", label={"pt-MZ": "Moderado", "en": "Moderate"}, display_order=2
                    ),
                    PublishedOption(value_code="SEVERE", label={"pt-MZ": "Grave", "en": "Severe"}, display_order=3),
                ],
            ),
            PublishedQuestion(
                id=uuid.uuid4(),
                code="SYMPTOM_DURATION_DAYS",
                question_type="INTEGER",
                section_code="CURRENT_SYMPTOMS",
                prompt={"pt-MZ": "Ha quantos dias tem sintomas?", "en": "How many days have you had symptoms?"},
                required=True,
                display_order=4,
                answer_configuration={"minValue": 0, "maxValue": 365},
            ),
            PublishedQuestion(
                id=uuid.uuid4(),
                code="TEMPERATURE",
                question_type="TEMPERATURE",
                section_code="CURRENT_SYMPTOMS",
                prompt={"pt-MZ": "Temperatura corporal", "en": "Body temperature"},
                required=False,
                display_order=5,
                answer_configuration={
                    "allowedUnits": ["CELSIUS"],
                    "hardMin": 30,
                    "hardMax": 45,
                    "warningMin": 35,
                    "warningMax": 39,
                },
            ),
            PublishedQuestion(
                id=uuid.uuid4(),
                code="HAS_CURRENT_MEDICATION",
                question_type="YES_NO",
                section_code="MEDICATION_HISTORY",
                prompt={
                    "pt-MZ": "Esta a tomar alguma medicacao actualmente?",
                    "en": "Are you currently taking any medication?",
                },
                required=True,
                display_order=1,
            ),
            PublishedQuestion(
                id=uuid.uuid4(),
                code="CURRENT_MEDICATIONS",
                question_type="MEDICATION_LIST",
                section_code="MEDICATION_HISTORY",
                prompt={"pt-MZ": "Liste a sua medicacao actual", "en": "List your current medication"},
                required=True,
                display_order=2,
            ),
            PublishedQuestion(
                id=uuid.uuid4(),
                code="KNOWN_ALLERGIES",
                question_type="ALLERGY_LIST",
                section_code="MEDICATION_HISTORY",
                prompt={"pt-MZ": "Alergias conhecidas", "en": "Known allergies"},
                required=False,
                display_order=3,
            ),
        ],
        visibility_rules=[
            VisibilityRule(
                target_type="QUESTION",
                target_code="CURRENT_MEDICATIONS",
                operator="AND",
                conditions=[
                    VisibilityCondition(source_question_code="HAS_CURRENT_MEDICATION", comparison="EQUALS", value=True)
                ],
            ),
        ],
    )


def register_sample_definitions() -> None:
    adapter = get_screening_definition_adapter()
    adapter.register_definition(_build_general_pre_consultation())
