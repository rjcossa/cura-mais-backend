"""Provider review workflow, back-office administration, and appointment
integration queries (spec sections 11, 12, 13, 23.6, 23.8, 23.11).
"""

from __future__ import annotations

import uuid

from tests.conftest import (
    SCREENING_BACKOFFICE_PERMISSIONS,
    SCREENING_PROVIDER_ELEVATED_PERMISSIONS,
    SCREENING_PROVIDER_PERMISSIONS,
    auth_header,
    make_provider,
    make_user_with_role,
    token_for,
)
from tests.test_screening_evaluation import (
    _backoffice_headers,
    _patient,
    _register_definition,
    _simulate,
    action,
    group,
    rule,
)


async def _provider(session_factory, *, elevated: bool = False):
    user_id = await make_user_with_role(session_factory, "DOCTOR")
    provider_id = await make_provider(session_factory, user_id, verification_status="VERIFIED", profile_status="ACTIVE")
    permissions = SCREENING_PROVIDER_ELEVATED_PERMISSIONS if elevated else SCREENING_PROVIDER_PERMISSIONS
    headers = auth_header(await token_for(user_id, ["DOCTOR"], permissions))
    return provider_id, headers


async def _completed_review_evaluation(client, session_factory, *, provider_id, priority="EMERGENCY"):
    bo_headers = await _backoffice_headers(session_factory)
    patient_id, _ = await _patient(session_factory)
    version_id = await _register_definition(
        client,
        bo_headers,
        rules=[
            rule(
                "TRIGGER",
                priority,
                1,
                group("AND"),
                [
                    action("SET_PRIORITY", priority=priority),
                    action("REQUIRE_PROVIDER_REVIEW"),
                ],
            )
        ],
    )
    r = await _simulate(
        client,
        bo_headers,
        version_id=version_id,
        patient_id=patient_id,
        answers={"anything": "yes"},
        provider_id=provider_id,
    )
    assert r.status_code == 200, r.text
    body = r.json()["data"]
    assert body["providerReviewRequired"] is True
    return body["evaluationId"], patient_id, bo_headers


async def _get_review_id(client, bo_headers, evaluation_id):
    detail = await client.get(f"/api/v1/back-office/screening-evaluations/{evaluation_id}", headers=bo_headers)
    assert detail.status_code == 200, detail.text
    return detail.json()["data"]


async def test_review_created_for_assigned_provider_with_due_date(client, session_factory):
    provider_id, provider_headers = await _provider(session_factory)
    evaluation_id, _, _ = await _completed_review_evaluation(client, session_factory, provider_id=provider_id)

    queue = await client.get("/api/v1/providers/me/screening-reviews", headers=provider_headers)
    assert queue.status_code == 200, queue.text
    items = queue.json()["data"]["items"]
    assert len(items) == 1
    assert items[0]["evaluationId"] == evaluation_id
    assert items[0]["status"] == "PENDING"
    assert items[0]["dueAt"] is not None


async def test_unauthorised_provider_cannot_access_review(client, session_factory):
    provider_id, _ = await _provider(session_factory)
    other_provider_id, other_headers = await _provider(session_factory)
    evaluation_id, _, _ = await _completed_review_evaluation(client, session_factory, provider_id=provider_id)

    queue = await client.get("/api/v1/providers/me/screening-reviews", headers=other_headers)
    assert queue.json()["data"]["items"] == []

    async with session_factory() as session:
        from app.modules.screening.infrastructure.repositories import SqlAlchemyProviderReviewRepository

        review = await SqlAlchemyProviderReviewRepository(session).get_for_evaluation(uuid.UUID(evaluation_id))

    denied = await client.get(f"/api/v1/providers/me/screening-reviews/{review.id}", headers=other_headers)
    assert denied.status_code == 403, denied.text


async def test_accept_automated_outcome(client, session_factory):
    provider_id, provider_headers = await _provider(session_factory)
    evaluation_id, _, _ = await _completed_review_evaluation(
        client, session_factory, provider_id=provider_id, priority="URGENT"
    )

    async with session_factory() as session:
        from app.modules.screening.infrastructure.repositories import SqlAlchemyProviderReviewRepository

        review = await SqlAlchemyProviderReviewRepository(session).get_for_evaluation(uuid.UUID(evaluation_id))

    start = await client.post(
        f"/api/v1/providers/me/screening-reviews/{review.id}/start", json={}, headers=provider_headers
    )
    assert start.status_code == 200, start.text
    assert start.json()["data"]["status"] == "IN_PROGRESS"

    complete = await client.post(
        f"/api/v1/providers/me/screening-reviews/{review.id}/complete",
        json={"decision": "ACCEPT_AUTOMATED_OUTCOME", "version": start.json()["data"]["version"]},
        headers=provider_headers,
    )
    assert complete.status_code == 200, complete.text
    body = complete.json()["data"]
    assert body["status"] == "COMPLETED"
    assert body["finalPriority"] == "URGENT"

    duplicate = await client.post(
        f"/api/v1/providers/me/screening-reviews/{review.id}/complete",
        json={"decision": "ACCEPT_AUTOMATED_OUTCOME", "version": body["version"]},
        headers=provider_headers,
    )
    assert duplicate.status_code == 409, duplicate.text
    assert duplicate.json()["error"]["code"] == "SCREENING_PROVIDER_REVIEW_ALREADY_COMPLETED"


async def test_downgrade_emergency_without_elevated_permission_is_rejected(client, session_factory):
    provider_id, provider_headers = await _provider(session_factory)  # not elevated
    evaluation_id, _, _ = await _completed_review_evaluation(
        client, session_factory, provider_id=provider_id, priority="EMERGENCY"
    )

    async with session_factory() as session:
        from app.modules.screening.infrastructure.repositories import SqlAlchemyProviderReviewRepository

        review = await SqlAlchemyProviderReviewRepository(session).get_for_evaluation(uuid.UUID(evaluation_id))

    resp = await client.post(
        f"/api/v1/providers/me/screening-reviews/{review.id}/complete",
        json={
            "decision": "DOWNGRADE_PRIORITY",
            "finalPriority": "STANDARD",
            "comments": "Patient is stable now.",
            "version": review.version,
        },
        headers=provider_headers,
    )
    assert resp.status_code == 403, resp.text
    assert resp.json()["error"]["code"] == "SCREENING_PRIORITY_DOWNGRADE_NOT_AUTHORISED"


async def test_downgrade_emergency_with_elevated_permission_requires_comments_and_audits(client, session_factory):
    provider_id, provider_headers = await _provider(session_factory, elevated=True)
    evaluation_id, _, _ = await _completed_review_evaluation(
        client, session_factory, provider_id=provider_id, priority="EMERGENCY"
    )

    async with session_factory() as session:
        from app.modules.screening.infrastructure.repositories import SqlAlchemyProviderReviewRepository

        review = await SqlAlchemyProviderReviewRepository(session).get_for_evaluation(uuid.UUID(evaluation_id))

    # Comments are mandatory for overrides.
    missing_comments = await client.post(
        f"/api/v1/providers/me/screening-reviews/{review.id}/complete",
        json={"decision": "DOWNGRADE_PRIORITY", "finalPriority": "STANDARD", "version": review.version},
        headers=provider_headers,
    )
    assert missing_comments.status_code == 422, missing_comments.text

    ok = await client.post(
        f"/api/v1/providers/me/screening-reviews/{review.id}/complete",
        json={
            "decision": "DOWNGRADE_PRIORITY",
            "finalPriority": "STANDARD",
            "bookingEligibility": "ALLOWED",
            "comments": "Re-assessed on call — patient is stable, safe to proceed.",
            "version": review.version,
        },
        headers=provider_headers,
    )
    assert ok.status_code == 200, ok.text
    body = ok.json()["data"]
    assert body["finalPriority"] == "STANDARD"
    assert body["bookingEligibility"] == "ALLOWED"

    async with session_factory() as session:
        from app.modules.screening.infrastructure.repositories import (
            SqlAlchemyOutcomeRepository,
            SqlAlchemyProviderReviewHistoryRepository,
        )

        history = await SqlAlchemyProviderReviewHistoryRepository(session).list_for_review(review.id)
        assert any(h.action == "COMPLETED" and h.reason for h in history)

        outcomes = await SqlAlchemyOutcomeRepository(session).list_for_evaluation(uuid.UUID(evaluation_id))
        automated = [o for o in outcomes if o.source_type == "AUTOMATED_RULE" and o.outcome_type == "TRIAGE_PRIORITY"]
        reviewed = [o for o in outcomes if o.source_type == "PROVIDER_REVIEW" and o.outcome_type == "TRIAGE_PRIORITY"]
        # Automated outcome remains immutable — still EMERGENCY.
        assert automated[0].outcome_code == "EMERGENCY"
        assert reviewed[0].outcome_code == "STANDARD"


async def test_request_more_information_triggers_follow_up_assignment(client, session_factory):
    provider_id, provider_headers = await _provider(session_factory)
    evaluation_id, patient_id, _ = await _completed_review_evaluation(
        client, session_factory, provider_id=provider_id, priority="URGENT"
    )

    async with session_factory() as session:
        from app.modules.screening.infrastructure.repositories import SqlAlchemyProviderReviewRepository

        review = await SqlAlchemyProviderReviewRepository(session).get_for_evaluation(uuid.UUID(evaluation_id))

    from app.modules.screening.infrastructure.responses_adapter import get_response_snapshot_adapter

    before = len(get_response_snapshot_adapter().follow_up_assignments)

    resp = await client.post(
        f"/api/v1/providers/me/screening-reviews/{review.id}/request-information",
        json={"comments": "Please clarify symptom duration.", "version": review.version},
        headers=provider_headers,
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["decision"] == "REQUEST_MORE_INFORMATION"
    assert len(get_response_snapshot_adapter().follow_up_assignments) == before + 1


async def test_backoffice_search_filters_by_status_and_priority(client, session_factory):
    bo_headers = await _backoffice_headers(session_factory)
    patient_id, _ = await _patient(session_factory)
    version_id = await _register_definition(
        client,
        bo_headers,
        rules=[rule("EMERG", "EMERGENCY", 1, group("AND"), [action("SET_PRIORITY", priority="EMERGENCY")])],
    )
    r = await _simulate(client, bo_headers, version_id=version_id, patient_id=patient_id, answers={"anything": "yes"})
    assert r.json()["data"]["overallPriority"] == "EMERGENCY"

    search = await client.get(
        "/api/v1/back-office/screening-evaluations?priority=EMERGENCY&status=COMPLETED", headers=bo_headers
    )
    assert search.status_code == 200, search.text
    body = search.json()["data"]
    assert body["total"] >= 1
    assert all(item["overallPriority"] == "EMERGENCY" for item in body["items"])


async def test_backoffice_escalate_requires_clinical_role_for_override(client, session_factory):
    non_clinical_user = await make_user_with_role(session_factory, "BACK_OFFICE_REVIEWER")
    non_clinical_headers = auth_header(
        await token_for(non_clinical_user, ["BACK_OFFICE_REVIEWER"], SCREENING_BACKOFFICE_PERMISSIONS)
    )
    clinical_headers = await _backoffice_headers(
        session_factory
    )  # BACK_OFFICE_APPROVER — has SCREENING_PRIORITY_OVERRIDE

    patient_id, _ = await _patient(session_factory)
    version_id = await _register_definition(client, clinical_headers, rules=[])
    r = await _simulate(
        client, clinical_headers, version_id=version_id, patient_id=patient_id, answers={"anything": "yes"}
    )
    evaluation_id = r.json()["data"]["evaluationId"]

    denied = await client.post(
        f"/api/v1/back-office/screening-evaluations/{evaluation_id}/escalate",
        json={"comments": "Escalating for review.", "overridePriority": "URGENT"},
        headers=non_clinical_headers,
    )
    assert denied.status_code == 403, denied.text
    assert denied.json()["error"]["code"] == "SCREENING_ESCALATION_NOT_CLINICAL"

    allowed = await client.post(
        f"/api/v1/back-office/screening-evaluations/{evaluation_id}/escalate",
        json={"comments": "Clinical review confirms higher urgency.", "overridePriority": "URGENT"},
        headers=clinical_headers,
    )
    assert allowed.status_code == 200, allowed.text
    assert allowed.json()["data"]["overallPriority"] == "URGENT"

    # A non-clinical escalation with no override is always allowed — it
    # only adds an audit trail entry, no clinical decision.
    audit_only = await client.post(
        f"/api/v1/back-office/screening-evaluations/{evaluation_id}/escalate",
        json={"comments": "Flagging for awareness only."},
        headers=non_clinical_headers,
    )
    assert audit_only.status_code == 200, audit_only.text


async def test_appointment_integration_queries(client, session_factory):
    bo_headers = await _backoffice_headers(session_factory)
    patient_id, _ = await _patient(session_factory)
    appointment_id = uuid.uuid4()
    version_id = await _register_definition(
        client,
        bo_headers,
        rules=[
            rule(
                "BLOCK",
                "STANDARD",
                1,
                group("AND"),
                [
                    action("SET_PRIORITY", priority="STANDARD"),
                    action("SET_BOOKING_ELIGIBILITY", bookingEligibility="BLOCKED"),
                ],
            )
        ],
    )
    r = await _simulate(
        client,
        bo_headers,
        version_id=version_id,
        patient_id=patient_id,
        answers={"anything": "yes"},
        appointment_id=appointment_id,
    )
    assert r.json()["data"]["bookingEligibility"] == "BLOCKED"

    from app.core.database import get_session_factory
    from app.modules.screening.application.query_service import ScreeningQueryService
    from app.modules.screening.infrastructure.repositories import (
        SqlAlchemyEvaluationRepository,
        SqlAlchemyFlagRepository,
        SqlAlchemyOutcomeRepository,
        SqlAlchemyProviderReviewRepository,
        SqlAlchemyRecommendationRepository,
        SqlAlchemyRuleMatchRepository,
        SqlAlchemyScoreResultRepository,
    )

    async with get_session_factory()() as session:
        query = ScreeningQueryService(
            SqlAlchemyEvaluationRepository(session),
            SqlAlchemyScoreResultRepository(session),
            SqlAlchemyRuleMatchRepository(session),
            SqlAlchemyOutcomeRepository(session),
            SqlAlchemyFlagRepository(session),
            SqlAlchemyRecommendationRepository(session),
            SqlAlchemyProviderReviewRepository(session),
        )
        assert await query.is_booking_allowed(appointment_id) is False
        assert await query.get_screening_priority(appointment_id) == "STANDARD"
        assert await query.is_provider_review_complete(appointment_id) is True  # not required for this evaluation
        assert await query.is_booking_allowed(uuid.uuid4()) is True  # no evaluation at all -> nothing to block on


async def test_no_appointment_context_still_completes(client, session_factory):
    bo_headers = await _backoffice_headers(session_factory)
    patient_id, _ = await _patient(session_factory)
    version_id = await _register_definition(client, bo_headers, rules=[])
    r = await _simulate(client, bo_headers, version_id=version_id, patient_id=patient_id, answers={"anything": "yes"})
    assert r.json()["data"]["status"] == "COMPLETED"
