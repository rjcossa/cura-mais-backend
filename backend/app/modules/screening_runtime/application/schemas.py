"""Pydantic request/response DTOs for every Screening Runtime endpoint.
All subclass `CamelModel` (`app.core.schema_base`) for automatic camelCase
aliasing, same convention as every other module's `schemas.py`.

`answer`/`value` fields carrying a submitted answer stay typed `Any` —
the actual shape varies by question type (spec section 10.1's boolean /
choice / multi-choice / measurement / blood-pressure examples) and is
validated against the published question's `answer_configuration` by
`answer_validator.py`, not by a fixed Pydantic shape.
"""

from __future__ import annotations

import datetime
import uuid
from typing import Any

from pydantic import Field

from app.core.schema_base import CamelModel

# --- Assignments (spec section 8) ---------------------------------------------


class CreateAssignmentRequest(CamelModel):
    template_version_id: uuid.UUID
    patient_id: uuid.UUID
    dependant_id: uuid.UUID | None = None
    source_type: str
    source_reference_id: uuid.UUID | None = None
    provider_id: uuid.UUID | None = None
    service_id: uuid.UUID | None = None
    institution_id: uuid.UUID | None = None
    required: bool = True
    due_at: datetime.datetime | None = None
    maximum_attempts: int = Field(default=1, ge=1)
    completion_policy: str = "OPTIONAL"


class AssignmentCreatedOut(CamelModel):
    assignment_id: uuid.UUID
    status: str
    due_at: datetime.datetime | None


class AssignmentSummaryOut(CamelModel):
    id: uuid.UUID
    template_version_id: uuid.UUID
    status: str
    source_type: str
    required: bool
    due_at: datetime.datetime | None
    provider_id: uuid.UUID | None
    service_id: uuid.UUID | None
    created_at: datetime.datetime


class PagedAssignmentsOut(CamelModel):
    content: list[dict]
    page: int
    size: int
    total_elements: int
    total_pages: int


class CurrentSessionSummaryOut(CamelModel):
    session_id: uuid.UUID
    status: str
    progress_percentage: int


class AssignmentDetailOut(CamelModel):
    id: uuid.UUID
    template_version_id: uuid.UUID
    template_code: str
    name: str
    required: bool
    status: str
    due_at: datetime.datetime | None
    completion_estimate_minutes: int | None = None
    attempts_started: int
    maximum_attempts: int
    provider_id: uuid.UUID | None
    service_id: uuid.UUID | None
    appointment_id: uuid.UUID | None
    current_session: CurrentSessionSummaryOut | None
    emergency_disclaimer: str | None


# --- Sessions (spec section 9) -------------------------------------------------


class StartSessionRequest(CamelModel):
    respondent_type: str = "PATIENT"
    locale: str = "pt-MZ"
    accept_emergency_disclaimer: bool = True


class SectionRefOut(CamelModel):
    section_code: str
    title: str


class StartSessionOut(CamelModel):
    session_id: uuid.UUID
    status: str
    current_section: SectionRefOut | None
    progress_percentage: int
    expires_at: datetime.datetime | None
    version: int


class NextQuestionOut(CamelModel):
    question_code: str
    section_code: str


class SessionOut(CamelModel):
    session_id: uuid.UUID
    assignment_id: uuid.UUID
    status: str
    current_section: SectionRefOut | None
    next_question: NextQuestionOut | None
    progress_percentage: int
    locale: str
    expires_at: datetime.datetime | None
    version: int


# --- Runtime form (spec section 9.3) -------------------------------------------


class RuntimeOptionOut(CamelModel):
    value_code: str
    label: str
    display_order: int


class RuntimeQuestionOut(CamelModel):
    code: str
    question_type: str
    prompt: str
    help_text: str | None
    required: bool
    display_order: int
    options: list[RuntimeOptionOut]
    answer_configuration: dict
    current_answer: Any | None = None


class RuntimeSectionOut(CamelModel):
    code: str
    title: str
    display_order: int
    optional: bool
    questions: list[RuntimeQuestionOut]


class RuntimeFormOut(CamelModel):
    session_id: uuid.UUID
    locale: str
    sections: list[RuntimeSectionOut]
    progress_percentage: int


# --- Answers (spec section 10) -------------------------------------------------


class SaveAnswerRequest(CamelModel):
    answer: Any
    session_version: int


class BatchAnswerItem(CamelModel):
    question_code: str
    answer: Any


class SaveAnswerBatchRequest(CamelModel):
    answers: list[BatchAnswerItem] = Field(min_length=1)
    session_version: int


class AnswerWarningOut(CamelModel):
    code: str
    message: str


class SaveAnswerOut(CamelModel):
    saved: bool
    warnings: list[AnswerWarningOut]
    progress_percentage: int
    next_question: NextQuestionOut | None = None
    session_version: int


# --- Files (spec section 11) ---------------------------------------------------


class CreateUploadRequestRequest(CamelModel):
    file_name: str
    mime_type: str
    file_size: int = Field(gt=0)


class CreateUploadRequestOut(CamelModel):
    answer_file_id: uuid.UUID
    document_id: uuid.UUID
    upload_url: str
    expires_at: datetime.datetime


class ConfirmUploadRequest(CamelModel):
    checksum: str


class ConfirmUploadOut(CamelModel):
    answer_file_id: uuid.UUID
    processing_status: str
    progress_percentage: int


# --- Progress (spec section 12) ------------------------------------------------


class ProgressOut(CamelModel):
    status: str
    progress_percentage: int
    visible_question_count: int
    answered_visible_question_count: int
    required_visible_question_count: int
    answered_required_question_count: int
    missing_required_question_codes: list[str]
    ready_to_submit: bool


class ValidationIssueOut(CamelModel):
    code: str
    message: str
    question_code: str | None = None


class ValidateCompletionOut(CamelModel):
    errors: list[ValidationIssueOut]
    warnings: list[ValidationIssueOut]
    ready_to_submit: bool


# --- Submission (spec section 13) ----------------------------------------------


class SubmitSessionRequest(CamelModel):
    confirm_accuracy: bool
    confirm_no_emergency_reliance: bool
    session_version: int


class SubmitSessionOut(CamelModel):
    session_id: uuid.UUID
    response_snapshot_id: uuid.UUID
    status: str
    evaluation_status: str = "PENDING"


# --- Internal assignment lifecycle (spec section 8.4, 8.5) ---------------------


class ReplaceAssignmentRequest(CamelModel):
    new_template_version_id: uuid.UUID


class CancelAssignmentRequest(CamelModel):
    reason_code: str | None = None
    comments: str | None = None
