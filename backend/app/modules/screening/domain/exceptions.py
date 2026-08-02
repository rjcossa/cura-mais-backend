"""Screening evaluation module error codes (spec section 21) mapped to
HTTP status codes, following the exact same pattern as
`app.modules.appointments.domain.exceptions.AppointmentError`.
"""

from __future__ import annotations

from app.core.exceptions import AppError, ErrorField

_REGISTRY: dict[str, tuple[int, str]] = {
    "SCREENING_EVALUATION_NOT_FOUND": (404, "The screening evaluation was not found."),
    "SCREENING_EVALUATION_ALREADY_EXISTS": (409, "An evaluation already exists for this response."),
    "SCREENING_EVALUATION_IN_PROGRESS": (409, "This evaluation is still in progress."),
    "SCREENING_EVALUATION_FAILED": (500, "The screening evaluation failed to complete."),
    "SCREENING_EVALUATION_DEFINITION_MISMATCH": (
        409,
        "The evaluation definition has changed since this response was submitted.",
    ),
    "SCREENING_EVALUATION_RULE_INVALID": (422, "One or more evaluation rules are invalid."),
    "SCREENING_EVALUATION_UNSUPPORTED_ACTION": (422, "This evaluation definition uses an unsupported rule action."),
    "SCREENING_EVALUATION_RESULT_UNDETERMINED": (409, "The screening result could not be determined."),
    "SCREENING_RESULT_NOT_AVAILABLE": (404, "The screening result is not available yet."),
    "SCREENING_EMERGENCY_ACKNOWLEDGEMENT_NOT_REQUIRED": (
        409,
        "No emergency acknowledgement is required for this result.",
    ),
    "SCREENING_EMERGENCY_ACKNOWLEDGEMENT_ALREADY_RECORDED": (
        409,
        "This emergency guidance has already been acknowledged.",
    ),
    "SCREENING_PROVIDER_REVIEW_NOT_FOUND": (404, "The provider review was not found."),
    "SCREENING_PROVIDER_REVIEW_NOT_AUTHORISED": (403, "You are not authorised to act on this review."),
    "SCREENING_PROVIDER_REVIEW_ALREADY_COMPLETED": (409, "This review has already been completed."),
    "SCREENING_PROVIDER_REVIEW_DECISION_INVALID": (422, "This review decision is invalid."),
    "SCREENING_PRIORITY_DOWNGRADE_NOT_AUTHORISED": (
        403,
        "Downgrading an emergency result requires elevated clinical permission.",
    ),
    "SCREENING_BOOKING_BLOCKED": (409, "Booking is blocked by the screening outcome."),
    "SCREENING_REEVALUATION_NOT_ALLOWED": (409, "This evaluation cannot be re-evaluated."),
    "SCREENING_VERSION_CONFLICT": (409, "This record was modified elsewhere. Please refresh and try again."),
    # Not given dedicated codes in spec section 21 — named to match its
    # convention (same discretion Appointments' own exceptions.py already
    # exercises for its own out-of-spec codes).
    "SCREENING_SNAPSHOT_NOT_FOUND": (404, "The response snapshot could not be loaded."),
    "SCREENING_DEFINITION_NOT_FOUND": (404, "No published evaluation definition was found for this template version."),
    "SCREENING_ACKNOWLEDGEMENT_NOT_PERMITTED": (403, "You are not authorised to acknowledge this result."),
    "SCREENING_ESCALATION_NOT_CLINICAL": (403, "This administrative escalation cannot change a clinical outcome."),
}


class ScreeningError(AppError):
    @classmethod
    def for_code(
        cls,
        code: str,
        message: str | None = None,
        *,
        fields: list[ErrorField] | None = None,
        details: dict | None = None,
    ) -> ScreeningError:
        status_code, default_message = _REGISTRY.get(code, (400, "The request could not be completed."))
        return cls(
            code=code, message=message or default_message, status_code=status_code, fields=fields, details=details
        )
