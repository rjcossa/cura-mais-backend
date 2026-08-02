"""End-to-end proof of the real `ScreeningResponseSubmitted` delivery
path: Screening Runtime's outbox dispatcher (`application/
outbox_dispatcher.py::_deliver_response_submitted`) constructing
Screening Evaluation's `EvaluationService` fresh, with the real
cross-module adapters, and producing a real, correctly-computed
`ScreeningEvaluation` row — not via the back-office
`simulate-response-submitted` stand-in.

Builds a real, published Screening Definitions version, then inserts the
Screening Runtime side (assignment/session/response-snapshot/outbox row)
directly via ORM — mirroring this test suite's own established
`make_screening_assignment`-style shortcut — rather than driving Runtime's
mock-backed HTTP flow, since Runtime's HTTP layer still resolves
definitions through its own mock singleton (see
`app.modules.screening_runtime.infrastructure.screening_definitions_adapter`'s
module docstring) and would not recognise this *real* published version.
"""

from __future__ import annotations

import datetime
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
    from app.modules.screening_definitions.domain.models import (
        ScreeningEvaluationRule,
        ScreeningQuestion,
        ScreeningQuestionOption,
        ScreeningRuleAction,
        ScreeningRuleCondition,
        ScreeningSection,
    )

    author_id, author_headers, approver_headers = await _author_and_approver_headers(session_factory)
    _template_id, version_id = await make_screening_template(
        session_factory, actor_id=author_id, code=f"DISPATCH_ADAPTER_{uuid.uuid4().hex[:8]}"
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
        rule = ScreeningEvaluationRule(
            version_id=version_id,
            code="URGENT_ON_SEVERE",
            name="Urgent on severe",
            priority=10,
            rule_category="URGENT",
            stop_processing_on_match=True,
            enabled=True,
        )
        session.add(rule)
        await session.flush()
        session.add(
            ScreeningRuleCondition(
                rule_id=rule.id,
                condition_expression={
                    "source_type": "ANSWER",
                    "source_code": "SEVERITY",
                    "comparison": "EQUALS",
                    "value": "SEVERE",
                },
            )
        )
        session.add(
            ScreeningRuleAction(
                rule_id=rule.id, action_type="SET_PRIORITY", configuration={"priority": "URGENT"}, display_order=0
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
    return version_id


async def _enqueue_real_response_submitted(session_factory, *, template_version_id, checksum):
    from app.modules.screening_runtime.domain.events import ScreeningRuntimeEvent
    from app.modules.screening_runtime.domain.models import (
        ScreeningAssignment,
        ScreeningResponseSnapshot,
        ScreeningSession,
    )
    from app.modules.screening_runtime.infrastructure.repositories import SqlAlchemyOutboxRepository

    patient_id = uuid.uuid4()
    async with session_factory() as session:
        assignment = ScreeningAssignment(
            template_version_id=template_version_id,
            patient_id=patient_id,
            source_type="PATIENT_SELF_SERVICE",
            required=True,
            completion_policy="OPTIONAL",
            created_by=patient_id,
        )
        session.add(assignment)
        await session.flush()
        runtime_session = ScreeningSession(
            assignment_id=assignment.id,
            attempt_number=1,
            respondent_user_id=patient_id,
            respondent_type="PATIENT",
            locale="en",
            status="SUBMITTED",
            definition_checksum=checksum,
        )
        session.add(runtime_session)
        await session.flush()
        snapshot = ScreeningResponseSnapshot(
            session_id=runtime_session.id,
            assignment_id=assignment.id,
            template_version_id=template_version_id,
            patient_id=patient_id,
            respondent_user_id=patient_id,
            respondent_type="PATIENT",
            locale="en",
            definition_checksum=checksum,
            snapshot_payload={
                "answers": [
                    {
                        "questionCode": "SEVERITY",
                        "questionType": "SINGLE_CHOICE",
                        "answer": "SEVERE",
                        "visible": True,
                        "answeredAt": "2026-01-01T00:00:00Z",
                    }
                ]
            },
            submitted_at=datetime.datetime.now(datetime.UTC),
        )
        session.add(snapshot)
        await session.flush()

        await SqlAlchemyOutboxRepository(session).enqueue(
            ScreeningRuntimeEvent.RESPONSE_SUBMITTED,
            {
                "sessionId": str(runtime_session.id),
                "snapshotId": str(snapshot.id),
                "assignmentId": str(assignment.id),
                "patientId": str(patient_id),
                "dependantId": None,
                "templateVersionId": str(template_version_id),
                "providerId": None,
                "serviceId": None,
                "appointmentId": None,
            },
            aggregate_id=runtime_session.id,
            aggregate_type="ScreeningSession",
        )
        await session.commit()
        return snapshot.id


async def test_dispatcher_delivers_response_submitted_into_real_evaluation(client, session_factory):
    from sqlalchemy import select

    from app.modules.screening.domain.enums import EvaluationStatus, Priority
    from app.modules.screening.infrastructure.repositories import SqlAlchemyEvaluationRepository
    from app.modules.screening.infrastructure.screening_definitions_adapter import (
        ScreeningDefinitionsAdapter as EvaluationDefinitionsAdapter,
    )
    from app.modules.screening_runtime.application.outbox_dispatcher import dispatch_once
    from app.modules.screening_runtime.domain.models import EventOutbox

    version_id = await _build_and_publish_template(client, session_factory)
    async with session_factory() as session:
        checksum = await EvaluationDefinitionsAdapter(session).get_definition_checksum(version_id)
    assert checksum

    snapshot_id = await _enqueue_real_response_submitted(
        session_factory, template_version_id=version_id, checksum=checksum
    )

    processed = await dispatch_once()
    assert processed == 1

    async with session_factory() as session:
        evaluation = await SqlAlchemyEvaluationRepository(session).get_current_by_snapshot(snapshot_id)
        outbox_status = (
            (
                await session.execute(
                    select(EventOutbox.status).where(EventOutbox.event_type == "ScreeningResponseSubmitted")
                )
            )
            .scalars()
            .all()
        )

    assert evaluation is not None
    assert evaluation.status == EvaluationStatus.COMPLETED.value
    assert evaluation.overall_priority == Priority.URGENT.value
    assert evaluation.template_version_id == version_id
    assert evaluation.definition_checksum == checksum
    assert "PROCESSED" in outbox_status


async def test_dispatcher_delivery_is_idempotent_on_retry(client, session_factory):
    """Re-running `evaluate_response` with the *same* event id (mirroring
    a redelivery after a transient failure) must not create a second
    evaluation for the same response snapshot — spec section 6.
    """
    from app.core.config import get_settings
    from app.modules.identity.application.identity_ports import IdentityQueryService
    from app.modules.identity.infrastructure.repositories import (
        SqlAlchemyRoleRepository,
        SqlAlchemyUserRepository,
    )
    from app.modules.screening.application.evaluation_service import EvaluationService
    from app.modules.screening.infrastructure.identity_adapter import IdentityAdapter
    from app.modules.screening.infrastructure.repositories import (
        SqlAlchemyEvaluationRepository,
        SqlAlchemyFlagRepository,
        SqlAlchemyOutcomeRepository,
        SqlAlchemyProcessedEventRepository,
        SqlAlchemyProviderReviewRepository,
        SqlAlchemyRecommendationRepository,
        SqlAlchemyRuleMatchRepository,
        SqlAlchemyScoreResultRepository,
    )
    from app.modules.screening.infrastructure.repositories import (
        SqlAlchemyOutboxRepository as SqlAlchemyEvaluationOutboxRepository,
    )
    from app.modules.screening.infrastructure.repositories import (
        SqlAlchemyStatusHistoryRepository as SqlAlchemyEvaluationStatusHistoryRepository,
    )
    from app.modules.screening.infrastructure.screening_definitions_adapter import (
        ScreeningDefinitionsAdapter as EvaluationDefinitionsAdapter,
    )
    from app.modules.screening.infrastructure.screening_runtime_adapter import ScreeningRuntimeAdapter

    version_id = await _build_and_publish_template(client, session_factory)
    async with session_factory() as session:
        checksum = await EvaluationDefinitionsAdapter(session).get_definition_checksum(version_id)
    snapshot_id = await _enqueue_real_response_submitted(
        session_factory, template_version_id=version_id, checksum=checksum
    )

    event_id = uuid.uuid4()

    async def _evaluate_once(session):
        identity = IdentityAdapter(
            IdentityQueryService(SqlAlchemyUserRepository(session), SqlAlchemyRoleRepository(session))
        )
        service = EvaluationService(
            SqlAlchemyEvaluationRepository(session),
            SqlAlchemyScoreResultRepository(session),
            SqlAlchemyRuleMatchRepository(session),
            SqlAlchemyOutcomeRepository(session),
            SqlAlchemyFlagRepository(session),
            SqlAlchemyRecommendationRepository(session),
            SqlAlchemyProviderReviewRepository(session),
            SqlAlchemyEvaluationStatusHistoryRepository(session),
            SqlAlchemyProcessedEventRepository(session),
            SqlAlchemyEvaluationOutboxRepository(session),
            EvaluationDefinitionsAdapter(session),
            ScreeningRuntimeAdapter(session),
            identity,
            get_settings(),
        )
        return await service.evaluate_response(
            event_id=event_id, response_snapshot_id=snapshot_id, template_version_id=version_id, patient_id=uuid.uuid4()
        )

    async with session_factory() as session:
        first = await _evaluate_once(session)
        await session.commit()
    async with session_factory() as session:
        second = await _evaluate_once(session)
        await session.commit()

    assert first.id == second.id
