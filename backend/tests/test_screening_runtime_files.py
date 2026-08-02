"""File answer tests (agent-2 spec sections 11, 25.5)."""

from __future__ import annotations

import uuid

from tests.conftest import (
    SCREENING_RUNTIME_PATIENT_PERMISSIONS,
    auth_header,
    make_screening_assignment,
    make_user_with_role,
    register_test_screening_definition,
    start_test_screening_session,
    token_for,
)


async def _patient(session_factory):
    user_id = await make_user_with_role(session_factory, "PATIENT")
    token = await token_for(user_id, roles=["PATIENT"], permissions=SCREENING_RUNTIME_PATIENT_PERMISSIONS)
    return user_id, auth_header(token)


def _file_definition(*, required: bool = True):
    from app.shared.screening_definitions.port import PublishedQuestion

    return register_test_screening_definition(
        questions=[
            PublishedQuestion(
                id=uuid.uuid4(),
                code="RASH_PHOTO",
                question_type="IMAGE_UPLOAD",
                section_code="MAIN",
                prompt={"en": "Photo of the rash"},
                required=required,
                display_order=1,
                answer_configuration={"allowedMimeTypes": ["image/jpeg", "image/png"], "maxFileSizeBytes": 5_000_000},
            ),
        ],
        visibility_rules=[],
    )


async def _start(client, session_factory, headers, patient_id, definition):
    assignment_id = await make_screening_assignment(
        session_factory, patient_id=patient_id, template_version_id=definition.version_id
    )
    return await start_test_screening_session(client, headers, assignment_id)


async def test_valid_upload_request_calls_documents_module(client, session_factory):
    patient_id, headers = await _patient(session_factory)
    definition = _file_definition()
    session_id, _version = await _start(client, session_factory, headers, patient_id, definition)

    r = await client.post(
        f"/api/v1/screenings/sessions/{session_id}/questions/RASH_PHOTO/files/upload-request",
        json={"fileName": "rash.jpg", "mimeType": "image/jpeg", "fileSize": 12345},
        headers=headers,
    )
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    assert data["uploadUrl"]
    assert data["documentId"]


async def test_disallowed_mime_rejected(client, session_factory):
    patient_id, headers = await _patient(session_factory)
    definition = _file_definition()
    session_id, _version = await _start(client, session_factory, headers, patient_id, definition)

    r = await client.post(
        f"/api/v1/screenings/sessions/{session_id}/questions/RASH_PHOTO/files/upload-request",
        json={"fileName": "rash.gif", "mimeType": "image/gif", "fileSize": 12345},
        headers=headers,
    )
    assert r.status_code == 422, r.text
    assert r.json()["error"]["code"] == "SCREENING_ANSWER_INVALID"


async def test_required_file_still_processing_blocks_submission(client, session_factory):
    patient_id, headers = await _patient(session_factory)
    definition = _file_definition(required=True)
    session_id, _version = await _start(client, session_factory, headers, patient_id, definition)

    upload = await client.post(
        f"/api/v1/screenings/sessions/{session_id}/questions/RASH_PHOTO/files/upload-request",
        json={"fileName": "rash.jpg", "mimeType": "image/jpeg", "fileSize": 12345},
        headers=headers,
    )
    assert upload.status_code == 200, upload.text

    progress = await client.get(f"/api/v1/screenings/sessions/{session_id}/progress", headers=headers)
    assert progress.json()["data"]["readyToSubmit"] is False

    validation = await client.post(f"/api/v1/screenings/sessions/{session_id}/validate", headers=headers)
    codes = {e["code"] for e in validation.json()["data"]["errors"]}
    assert "SCREENING_FILE_NOT_AVAILABLE" in codes


async def test_confirmed_file_completes_the_answer(client, session_factory):
    patient_id, headers = await _patient(session_factory)
    definition = _file_definition(required=True)
    session_id, _version = await _start(client, session_factory, headers, patient_id, definition)

    upload = await client.post(
        f"/api/v1/screenings/sessions/{session_id}/questions/RASH_PHOTO/files/upload-request",
        json={"fileName": "rash.jpg", "mimeType": "image/jpeg", "fileSize": 12345},
        headers=headers,
    )
    answer_file_id = upload.json()["data"]["answerFileId"]

    confirm = await client.post(
        f"/api/v1/screenings/sessions/{session_id}/files/{answer_file_id}/confirm",
        json={"checksum": "abc123"},
        headers=headers,
    )
    assert confirm.status_code == 200, confirm.text
    assert confirm.json()["data"]["processingStatus"] == "AVAILABLE"

    progress = await client.get(f"/api/v1/screenings/sessions/{session_id}/progress", headers=headers)
    assert progress.json()["data"]["readyToSubmit"] is True
