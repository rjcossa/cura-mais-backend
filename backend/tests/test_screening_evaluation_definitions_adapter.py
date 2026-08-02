"""Integration tests for Screening Evaluation's real adapter into
Screening Definitions (`app.modules.screening.infrastructure.
screening_definitions_adapter.ScreeningDefinitionsAdapter`) — proving it
correctly translates a real, published Screening Definitions version
(including a fully recursive condition tree, `BETWEEN`/`IS_NOT_EMPTY`
translation, and the action-type vocabulary mismatch between the two
modules) into an `EvaluationDefinition` that the real rule engine
(`app.modules.screening.domain.engine`) then evaluates correctly.

Screening Evaluation's own HTTP-level test suite keeps using the mock
singleton — see this adapter's module docstring for why `api/deps.py`
isn't wired to it by default.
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


async def _publish(client, version_id, author_headers, approver_headers):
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


async def _build_rich_template(client, session_factory):
    """One scoring dimension with a translatable EQUALS contribution, and
    one enabled evaluation rule with a nested AND(leaf, OR(BETWEEN, leaf))
    condition tree and a SET_PRIORITY/ADD_FLAG/BLOCK_BOOKING/
    REQUEST_FOLLOW_UP_QUESTIONNAIRE action mix, plus one *disabled* rule
    that must be excluded entirely. Returns `version_id`.
    """
    from app.modules.screening_definitions.domain.models import (
        ScreeningEvaluationRule,
        ScreeningQuestion,
        ScreeningQuestionOption,
        ScreeningRuleAction,
        ScreeningRuleCondition,
        ScreeningScoringDimension,
        ScreeningScoringRule,
        ScreeningSection,
    )

    author_id, author_headers, approver_headers = await _author_and_approver_headers(session_factory)
    _template_id, version_id = await make_screening_template(
        session_factory, actor_id=author_id, code=f"EVAL_ADAPTER_{uuid.uuid4().hex[:8]}"
    )

    async with session_factory() as session:
        section = ScreeningSection(version_id=version_id, code="MAIN", title={"en": "Main"}, display_order=1)
        session.add(section)
        await session.flush()

        severity = ScreeningQuestion(
            version_id=version_id,
            section_id=section.id,
            code="SEVERITY",
            question_type="SINGLE_CHOICE",
            prompt={"en": "How severe?"},
            required=True,
            display_order=1,
        )
        session.add(severity)
        session.add_all(
            [
                ScreeningQuestion(
                    version_id=version_id,
                    section_id=section.id,
                    code="AGE",
                    question_type="INTEGER",
                    prompt={"en": "Age"},
                    required=True,
                    display_order=2,
                ),
                ScreeningQuestion(
                    version_id=version_id,
                    section_id=section.id,
                    code="NOTES",
                    question_type="SHORT_TEXT",
                    prompt={"en": "Notes"},
                    required=False,
                    display_order=3,
                ),
            ]
        )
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
        await session.flush()

        dimension = ScreeningScoringDimension(
            version_id=version_id,
            code="RISK_SCORE",
            name="Risk score",
            minimum_score=0,
            maximum_score=10,
            aggregation_method="SUM",
        )
        session.add(dimension)
        await session.flush()
        session.add(
            ScreeningScoringRule(
                dimension_id=dimension.id,
                question_code="SEVERITY",
                answer_matcher={"operator": "EQUALS", "value": "SEVERE"},
                score=5,
            )
        )

        urgent_rule = ScreeningEvaluationRule(
            version_id=version_id,
            code="URGENT_RULE",
            name="Urgent rule",
            priority=10,
            rule_category="URGENT",
            stop_processing_on_match=False,
            enabled=True,
        )
        session.add(urgent_rule)
        await session.flush()
        session.add(
            ScreeningRuleCondition(
                rule_id=urgent_rule.id,
                condition_expression={
                    "operator": "AND",
                    "conditions": [
                        {"source_type": "ANSWER", "source_code": "SEVERITY", "comparison": "EQUALS", "value": "SEVERE"},
                        {
                            "operator": "OR",
                            "conditions": [
                                {
                                    "source_type": "ANSWER",
                                    "source_code": "AGE",
                                    "comparison": "BETWEEN",
                                    "value": [18, 65],
                                },
                                {"source_type": "ANSWER", "source_code": "NOTES", "comparison": "IS_NOT_EMPTY"},
                            ],
                        },
                    ],
                },
            )
        )
        session.add_all(
            [
                ScreeningRuleAction(
                    rule_id=urgent_rule.id,
                    action_type="SET_PRIORITY",
                    configuration={"priority": "URGENT"},
                    display_order=0,
                ),
                ScreeningRuleAction(
                    rule_id=urgent_rule.id,
                    action_type="ADD_FLAG",
                    configuration={"flagCode": "SEVERE_SYMPTOM", "severity": "HIGH"},
                    display_order=1,
                ),
                ScreeningRuleAction(
                    rule_id=urgent_rule.id,
                    action_type="BLOCK_BOOKING",
                    configuration={"reasonCode": "NEEDS_REVIEW"},
                    display_order=2,
                ),
                ScreeningRuleAction(
                    rule_id=urgent_rule.id,
                    action_type="REQUEST_FOLLOW_UP_QUESTIONNAIRE",
                    configuration={"templateCode": "FOLLOW_UP"},
                    display_order=3,
                ),
            ]
        )

        disabled_rule = ScreeningEvaluationRule(
            version_id=version_id,
            code="DISABLED_RULE",
            name="Disabled rule",
            priority=1,
            rule_category="STANDARD",
            stop_processing_on_match=False,
            enabled=False,
        )
        session.add(disabled_rule)
        await session.flush()
        session.add(
            ScreeningRuleCondition(
                rule_id=disabled_rule.id,
                condition_expression={
                    "source_type": "ANSWER",
                    "source_code": "SEVERITY",
                    "comparison": "EQUALS",
                    "value": "MILD",
                },
            )
        )
        session.add(
            ScreeningRuleAction(
                rule_id=disabled_rule.id, action_type="SET_PRIORITY", configuration={"priority": "LOW"}, display_order=0
            )
        )

        await session.commit()

    await _publish(client, version_id, author_headers, approver_headers)
    return version_id


async def test_translates_and_evaluates_real_definition_correctly(client, session_factory):
    from app.modules.screening.domain.definitions import RuleCondition, RuleConditionGroup
    from app.modules.screening.domain.engine import (
        RuleEvalContext,
        calculate_scores,
        evaluate_rules,
        resolve_outcome,
    )
    from app.modules.screening.domain.enums import BookingEligibility, Priority
    from app.modules.screening.infrastructure.screening_definitions_adapter import ScreeningDefinitionsAdapter

    version_id = await _build_rich_template(client, session_factory)

    async with session_factory() as session:
        adapter = ScreeningDefinitionsAdapter(session)
        definition = await adapter.get_evaluation_definition(version_id)
        checksum = await adapter.get_definition_checksum(version_id)

    assert definition is not None
    assert definition.checksum == checksum and checksum

    # --- Scoring: the one EQUALS contribution translates cleanly ---
    assert len(definition.scoring_dimensions) == 1
    dimension = definition.scoring_dimensions[0]
    assert dimension.code == "RISK_SCORE"
    assert len(dimension.contributions) == 1
    assert dimension.contributions[0].match_value == "SEVERE"
    assert dimension.contributions[0].points == 5

    # --- Rules: the disabled rule is excluded entirely ---
    assert len(definition.rules) == 1
    rule = definition.rules[0]
    assert rule.code == "URGENT_RULE"

    # --- Condition tree: AND(leaf, OR(AND(GTE,LTE), leaf)) ---
    assert isinstance(rule.condition, RuleConditionGroup) and rule.condition.operator == "AND"
    severity_leaf, or_group = rule.condition.conditions
    assert isinstance(severity_leaf, RuleCondition)
    assert severity_leaf == RuleCondition(
        source_type="ANSWER", reference="SEVERITY", operator="EQUALS", value="SEVERE", value_type="string"
    )
    assert isinstance(or_group, RuleConditionGroup) and or_group.operator == "OR"
    between_group, notes_leaf = or_group.conditions
    assert isinstance(between_group, RuleConditionGroup) and between_group.operator == "AND"
    low, high = between_group.conditions
    assert low == RuleCondition(
        source_type="ANSWER", reference="AGE", operator="GREATER_THAN_OR_EQUAL", value=18, value_type="number"
    )
    assert high == RuleCondition(
        source_type="ANSWER", reference="AGE", operator="LESS_THAN_OR_EQUAL", value=65, value_type="number"
    )
    assert notes_leaf.operator == "IS_PRESENT" and notes_leaf.reference == "NOTES"

    # --- Actions: REQUEST_FOLLOW_UP_QUESTIONNAIRE dropped, BLOCK_BOOKING/ADD_FLAG translated ---
    assert len(rule.actions) == 3
    by_type = {a.action_type: a for a in rule.actions}
    assert by_type["SET_PRIORITY"].parameters["priority"] == "URGENT"
    assert by_type["ADD_FLAG"].parameters["code"] == "SEVERE_SYMPTOM"
    assert by_type["SET_BOOKING_ELIGIBILITY"].parameters["bookingEligibility"] == "BLOCKED"

    # --- End-to-end: the real engine actually produces the right outcome ---
    answers = {
        "SEVERITY": "SEVERE",
        "AGE": 99,
        "NOTES": "some detail",
    }  # AGE outside BETWEEN; NOTES non-empty carries the OR
    scores = calculate_scores(
        list(definition.scoring_dimensions), answers, calculation_version=definition.engine_version
    )
    assert scores[0].raw_score == 5
    ctx = RuleEvalContext(answers=answers, scores={s.dimension_code: s.raw_score for s in scores})
    matches = evaluate_rules(list(definition.rules), ctx)
    assert len(matches) == 1 and matches[0].matched is True
    resolved = resolve_outcome(matches, definition)
    assert resolved.priority == Priority.URGENT.value
    assert resolved.booking_eligibility == BookingEligibility.BLOCKED.value
    assert any(f.code == "SEVERE_SYMPTOM" for f in resolved.flags)


async def test_unsupported_scoring_matcher_operator_fails_safe(client, session_factory):
    """Evaluation's `ScoringContribution` only supports equality/membership
    matching (`domain/engine.py::calculate_scores`), but Screening
    Definitions' `answer_matcher` is a free-form `{operator, value}` dict
    with no operator whitelist at authoring time. An IN/GREATER_THAN/etc.
    matcher can't be faithfully translated — the adapter refuses to serve
    the whole definition rather than silently under-scoring the dimension.
    """
    from app.modules.screening.infrastructure.screening_definitions_adapter import ScreeningDefinitionsAdapter
    from app.modules.screening_definitions.domain.models import (
        ScreeningQuestion,
        ScreeningScoringDimension,
        ScreeningScoringRule,
        ScreeningSection,
    )

    author_id, author_headers, approver_headers = await _author_and_approver_headers(session_factory)
    _template_id, version_id = await make_screening_template(
        session_factory, actor_id=author_id, code=f"EVAL_BADMATCH_{uuid.uuid4().hex[:8]}"
    )

    async with session_factory() as session:
        section = ScreeningSection(version_id=version_id, code="MAIN", title={"en": "Main"}, display_order=1)
        session.add(section)
        await session.flush()
        question = ScreeningQuestion(
            version_id=version_id,
            section_id=section.id,
            code="HAS_SYMPTOM",
            question_type="YES_NO",
            prompt={"en": "Do you have the symptom?"},
            required=True,
            display_order=1,
        )
        session.add(question)
        dimension = ScreeningScoringDimension(
            version_id=version_id, code="RISK_SCORE", name="Risk score", aggregation_method="SUM"
        )
        session.add(dimension)
        await session.flush()
        session.add(
            ScreeningScoringRule(
                dimension_id=dimension.id,
                question_code="HAS_SYMPTOM",
                answer_matcher={"operator": "IN", "value": [True]},
                score=1,
            )
        )
        await session.commit()

    await _publish(client, version_id, author_headers, approver_headers)

    async with session_factory() as session:
        definition = await ScreeningDefinitionsAdapter(session).get_evaluation_definition(version_id)

    assert definition is None


async def test_missing_required_action_configuration_fails_safe(client, session_factory):
    """A SET_PRIORITY action with no `priority` in its configuration is a
    real gap in Screening Definitions' own authoring-time validation (it
    never checks `configuration`'s contents) — the adapter must refuse to
    serve this version rather than silently omit the action.
    """
    from app.modules.screening.infrastructure.screening_definitions_adapter import ScreeningDefinitionsAdapter
    from app.modules.screening_definitions.domain.models import (
        ScreeningEvaluationRule,
        ScreeningQuestion,
        ScreeningRuleAction,
        ScreeningRuleCondition,
        ScreeningSection,
    )

    author_id, author_headers, approver_headers = await _author_and_approver_headers(session_factory)
    _template_id, version_id = await make_screening_template(
        session_factory, actor_id=author_id, code=f"EVAL_BROKEN_{uuid.uuid4().hex[:8]}"
    )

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
        rule = ScreeningEvaluationRule(
            version_id=version_id,
            code="BROKEN_RULE",
            name="Broken rule",
            priority=1,
            rule_category="STANDARD",
            enabled=True,
        )
        session.add(rule)
        await session.flush()
        session.add(
            ScreeningRuleCondition(
                rule_id=rule.id,
                condition_expression={
                    "source_type": "ANSWER",
                    "source_code": "HAS_SYMPTOM",
                    "comparison": "EQUALS",
                    "value": True,
                },
            )
        )
        session.add(ScreeningRuleAction(rule_id=rule.id, action_type="SET_PRIORITY", configuration={}, display_order=0))
        await session.commit()

    await _publish(client, version_id, author_headers, approver_headers)

    async with session_factory() as session:
        definition = await ScreeningDefinitionsAdapter(session).get_evaluation_definition(version_id)

    assert definition is None


async def test_unpublished_version_returns_none(session_factory):
    from app.modules.screening.infrastructure.screening_definitions_adapter import ScreeningDefinitionsAdapter

    author_id = await make_user_with_role(session_factory, "BACK_OFFICE_REVIEWER")
    _template_id, version_id = await make_screening_template(session_factory, actor_id=author_id)

    async with session_factory() as session:
        definition = await ScreeningDefinitionsAdapter(session).get_evaluation_definition(version_id)

    assert definition is None
