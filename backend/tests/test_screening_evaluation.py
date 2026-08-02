"""Evaluation orchestration, fail-safe, idempotency, emergency handling,
patient-facing results, and re-evaluation (spec sections 6, 7, 9, 10, 12.2,
22.3, 23.1, 23.4, 23.5, 23.7, 23.10) — driven through the real HTTP API
against real Postgres, same convention as every other module's tests.
"""

from __future__ import annotations

import uuid

from tests.conftest import (
    SCREENING_BACKOFFICE_ELEVATED_PERMISSIONS,
    SCREENING_PATIENT_PERMISSIONS,
    auth_header,
    make_user_with_role,
    token_for,
)


def leaf(reference, operator, value=None, value_type="string", source_type="ANSWER"):
    return {
        "sourceType": source_type,
        "reference": reference,
        "operator": operator,
        "value": value,
        "valueType": value_type,
    }


def group(operator, *conditions):
    return {"operator": operator, "conditions": list(conditions)}


def action(action_type, **parameters):
    return {"actionType": action_type, "parameters": parameters}


def rule(code, category, priority, condition, actions, stop_on_match=False):
    return {
        "code": code,
        "category": category,
        "priority": priority,
        "condition": condition,
        "actions": actions,
        "stopOnMatch": stop_on_match,
    }


async def _backoffice_headers(session_factory):
    user_id = await make_user_with_role(session_factory, "BACK_OFFICE_APPROVER")
    return auth_header(await token_for(user_id, ["BACK_OFFICE_APPROVER"], SCREENING_BACKOFFICE_ELEVATED_PERMISSIONS))


async def _patient(session_factory):
    patient_id = await make_user_with_role(session_factory, "PATIENT")
    headers = auth_header(await token_for(patient_id, ["PATIENT"], SCREENING_PATIENT_PERMISSIONS))
    return patient_id, headers


async def _register_definition(
    client,
    headers,
    *,
    rules,
    checksum="checksum-v1",
    default_priority="STANDARD",
    default_booking_eligibility="ALLOWED",
):
    version_id = uuid.uuid4()
    body = {
        "versionId": str(version_id),
        "checksum": checksum,
        "engineVersion": "1.0.0",
        "scoringDimensions": [],
        "rules": rules,
        "defaultPriority": default_priority,
        "defaultBookingEligibility": default_booking_eligibility,
    }
    r = await client.post("/api/v1/back-office/screening-evaluations/definitions", json=body, headers=headers)
    assert r.status_code == 200, r.text
    return version_id


async def _simulate(
    client,
    headers,
    *,
    version_id,
    patient_id,
    answers,
    provider_id=None,
    appointment_id=None,
    expected_checksum=None,
    snapshot_id=None,
    event_id=None,
):
    body = {
        "eventId": str(event_id or uuid.uuid4()),
        "responseSnapshotId": str(snapshot_id or uuid.uuid4()),
        "templateVersionId": str(version_id),
        "patientId": str(patient_id),
        "answers": answers,
    }
    if provider_id:
        body["providerId"] = str(provider_id)
    if appointment_id:
        body["appointmentId"] = str(appointment_id)
    if expected_checksum is not None:
        body["expectedDefinitionChecksum"] = expected_checksum
    r = await client.post(
        "/api/v1/back-office/screening-evaluations/simulate-response-submitted", json=body, headers=headers
    )
    return r


async def test_successful_standard_evaluation(client, session_factory):
    bo_headers = await _backoffice_headers(session_factory)
    patient_id, patient_headers = await _patient(session_factory)

    version_id = await _register_definition(
        client,
        bo_headers,
        rules=[
            rule(
                "STANDARD_PATH",
                "STANDARD",
                10,
                group("AND", leaf("feelsOk", "IS_TRUE", value_type="boolean")),
                [
                    action("SET_PRIORITY", priority="STANDARD"),
                    action("SET_BOOKING_ELIGIBILITY", bookingEligibility="ALLOWED"),
                    action(
                        "ADD_RECOMMENDATION",
                        code="STANDARD_OK",
                        audience="PATIENT",
                        messageTemplateCode="PROCEED_TO_STANDARD_CONSULTATION",
                    ),
                ],
            )
        ],
    )

    r = await _simulate(client, bo_headers, version_id=version_id, patient_id=patient_id, answers={"feelsOk": True})
    assert r.status_code == 200, r.text
    body = r.json()["data"]
    assert body["status"] == "COMPLETED"
    assert body["overallPriority"] == "STANDARD"
    assert body["bookingEligibility"] == "ALLOWED"
    assert body["providerReviewRequired"] is False
    evaluation_id = body["evaluationId"]

    r2 = await client.get(f"/api/v1/screenings/results/{evaluation_id}", headers=patient_headers)
    assert r2.status_code == 200, r2.text
    result = r2.json()["data"]
    assert result["priority"] == "STANDARD"
    assert result["isDiagnosis"] is False
    assert result["bookingEligibility"] == "ALLOWED"
    assert result["emergencyAcknowledgementRequired"] is False
    assert any(g["code"] == "STANDARD_OK" for g in result["guidance"])


async def test_duplicate_event_is_idempotent(client, session_factory):
    bo_headers = await _backoffice_headers(session_factory)
    patient_id, _ = await _patient(session_factory)
    version_id = await _register_definition(client, bo_headers, rules=[])

    event_id = uuid.uuid4()
    snapshot_id = uuid.uuid4()
    r1 = await _simulate(
        client,
        bo_headers,
        version_id=version_id,
        patient_id=patient_id,
        answers={"a": 1},
        event_id=event_id,
        snapshot_id=snapshot_id,
    )
    r2 = await _simulate(
        client,
        bo_headers,
        version_id=version_id,
        patient_id=patient_id,
        answers={"a": 1},
        event_id=event_id,
        snapshot_id=snapshot_id,
    )
    assert r1.status_code == 200 and r2.status_code == 200
    assert r1.json()["data"]["evaluationId"] == r2.json()["data"]["evaluationId"]

    from app.modules.screening.infrastructure.repositories import SqlAlchemyEvaluationRepository

    async with session_factory() as session:
        repo = SqlAlchemyEvaluationRepository(session)
        current = await repo.get_current_by_snapshot(snapshot_id)
        assert current is not None
        assert str(current.id) == r1.json()["data"]["evaluationId"]


async def test_missing_snapshot_fails_safe():
    """Drives `EvaluationService` directly (no HTTP) — the back-office
    simulate endpoint always registers a snapshot before evaluating, so
    the only way to exercise "snapshot genuinely missing" is to call the
    service with a `responseSnapshotId` nothing ever registered.
    """
    from app.core.config import get_settings
    from app.core.database import get_session_factory
    from app.modules.identity.application.identity_ports import IdentityQueryService
    from app.modules.identity.infrastructure.repositories import (
        SqlAlchemyRoleRepository,
        SqlAlchemyUserRepository,
    )
    from app.modules.screening.application.evaluation_service import EvaluationService
    from app.modules.screening.infrastructure.definitions_adapter import get_definitions_adapter
    from app.modules.screening.infrastructure.identity_adapter import IdentityAdapter
    from app.modules.screening.infrastructure.repositories import (
        SqlAlchemyEvaluationRepository,
        SqlAlchemyFlagRepository,
        SqlAlchemyOutboxRepository,
        SqlAlchemyOutcomeRepository,
        SqlAlchemyProcessedEventRepository,
        SqlAlchemyProviderReviewRepository,
        SqlAlchemyRecommendationRepository,
        SqlAlchemyRuleMatchRepository,
        SqlAlchemyScoreResultRepository,
        SqlAlchemyStatusHistoryRepository,
    )
    from app.modules.screening.infrastructure.responses_adapter import get_response_snapshot_adapter

    session_factory = get_session_factory()
    async with session_factory() as session:
        service = EvaluationService(
            SqlAlchemyEvaluationRepository(session),
            SqlAlchemyScoreResultRepository(session),
            SqlAlchemyRuleMatchRepository(session),
            SqlAlchemyOutcomeRepository(session),
            SqlAlchemyFlagRepository(session),
            SqlAlchemyRecommendationRepository(session),
            SqlAlchemyProviderReviewRepository(session),
            SqlAlchemyStatusHistoryRepository(session),
            SqlAlchemyProcessedEventRepository(session),
            SqlAlchemyOutboxRepository(session),
            get_definitions_adapter(),
            get_response_snapshot_adapter(),
            IdentityAdapter(IdentityQueryService(SqlAlchemyUserRepository(session), SqlAlchemyRoleRepository(session))),
            get_settings(),
        )
        evaluation = await service.evaluate_response(
            event_id=uuid.uuid4(),
            response_snapshot_id=uuid.uuid4(),
            template_version_id=uuid.uuid4(),
            patient_id=uuid.uuid4(),
        )
        await session.commit()

    assert evaluation.status == "FAILED"
    assert evaluation.failure_code == "SCREENING_SNAPSHOT_NOT_FOUND"
    assert evaluation.overall_priority == "UNDETERMINED"
    assert evaluation.booking_eligibility == "REVIEW_REQUIRED"


async def test_definition_checksum_mismatch_fails_safe(client, session_factory):
    bo_headers = await _backoffice_headers(session_factory)
    patient_id, _ = await _patient(session_factory)
    version_id = await _register_definition(client, bo_headers, rules=[], checksum="checksum-current")

    r = await _simulate(
        client, bo_headers, version_id=version_id, patient_id=patient_id, answers={}, expected_checksum="checksum-stale"
    )
    assert r.status_code == 200, r.text
    body = r.json()["data"]
    assert body["status"] == "FAILED"
    assert body["overallPriority"] == "UNDETERMINED"
    assert body["bookingEligibility"] == "REVIEW_REQUIRED"


async def test_unsupported_action_requires_manual_review(client, session_factory):
    bo_headers = await _backoffice_headers(session_factory)
    patient_id, _ = await _patient(session_factory)
    version_id = await _register_definition(
        client,
        bo_headers,
        rules=[rule("BAD_RULE", "STANDARD", 1, group("AND"), [action("RUN_ARBITRARY_SCRIPT")])],
    )

    r = await _simulate(client, bo_headers, version_id=version_id, patient_id=patient_id, answers={"anything": "yes"})
    assert r.status_code == 200, r.text
    body = r.json()["data"]
    assert body["status"] == "REQUIRES_MANUAL_REVIEW"
    assert body["overallPriority"] == "UNDETERMINED"


async def test_emergency_rule_takes_precedence_over_standard(client, session_factory):
    bo_headers = await _backoffice_headers(session_factory)
    patient_id, patient_headers = await _patient(session_factory)

    version_id = await _register_definition(
        client,
        bo_headers,
        rules=[
            rule(
                "EMERGENCY_CHEST_PAIN",
                "EMERGENCY",
                1,
                group("AND", leaf("severeChestPain", "IS_TRUE", value_type="boolean")),
                [
                    action("SET_PRIORITY", priority="EMERGENCY"),
                    action("ADD_FLAG", code="POSSIBLE_EMERGENCY", severity="CRITICAL"),
                    action(
                        "ADD_RECOMMENDATION",
                        code="SEEK_HELP",
                        audience="PATIENT",
                        messageTemplateCode="SEEK_EMERGENCY_HELP",
                    ),
                ],
                stop_on_match=True,
            ),
            rule(
                "STANDARD_FALLBACK",
                "STANDARD",
                100,
                group("AND"),
                [action("SET_PRIORITY", priority="STANDARD")],
            ),
        ],
    )

    r = await _simulate(
        client, bo_headers, version_id=version_id, patient_id=patient_id, answers={"severeChestPain": True}
    )
    assert r.status_code == 200, r.text
    body = r.json()["data"]
    assert body["overallPriority"] == "EMERGENCY"
    assert body["bookingEligibility"] == "BLOCKED"
    evaluation_id = body["evaluationId"]

    detail = await client.get(f"/api/v1/back-office/screening-evaluations/{evaluation_id}", headers=bo_headers)
    assert detail.status_code == 200, detail.text
    detail_body = detail.json()["data"]
    assert detail_body["emergencyAcknowledgementRequired"] is True
    assert any(f["flagCode"] == "POSSIBLE_EMERGENCY" and f["severity"] == "CRITICAL" for f in detail_body["flags"])
    matches_by_code = {m["ruleCode"]: m for m in detail_body["ruleMatches"]}
    assert matches_by_code["EMERGENCY_CHEST_PAIN"]["matched"] is True
    assert matches_by_code["STANDARD_FALLBACK"]["matched"] is True
    assert matches_by_code["STANDARD_FALLBACK"]["appliedActions"] == []  # stopped by the emergency rule

    result = await client.get(f"/api/v1/screenings/results/{evaluation_id}", headers=patient_headers)
    result_body = result.json()["data"]
    assert result_body["priority"] == "EMERGENCY"
    assert result_body["isDiagnosis"] is False
    assert result_body["disclaimer"] is not None
    assert any(g["code"] == "SEEK_HELP" for g in result_body["guidance"])


async def test_emergency_acknowledgement_flow(client, session_factory):
    bo_headers = await _backoffice_headers(session_factory)
    patient_id, patient_headers = await _patient(session_factory)
    other_patient_id, other_headers = await _patient(session_factory)

    version_id = await _register_definition(
        client,
        bo_headers,
        rules=[rule("EMERGENCY", "EMERGENCY", 1, group("AND"), [action("SET_PRIORITY", priority="EMERGENCY")])],
    )
    r = await _simulate(client, bo_headers, version_id=version_id, patient_id=patient_id, answers={"anything": "yes"})
    assert r.json()["data"]["status"] == "COMPLETED"
    evaluation_id = r.json()["data"]["evaluationId"]

    # Another patient may not acknowledge this evaluation.
    denied = await client.post(
        f"/api/v1/screenings/results/{evaluation_id}/emergency-acknowledgements",
        json={"acknowledged": True, "selectedAction": "SEEK_EMERGENCY_HELP"},
        headers=other_headers,
    )
    assert denied.status_code == 403, denied.text

    ack = await client.post(
        f"/api/v1/screenings/results/{evaluation_id}/emergency-acknowledgements",
        json={
            "acknowledged": True,
            "selectedAction": "SEEK_EMERGENCY_HELP",
            "displayedEmergencyContactCode": "MZ_EMERGENCY_DEFAULT",
        },
        headers=patient_headers,
    )
    assert ack.status_code == 200, ack.text
    ack_body = ack.json()["data"]
    assert ack_body["guidanceVersion"] == "1.0.0"
    assert ack_body["bookingEligibility"] == "BLOCKED"  # unchanged by acknowledgement

    duplicate = await client.post(
        f"/api/v1/screenings/results/{evaluation_id}/emergency-acknowledgements",
        json={"acknowledged": True},
        headers=patient_headers,
    )
    assert duplicate.status_code == 409, duplicate.text


async def test_acknowledgement_not_required_for_standard_result(client, session_factory):
    bo_headers = await _backoffice_headers(session_factory)
    patient_id, patient_headers = await _patient(session_factory)
    version_id = await _register_definition(client, bo_headers, rules=[])
    r = await _simulate(client, bo_headers, version_id=version_id, patient_id=patient_id, answers={"anything": "yes"})
    assert r.json()["data"]["status"] == "COMPLETED"
    evaluation_id = r.json()["data"]["evaluationId"]

    resp = await client.post(
        f"/api/v1/screenings/results/{evaluation_id}/emergency-acknowledgements",
        json={"acknowledged": True},
        headers=patient_headers,
    )
    assert resp.status_code == 409, resp.text


async def test_failed_evaluation_patient_result_is_safe_and_non_diagnostic(client, session_factory):
    bo_headers = await _backoffice_headers(session_factory)
    patient_id, patient_headers = await _patient(session_factory)
    version_id = await _register_definition(client, bo_headers, rules=[], checksum="v-real")
    r = await _simulate(
        client, bo_headers, version_id=version_id, patient_id=patient_id, answers={}, expected_checksum="v-stale"
    )
    evaluation_id = r.json()["data"]["evaluationId"]

    result = await client.get(f"/api/v1/screenings/results/{evaluation_id}", headers=patient_headers)
    assert result.status_code == 200, result.text
    body = result.json()["data"]
    assert body["status"] == "FAILED"
    assert body["priority"] is None
    assert body["label"] is None
    assert any(g["code"] == "SCREENING_RESULT_UNAVAILABLE" for g in body["guidance"])


async def test_other_patient_cannot_read_result(client, session_factory):
    bo_headers = await _backoffice_headers(session_factory)
    patient_id, _ = await _patient(session_factory)
    _, other_headers = await _patient(session_factory)
    version_id = await _register_definition(client, bo_headers, rules=[])
    r = await _simulate(client, bo_headers, version_id=version_id, patient_id=patient_id, answers={})
    evaluation_id = r.json()["data"]["evaluationId"]

    denied = await client.get(f"/api/v1/screenings/results/{evaluation_id}", headers=other_headers)
    assert denied.status_code == 404, denied.text


async def test_retry_failed_evaluation_creates_new_superseding_old(client, session_factory):
    bo_headers = await _backoffice_headers(session_factory)
    patient_id, _ = await _patient(session_factory)
    version_id = await _register_definition(client, bo_headers, rules=[], checksum="v-real")
    r = await _simulate(
        client, bo_headers, version_id=version_id, patient_id=patient_id, answers={}, expected_checksum="v-stale"
    )
    old_evaluation_id = r.json()["data"]["evaluationId"]
    assert r.json()["data"]["status"] == "FAILED"

    retry = await client.post(
        f"/api/v1/back-office/screening-evaluations/{old_evaluation_id}/retry", json={}, headers=bo_headers
    )
    assert retry.status_code == 200, retry.text
    retry_body = retry.json()["data"]
    assert retry_body["evaluationId"] != old_evaluation_id
    assert retry_body["supersedesEvaluationId"] == old_evaluation_id

    old_detail = await client.get(f"/api/v1/back-office/screening-evaluations/{old_evaluation_id}", headers=bo_headers)
    assert old_detail.json()["data"]["status"] == "SUPERSEDED"


async def test_reevaluate_completed_result_without_authority_is_rejected(client, session_factory):
    bo_headers = await _backoffice_headers(session_factory)
    patient_id, _ = await _patient(session_factory)
    version_id = await _register_definition(client, bo_headers, rules=[])
    r = await _simulate(client, bo_headers, version_id=version_id, patient_id=patient_id, answers={"anything": "yes"})
    evaluation_id = r.json()["data"]["evaluationId"]
    assert r.json()["data"]["status"] == "COMPLETED"

    retry = await client.post(
        f"/api/v1/back-office/screening-evaluations/{evaluation_id}/retry", json={}, headers=bo_headers
    )
    assert retry.status_code == 409, retry.text
    assert retry.json()["error"]["code"] == "SCREENING_REEVALUATION_NOT_ALLOWED"
