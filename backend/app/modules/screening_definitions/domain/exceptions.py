"""Screening Definitions module error codes (spec section 19) mapped to
HTTP status codes, following the exact same pattern as
`app.modules.appointments.domain.exceptions.AppointmentError`.
"""

from __future__ import annotations

from app.core.exceptions import AppError, ErrorField

_REGISTRY: dict[str, tuple[int, str]] = {
    "SCREENING_TEMPLATE_NOT_FOUND": (404, "The screening template was not found."),
    "SCREENING_TEMPLATE_CODE_ALREADY_EXISTS": (409, "A screening template with this code already exists."),
    "SCREENING_TEMPLATE_OWNER_INVALID": (422, "The template owner reference is invalid."),
    "SCREENING_TEMPLATE_NOT_EDITABLE": (409, "This screening template can no longer be edited."),
    "SCREENING_VERSION_NOT_FOUND": (404, "The screening template version was not found."),
    "SCREENING_VERSION_NOT_EDITABLE": (409, "This screening template version can no longer be edited."),
    "SCREENING_VERSION_ALREADY_PUBLISHED": (409, "This screening template version is already published."),
    "SCREENING_TEMPLATE_INVALID": (422, "The screening template contains validation errors."),
    "SCREENING_SECTION_NOT_FOUND": (404, "The screening section was not found."),
    "SCREENING_SECTION_ORDER_CONFLICT": (409, "Another section already uses this display order."),
    # Not in spec section 19's literal list, but the DDL's own
    # `ux_screening_section_code` unique constraint and spec 21.2's
    # "Duplicate section code" test both require a distinct code from
    # SCREENING_SECTION_ORDER_CONFLICT — added for symmetry with
    # SCREENING_QUESTION_CODE_ALREADY_EXISTS, which the spec does give.
    "SCREENING_SECTION_CODE_ALREADY_EXISTS": (409, "A section with this code already exists in this version."),
    "SCREENING_QUESTION_NOT_FOUND": (404, "The screening question was not found."),
    "SCREENING_QUESTION_CODE_ALREADY_EXISTS": (409, "A question with this code already exists in this version."),
    "SCREENING_QUESTION_TYPE_INVALID": (422, "This question type is not recognised."),
    "SCREENING_QUESTION_CONFIGURATION_INVALID": (422, "The question configuration is invalid."),
    # Gap-fill for spec 21.3's "Delete question referenced by rule" test —
    # no dedicated code is given in section 19 for this specific
    # dependency conflict, so one is added following the same convention
    # as the other codes in this registry.
    "SCREENING_QUESTION_REFERENCED_BY_RULE": (409, "This question is referenced by a rule and cannot be deleted."),
    "SCREENING_OPTION_INVALID": (422, "The question option is invalid."),
    "SCREENING_VISIBILITY_RULE_INVALID": (422, "The visibility rule is invalid."),
    "SCREENING_VISIBILITY_RULE_CYCLE": (422, "This visibility rule would create a circular dependency."),
    "SCREENING_SCORING_RULE_INVALID": (422, "The scoring rule is invalid."),
    "SCREENING_EVALUATION_RULE_INVALID": (422, "The evaluation rule is invalid."),
    "SCREENING_EMERGENCY_RULE_REQUIRED": (422, "An emergency rule configuration is required but missing or malformed."),
    "SCREENING_APPROVAL_REQUIRED": (409, "This version must be approved before it can be published."),
    "SCREENING_MAKER_CHECKER_VIOLATION": (403, "The author of a template version may not approve it themself."),
    "SCREENING_PUBLICATION_NOT_ALLOWED": (409, "This version cannot be published in its current state."),
    "SCREENING_VERSION_CONFLICT": (409, "This record was modified elsewhere. Please refresh and try again."),
}


class ScreeningDefinitionError(AppError):
    @classmethod
    def for_code(
        cls,
        code: str,
        message: str | None = None,
        *,
        fields: list[ErrorField] | None = None,
        details: dict | None = None,
    ) -> ScreeningDefinitionError:
        status_code, default_message = _REGISTRY.get(code, (400, "The request could not be completed."))
        return cls(
            code=code, message=message or default_message, status_code=status_code, fields=fields, details=details
        )
