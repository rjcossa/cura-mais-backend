"""Integration tests for Screening Evaluation's real adapter into
Screening Runtime (`app.modules.screening.infrastructure.
screening_runtime_adapter.ScreeningRuntimeAdapter`) — proving it
correctly reshapes a real `screening_response_snapshots` row into the
flat `{questionCode: value}` `ResponseSnapshot.answers` mapping Evaluation's
scoring/rule engine indexes directly.
"""

from __future__ import annotations

import datetime
import uuid


async def _insert_snapshot(session_factory, **overrides) -> uuid.UUID:
    from app.modules.screening_runtime.domain.models import (
        ScreeningAssignment,
        ScreeningResponseSnapshot,
        ScreeningSession,
    )

    async with session_factory() as session:
        assignment = ScreeningAssignment(
            template_version_id=uuid.uuid4(),
            patient_id=overrides.get("patient_id", uuid.uuid4()),
            source_type="PATIENT_SELF_SERVICE",
            required=True,
            completion_policy="OPTIONAL",
            created_by=uuid.uuid4(),
        )
        session.add(assignment)
        await session.flush()
        runtime_session = ScreeningSession(
            assignment_id=assignment.id,
            attempt_number=1,
            respondent_user_id=assignment.patient_id,
            respondent_type="PATIENT",
            locale="en",
            status="SUBMITTED",
            definition_checksum="checksum-abc",
        )
        session.add(runtime_session)
        await session.flush()

        payload = {
            "answers": [
                {
                    "questionCode": "HAS_SYMPTOM",
                    "questionType": "YES_NO",
                    "answer": True,
                    "visible": True,
                    "answeredAt": "2026-01-01T00:00:00Z",
                },
                {
                    "questionCode": "SEVERITY",
                    "questionType": "SINGLE_CHOICE",
                    "answer": "SEVERE",
                    "visible": True,
                    "answeredAt": "2026-01-01T00:00:00Z",
                },
            ]
        }
        snapshot = ScreeningResponseSnapshot(
            session_id=runtime_session.id,
            assignment_id=assignment.id,
            template_version_id=overrides.get("template_version_id", assignment.template_version_id),
            patient_id=assignment.patient_id,
            dependant_id=overrides.get("dependant_id"),
            respondent_user_id=assignment.patient_id,
            respondent_type="PATIENT",
            locale="en",
            definition_checksum=overrides.get("definition_checksum", "checksum-abc"),
            snapshot_payload=overrides.get("snapshot_payload", payload),
            submitted_at=datetime.datetime.now(datetime.UTC),
        )
        session.add(snapshot)
        await session.commit()
        return snapshot.id, snapshot.template_version_id, snapshot.patient_id


async def test_translates_real_response_snapshot(session_factory):
    from app.modules.screening.infrastructure.screening_runtime_adapter import ScreeningRuntimeAdapter

    dependant_id = uuid.uuid4()
    snapshot_id, template_version_id, patient_id = await _insert_snapshot(session_factory, dependant_id=dependant_id)

    async with session_factory() as session:
        result = await ScreeningRuntimeAdapter(session).get_response_snapshot(snapshot_id)

    assert result is not None
    assert result.snapshot_id == snapshot_id
    assert result.template_version_id == template_version_id
    assert result.patient_id == patient_id
    assert result.dependant_id == dependant_id
    assert result.expected_definition_checksum == "checksum-abc"
    assert result.answers == {"HAS_SYMPTOM": True, "SEVERITY": "SEVERE"}


async def test_missing_snapshot_returns_none(session_factory):
    from app.modules.screening.infrastructure.screening_runtime_adapter import ScreeningRuntimeAdapter

    async with session_factory() as session:
        result = await ScreeningRuntimeAdapter(session).get_response_snapshot(uuid.uuid4())

    assert result is None


async def test_create_follow_up_assignment_is_not_yet_wired_for_real(session_factory):
    from app.modules.screening.infrastructure.screening_runtime_adapter import ScreeningRuntimeAdapter

    async with session_factory() as session:
        adapter = ScreeningRuntimeAdapter(session)
        try:
            await adapter.create_follow_up_assignment(patient_id=uuid.uuid4(), template_code="FOLLOW_UP", reason="test")
            raised = False
        except NotImplementedError:
            raised = True
    assert raised is True


# --- CompositeResponseSnapshotAdapter (what api/deps.py wires) ----------------
#
# Until 2026-08-01 every HTTP route read snapshots from the in-memory
# simulation registry alone, so the evaluation engine could score answers no
# patient ever submitted. The composite makes real Screening Runtime data
# authoritative and keeps the registry only as a fallback for the back-office
# `simulate-response-submitted` stand-in.


async def test_composite_prefers_a_real_snapshot_over_a_simulated_one(session_factory):
    """The precedence guarantee: a simulated snapshot registered under an id
    that Screening Runtime also knows must never shadow the real one.
    """
    from app.modules.screening.domain.definitions import ResponseSnapshot
    from app.modules.screening.infrastructure.screening_runtime_adapter import CompositeResponseSnapshotAdapter

    snapshot_id, _template_version_id, patient_id = await _insert_snapshot(session_factory)

    async with session_factory() as session:
        adapter = CompositeResponseSnapshotAdapter(session)
        adapter.register_snapshot(
            ResponseSnapshot(
                snapshot_id=snapshot_id,
                template_version_id=uuid.uuid4(),
                patient_id=uuid.uuid4(),
                answers={"HAS_SYMPTOM": False, "SEVERITY": "NONE"},
                expected_definition_checksum="simulated-checksum",
                dependant_id=None,
            )
        )
        result = await adapter.get_response_snapshot(snapshot_id)

    assert result.patient_id == patient_id
    assert result.answers == {"HAS_SYMPTOM": True, "SEVERITY": "SEVERE"}
    assert result.expected_definition_checksum == "checksum-abc"


async def test_composite_falls_back_to_a_simulated_snapshot(session_factory):
    """The back-office stand-in still works for ids Screening Runtime has
    never seen.
    """
    from app.modules.screening.domain.definitions import ResponseSnapshot
    from app.modules.screening.infrastructure.screening_runtime_adapter import CompositeResponseSnapshotAdapter

    snapshot_id = uuid.uuid4()
    patient_id = uuid.uuid4()

    async with session_factory() as session:
        adapter = CompositeResponseSnapshotAdapter(session)
        adapter.register_snapshot(
            ResponseSnapshot(
                snapshot_id=snapshot_id,
                template_version_id=uuid.uuid4(),
                patient_id=patient_id,
                answers={"HAS_SYMPTOM": True},
                expected_definition_checksum=None,
                dependant_id=None,
            )
        )
        result = await adapter.get_response_snapshot(snapshot_id)

    assert result is not None
    assert result.patient_id == patient_id


async def test_composite_returns_none_for_a_wholly_unknown_snapshot(session_factory):
    from app.modules.screening.infrastructure.screening_runtime_adapter import CompositeResponseSnapshotAdapter

    async with session_factory() as session:
        result = await CompositeResponseSnapshotAdapter(session).get_response_snapshot(uuid.uuid4())

    assert result is None
