"""Screening Runtime module error codes (spec section 23) mapped to HTTP
status codes, following the exact same pattern as
`app.modules.appointments.domain.exceptions.AppointmentError`.
"""

from __future__ import annotations

from app.core.exceptions import AppError, ErrorField

_REGISTRY: dict[str, tuple[int, str]] = {
    "SCREENING_ASSIGNMENT_NOT_FOUND": (404, "The screening assignment was not found."),
    "SCREENING_ASSIGNMENT_ALREADY_EXISTS": (409, "An equivalent screening assignment already exists."),
    "SCREENING_ASSIGNMENT_NOT_ACTIVE": (409, "This screening assignment is no longer active."),
    "SCREENING_ASSIGNMENT_EXPIRED": (409, "This screening assignment has expired."),
    "SCREENING_ASSIGNMENT_ATTEMPT_LIMIT_REACHED": (409, "The maximum number of attempts has been reached."),
    "SCREENING_ASSIGNMENT_VERSION_NOT_PUBLISHED": (422, "The requested screening version is not published."),
    "SCREENING_RESPONDENT_NOT_AUTHORISED": (403, "You are not authorised to respond on behalf of this patient."),
    "SCREENING_SESSION_NOT_FOUND": (404, "The screening session was not found."),
    "SCREENING_SESSION_NOT_EDITABLE": (409, "This screening session can no longer be edited."),
    "SCREENING_SESSION_ALREADY_SUBMITTED": (409, "This screening session has already been submitted."),
    "SCREENING_SESSION_VERSION_CONFLICT": (409, "The session was modified elsewhere. Please refresh and try again."),
    "SCREENING_QUESTION_NOT_VISIBLE": (409, "This question is not currently visible."),
    "SCREENING_QUESTION_NOT_FOUND": (404, "The question was not found in this screening version."),
    "SCREENING_ANSWER_INVALID": (422, "The submitted answer is invalid."),
    "SCREENING_REQUIRED_ANSWER_MISSING": (422, "One or more required questions are unanswered."),
    "SCREENING_FILE_NOT_AVAILABLE": (409, "The referenced file is not yet available."),
    "SCREENING_FILE_REJECTED": (422, "The uploaded file was rejected."),
    "SCREENING_DEFINITION_CHECKSUM_MISMATCH": (409, "The screening definition has changed since this session started."),
    "SCREENING_SUBMISSION_NOT_READY": (409, "This session is not ready to submit."),
    "SCREENING_CONFIRMATION_REQUIRED": (422, "Required confirmations were not accepted."),
    "SCREENING_DUPLICATE_SOURCE_ASSIGNMENT": (409, "An assignment already exists for this source reference."),
}


class ScreeningRuntimeError(AppError):
    @classmethod
    def for_code(
        cls,
        code: str,
        message: str | None = None,
        *,
        fields: list[ErrorField] | None = None,
        details: dict | None = None,
    ) -> ScreeningRuntimeError:
        status_code, default_message = _REGISTRY.get(code, (400, "The request could not be completed."))
        return cls(
            code=code, message=message or default_message, status_code=status_code, fields=fields, details=details
        )
