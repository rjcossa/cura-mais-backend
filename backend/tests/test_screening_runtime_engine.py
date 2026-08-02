"""Unit tests for the pure domain engine (visibility evaluation, progress
calculation, answer validation) and integration tests for scheduled-task
expiry (agent-2 spec sections 25.4, 25.6, 25.9, 25.10).
"""

from __future__ import annotations

import datetime
import uuid

import pytest

from app.modules.screening_runtime.application.answer_validator import validate_answer
from app.modules.screening_runtime.domain.exceptions import ScreeningRuntimeError
from app.modules.screening_runtime.domain.navigation import compute_visibility
from app.modules.screening_runtime.domain.rules import compute_progress
from app.shared.screening_definitions.port import (
    PublishedDefinition,
    PublishedOption,
    PublishedQuestion,
    PublishedSection,
    VisibilityCondition,
    VisibilityRule,
)
from tests.conftest import (
    SCREENING_RUNTIME_PATIENT_PERMISSIONS,
    auth_header,
    make_screening_assignment,
    make_user_with_role,
    register_test_screening_definition,
    start_test_screening_session,
    token_for,
)


def _minimal_definition(**overrides) -> PublishedDefinition:
    defaults = dict(
        template_id=uuid.uuid4(),
        version_id=uuid.uuid4(),
        version_number=1,
        template_code="T",
        name="T",
        default_language="en",
        checksum="c1",
        sections=[PublishedSection(code="MAIN", title={"en": "Main"}, display_order=1)],
        questions=[],
        visibility_rules=[],
    )
    defaults.update(overrides)
    return PublishedDefinition(**defaults)


def test_visibility_fails_safe_on_malformed_comparison():
    definition = _minimal_definition(
        questions=[
            PublishedQuestion(
                id=uuid.uuid4(), code="Q1", question_type="YES_NO", section_code="MAIN", prompt={"en": "Q1"}
            ),
            PublishedQuestion(
                id=uuid.uuid4(), code="Q2", question_type="YES_NO", section_code="MAIN", prompt={"en": "Q2"}
            ),
        ],
        visibility_rules=[
            VisibilityRule(
                target_type="QUESTION",
                target_code="Q2",
                operator="AND",
                conditions=[
                    VisibilityCondition(source_question_code="Q1", comparison="NOT_A_REAL_COMPARISON", value=True)
                ],
            )
        ],
    )
    # Q1 answered so the condition is actually evaluated (not short-circuited
    # by "no answer yet").
    result = compute_visibility(definition, {"Q1": True})
    assert result.question_visible["Q2"] is True  # fails open rather than raising


def test_progress_uses_only_visible_questions():
    definition = _minimal_definition(
        questions=[
            PublishedQuestion(
                id=uuid.uuid4(),
                code="A",
                question_type="YES_NO",
                section_code="MAIN",
                prompt={"en": "A"},
                required=True,
            ),
            PublishedQuestion(
                id=uuid.uuid4(),
                code="B",
                question_type="YES_NO",
                section_code="MAIN",
                prompt={"en": "B"},
                required=True,
            ),
        ],
    )
    question_visible = {"A": True, "B": False}  # B hidden
    progress = compute_progress(definition, question_visible, answered_codes={"A"})
    assert progress.visible_question_count == 1
    assert progress.required_visible_question_count == 1
    assert progress.ready_to_submit is True  # B hidden -> doesn't block


def test_answer_validator_rejects_unknown_option():
    question = PublishedQuestion(
        id=uuid.uuid4(),
        code="Q",
        question_type="SINGLE_CHOICE",
        section_code="MAIN",
        prompt={"en": "Q"},
        options=[
            PublishedOption(value_code="A", label={"en": "A"}),
            PublishedOption(value_code="B", label={"en": "B"}),
        ],
    )
    with pytest.raises(ScreeningRuntimeError) as exc_info:
        validate_answer(question, "C")
    assert exc_info.value.code == "SCREENING_ANSWER_INVALID"


def test_answer_validator_blood_pressure_hard_range():
    question = PublishedQuestion(
        id=uuid.uuid4(), code="BP", question_type="BLOOD_PRESSURE", section_code="MAIN", prompt={"en": "BP"}
    )
    result = validate_answer(question, {"systolic": 120, "diastolic": 80, "unit": "MMHG"})
    assert result.value == {"systolic": 120, "diastolic": 80, "unit": "MMHG"}

    with pytest.raises(ScreeningRuntimeError):
        validate_answer(question, {"systolic": 80, "diastolic": 120, "unit": "MMHG"})  # diastolic > systolic


def test_answer_validator_medication_list_requires_name():
    question = PublishedQuestion(
        id=uuid.uuid4(), code="MEDS", question_type="MEDICATION_LIST", section_code="MAIN", prompt={"en": "Meds"}
    )
    result = validate_answer(question, [{"name": "Paracetamol", "dosage": "500mg"}])
    assert result.value[0]["name"] == "Paracetamol"

    with pytest.raises(ScreeningRuntimeError):
        validate_answer(question, [{"dosage": "500mg"}])


async def _patient(session_factory):
    user_id = await make_user_with_role(session_factory, "PATIENT")
    token = await token_for(user_id, roles=["PATIENT"], permissions=SCREENING_RUNTIME_PATIENT_PERMISSIONS)
    return user_id, auth_header(token)


async def test_assignment_expires_at_due_date(client, session_factory):
    from app.modules.identity.application.identity_ports import IdentityQueryService
    from app.modules.identity.infrastructure.repositories import (
        SqlAlchemyRoleRepository,
        SqlAlchemyUserRepository,
    )
    from app.modules.screening_runtime.application.assignment_service import AssignmentService
    from app.modules.screening_runtime.infrastructure.definition_adapter import DefinitionAdapter
    from app.modules.screening_runtime.infrastructure.patients_adapter import PatientsAdapter
    from app.modules.screening_runtime.infrastructure.providers_adapter import ProvidersAdapter
    from app.modules.screening_runtime.infrastructure.repositories import (
        SqlAlchemyAssignmentRepository,
        SqlAlchemyOutboxRepository,
        SqlAlchemyStatusHistoryRepository,
    )

    patient_id, _headers = await _patient(session_factory)
    definition = register_test_screening_definition()
    assignment_id = await make_screening_assignment(
        session_factory,
        patient_id=patient_id,
        template_version_id=definition.version_id,
        due_at=datetime.datetime.now(datetime.UTC) - datetime.timedelta(minutes=1),
    )

    async with session_factory() as db:
        identity_query = IdentityQueryService(SqlAlchemyUserRepository(db), SqlAlchemyRoleRepository(db))
        service = AssignmentService(
            SqlAlchemyAssignmentRepository(db),
            SqlAlchemyStatusHistoryRepository(db),
            SqlAlchemyOutboxRepository(db),
            DefinitionAdapter(),
            PatientsAdapter(identity_query),
            ProvidersAdapter(db),
        )
        expired_count = await service.expire_due_assignments(now=datetime.datetime.now(datetime.UTC))
        await db.commit()
        assert expired_count == 1

    async with session_factory() as db:
        from app.modules.screening_runtime.domain.models import ScreeningAssignment

        row = await db.get(ScreeningAssignment, assignment_id)
        assert row.status == "EXPIRED"


async def test_submitted_session_does_not_expire(client, session_factory):
    from app.core.config import get_settings
    from app.modules.identity.application.identity_ports import IdentityQueryService
    from app.modules.identity.infrastructure.repositories import (
        SqlAlchemyRoleRepository,
        SqlAlchemyUserRepository,
    )
    from app.modules.screening_runtime.application.session_service import SessionService
    from app.modules.screening_runtime.infrastructure.definition_adapter import DefinitionAdapter
    from app.modules.screening_runtime.infrastructure.patients_adapter import PatientsAdapter
    from app.modules.screening_runtime.infrastructure.repositories import (
        SqlAlchemyAnswerRepository,
        SqlAlchemyAssignmentRepository,
        SqlAlchemyOutboxRepository,
        SqlAlchemySessionRepository,
        SqlAlchemySessionSectionRepository,
        SqlAlchemyStatusHistoryRepository,
    )

    patient_id, headers = await _patient(session_factory)
    definition = register_test_screening_definition()
    assignment_id = await make_screening_assignment(
        session_factory, patient_id=patient_id, template_version_id=definition.version_id
    )
    session_id, version = await start_test_screening_session(client, headers, assignment_id)

    r1 = await client.put(
        f"/api/v1/screenings/sessions/{session_id}/answers/HAS_SYMPTOM",
        json={"answer": False, "sessionVersion": version},
        headers=headers,
    )
    version = r1.json()["data"]["sessionVersion"]
    r2 = await client.put(
        f"/api/v1/screenings/sessions/{session_id}/answers/SEVERITY",
        json={"answer": "MILD", "sessionVersion": version},
        headers=headers,
    )
    version = r2.json()["data"]["sessionVersion"]
    await client.post(
        f"/api/v1/screenings/sessions/{session_id}/submit",
        json={"confirmAccuracy": True, "confirmNoEmergencyReliance": True, "sessionVersion": version},
        headers=headers,
    )

    # Force expires_at into the past to prove the scheduled sweep still
    # leaves a SUBMITTED session alone.
    async with session_factory() as db:
        from app.modules.screening_runtime.domain.models import ScreeningSession

        row = await db.get(ScreeningSession, uuid.UUID(session_id))
        row.expires_at = datetime.datetime.now(datetime.UTC) - datetime.timedelta(hours=1)
        await db.commit()

    async with session_factory() as db:
        identity_query = IdentityQueryService(SqlAlchemyUserRepository(db), SqlAlchemyRoleRepository(db))
        service = SessionService(
            SqlAlchemySessionRepository(db),
            SqlAlchemyAssignmentRepository(db),
            SqlAlchemySessionSectionRepository(db),
            SqlAlchemyAnswerRepository(db),
            SqlAlchemyStatusHistoryRepository(db),
            SqlAlchemyOutboxRepository(db),
            DefinitionAdapter(),
            PatientsAdapter(identity_query),
            get_settings(),
        )
        expired_count = await service.expire_sessions(now=datetime.datetime.now(datetime.UTC))
        await db.commit()
        assert expired_count == 0

    session_get = await client.get(f"/api/v1/screenings/sessions/{session_id}", headers=headers)
    assert session_get.json()["data"]["status"] == "SUBMITTED"


async def test_response_submitted_event_excludes_answer_values(client, session_factory):
    from sqlalchemy import select

    from app.modules.screening_runtime.domain.models import EventOutbox

    patient_id, headers = await _patient(session_factory)
    definition = register_test_screening_definition()
    assignment_id = await make_screening_assignment(
        session_factory, patient_id=patient_id, template_version_id=definition.version_id
    )
    session_id, version = await start_test_screening_session(client, headers, assignment_id)

    r1 = await client.put(
        f"/api/v1/screenings/sessions/{session_id}/answers/HAS_SYMPTOM",
        json={"answer": False, "sessionVersion": version},
        headers=headers,
    )
    version = r1.json()["data"]["sessionVersion"]
    r2 = await client.put(
        f"/api/v1/screenings/sessions/{session_id}/answers/SEVERITY",
        json={"answer": "MILD", "sessionVersion": version},
        headers=headers,
    )
    version = r2.json()["data"]["sessionVersion"]
    await client.post(
        f"/api/v1/screenings/sessions/{session_id}/submit",
        json={"confirmAccuracy": True, "confirmNoEmergencyReliance": True, "sessionVersion": version},
        headers=headers,
    )

    async with session_factory() as db:
        rows = (
            (await db.execute(select(EventOutbox).where(EventOutbox.event_type == "ScreeningResponseSubmitted")))
            .scalars()
            .all()
        )
        assert len(rows) == 1
        payload = rows[0].payload
        assert "answers" not in payload
        assert "MILD" not in str(payload)
