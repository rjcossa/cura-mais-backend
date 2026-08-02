"""Integration tests for Screening Runtime's real adapter into Screening
Definitions (`app.modules.screening_runtime.infrastructure.
screening_definitions_adapter.ScreeningDefinitionsAdapter`) — proving it
correctly translates real, published Screening Definitions data into the
`PublishedDefinition` shape Screening Runtime's own navigation engine
expects, not just that it doesn't crash.

Screening Runtime's own HTTP-level test suite (assignments/sessions/
answers/submission) deliberately keeps using the mock singleton via
`register_test_screening_definition` — see this adapter's module
docstring for why `api/deps.py` isn't wired to it by default.
"""

from __future__ import annotations

import uuid

from tests.conftest import (
    SCREENING_DEFINITIONS_APPROVER_PERMISSIONS,
    SCREENING_DEFINITIONS_REVIEWER_PERMISSIONS,
    auth_header,
    make_screening_template,
    make_user_with_role,
    token_for,
)


async def _author_and_approver_headers(session_factory):
    author_id = await make_user_with_role(session_factory, "BACK_OFFICE_REVIEWER")
    author_token = await token_for(author_id, ["BACK_OFFICE_REVIEWER"], SCREENING_DEFINITIONS_REVIEWER_PERMISSIONS)
    approver_id = await make_user_with_role(session_factory, "BACK_OFFICE_APPROVER")
    approver_token = await token_for(approver_id, ["BACK_OFFICE_APPROVER"], SCREENING_DEFINITIONS_APPROVER_PERMISSIONS)
    return author_id, auth_header(author_token), auth_header(approver_token)


async def _build_and_publish_template(client, session_factory):
    """Real, published version with a flat visibility rule (translatable)
    and a second, deliberately *nested* one on the same target (not
    translatable by Runtime's flat mock shape) — both legal for Screening
    Definitions to author. Returns `(template_id, version_id)`.
    """
    from app.modules.screening_definitions.domain.models import (
        ScreeningQuestion,
        ScreeningQuestionOption,
        ScreeningSection,
        ScreeningVisibilityRule,
    )

    author_id, author_headers, approver_headers = await _author_and_approver_headers(session_factory)
    _template_id, version_id = await make_screening_template(
        session_factory, actor_id=author_id, code=f"RUNTIME_ADAPTER_{uuid.uuid4().hex[:8]}"
    )

    async with session_factory() as session:
        section = ScreeningSection(
            version_id=version_id, code="MAIN", title={"en": "Main", "pt-MZ": "Principal"}, display_order=1
        )
        session.add(section)
        await session.flush()

        has_symptom = ScreeningQuestion(
            version_id=version_id,
            section_id=section.id,
            code="HAS_SYMPTOM",
            question_type="YES_NO",
            prompt={"en": "Do you have the symptom?"},
            required=True,
            display_order=1,
        )
        severity = ScreeningQuestion(
            version_id=version_id,
            section_id=section.id,
            code="SEVERITY",
            question_type="SINGLE_CHOICE",
            prompt={"en": "How severe?"},
            required=True,
            display_order=2,
        )
        session.add_all([has_symptom, severity])
        await session.flush()
        session.add_all(
            [
                ScreeningQuestionOption(
                    question_id=severity.id, value_code="MILD", label={"en": "Mild"}, display_order=1
                ),
                ScreeningQuestionOption(
                    question_id=severity.id, value_code="SEVERE", label={"en": "Severe"}, display_order=2
                ),
            ]
        )
        details = ScreeningQuestion(
            version_id=version_id,
            section_id=section.id,
            code="DETAILS",
            question_type="SHORT_TEXT",
            prompt={"en": "Provide details"},
            required=False,
            display_order=3,
        )
        session.add(details)
        await session.flush()

        session.add(
            ScreeningVisibilityRule(
                version_id=version_id,
                target_type="QUESTION",
                target_id=details.id,
                expression={
                    "operator": "AND",
                    "conditions": [{"source_question_code": "HAS_SYMPTOM", "comparison": "EQUALS", "value": True}],
                },
            )
        )
        session.add(
            ScreeningVisibilityRule(
                version_id=version_id,
                target_type="QUESTION",
                target_id=details.id,
                expression={
                    "operator": "AND",
                    "conditions": [
                        {"source_question_code": "HAS_SYMPTOM", "comparison": "EQUALS", "value": True},
                        {
                            "operator": "OR",
                            "conditions": [
                                {"source_question_code": "SEVERITY", "comparison": "EQUALS", "value": "SEVERE"},
                                {"source_question_code": "SEVERITY", "comparison": "EQUALS", "value": "MILD"},
                            ],
                        },
                    ],
                },
            )
        )
        await session.commit()

    submit = await client.post(
        f"/api/v1/screening-definitions/versions/{version_id}/submit-review", json={}, headers=author_headers
    )
    assert submit.status_code == 200 and submit.json()["data"]["status"] == "IN_REVIEW", submit.text
    approve = await client.post(
        f"/api/v1/screening-definitions/versions/{version_id}/approve", json={}, headers=approver_headers
    )
    assert approve.status_code == 200, approve.text
    publish = await client.post(
        f"/api/v1/screening-definitions/versions/{version_id}/publish", json={}, headers=approver_headers
    )
    assert publish.status_code == 200 and publish.json()["data"]["status"] == "PUBLISHED", publish.text
    return _template_id, version_id


async def test_translates_real_published_definition(client, session_factory):
    from app.modules.screening_runtime.infrastructure.definition_adapter import DefinitionAdapter
    from app.modules.screening_runtime.infrastructure.screening_definitions_adapter import (
        ScreeningDefinitionsAdapter,
    )

    _template_id, version_id = await _build_and_publish_template(client, session_factory)

    async with session_factory() as session:
        adapter = DefinitionAdapter(port=ScreeningDefinitionsAdapter(session))
        definition = await adapter.get_published_version(version_id)
        checksum = await adapter.get_definition_checksum(version_id)
        published = await adapter.is_version_published(version_id)
        applicable = await adapter.validate_applicability(version_id, None, None)

    assert definition is not None
    assert definition.version_id == version_id
    assert {q.code for q in definition.questions} == {"HAS_SYMPTOM", "SEVERITY", "DETAILS"}
    assert {s.code for s in definition.sections} == {"MAIN"}

    severity = definition.question_by_code("SEVERITY")
    assert severity.section_code == "MAIN"
    assert {o.value_code for o in severity.options} == {"MILD", "SEVERE"}

    # Only the flat rule translates — the nested one on the same target is
    # dropped rather than mistranslated (see module docstring).
    assert len(definition.visibility_rules) == 1
    rule = definition.visibility_rules[0]
    assert rule.target_code == "DETAILS"
    assert rule.operator == "AND"
    assert len(rule.conditions) == 1
    assert rule.conditions[0].source_question_code == "HAS_SYMPTOM"
    assert rule.conditions[0].comparison == "EQUALS"
    assert rule.conditions[0].value is True

    assert definition.checksum and checksum == definition.checksum
    assert published is True
    assert applicable is True


async def test_current_published_version_resolves_by_template_code(client, session_factory):
    from app.modules.screening_runtime.infrastructure.definition_adapter import DefinitionAdapter
    from app.modules.screening_runtime.infrastructure.screening_definitions_adapter import (
        ScreeningDefinitionsAdapter,
    )

    author_id, author_headers, approver_headers = await _author_and_approver_headers(session_factory)
    code = f"RUNTIME_ADAPTER_CODE_{uuid.uuid4().hex[:8]}"
    _template_id, version_id = await make_screening_template(session_factory, actor_id=author_id, code=code)

    from app.modules.screening_definitions.domain.models import ScreeningQuestion, ScreeningSection

    async with session_factory() as session:
        section = ScreeningSection(version_id=version_id, code="MAIN", title={"en": "Main"}, display_order=1)
        session.add(section)
        await session.flush()
        session.add(
            ScreeningQuestion(
                version_id=version_id,
                section_id=section.id,
                code="HAS_SYMPTOM",
                question_type="YES_NO",
                prompt={"en": "Do you have the symptom?"},
                required=True,
                display_order=1,
            )
        )
        await session.commit()

    await client.post(
        f"/api/v1/screening-definitions/versions/{version_id}/submit-review", json={}, headers=author_headers
    )
    await client.post(f"/api/v1/screening-definitions/versions/{version_id}/approve", json={}, headers=approver_headers)
    await client.post(f"/api/v1/screening-definitions/versions/{version_id}/publish", json={}, headers=approver_headers)

    async with session_factory() as session:
        adapter = DefinitionAdapter(port=ScreeningDefinitionsAdapter(session))
        definition = await adapter.get_current_published_version(code)
        missing = await adapter.get_current_published_version("NO_SUCH_TEMPLATE_CODE")

    assert definition is not None
    assert definition.version_id == version_id
    assert definition.template_code == code
    assert missing is None


async def test_unpublished_version_is_not_returned(session_factory):
    from app.modules.screening_runtime.infrastructure.definition_adapter import DefinitionAdapter
    from app.modules.screening_runtime.infrastructure.screening_definitions_adapter import (
        ScreeningDefinitionsAdapter,
    )

    author_id = await make_user_with_role(session_factory, "BACK_OFFICE_REVIEWER")
    _template_id, version_id = await make_screening_template(session_factory, actor_id=author_id)

    async with session_factory() as session:
        adapter = DefinitionAdapter(port=ScreeningDefinitionsAdapter(session))
        definition = await adapter.get_published_version(version_id)
        published = await adapter.is_version_published(version_id)

    assert definition is None
    assert published is False
