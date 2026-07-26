"""Enum value sets for the Screening Runtime module (Agent 2 spec sections
5, 18). Plain `str, Enum` classes, same convention as every other module's
`domain/enums.py`.
"""

from __future__ import annotations

from enum import Enum


class AssignmentSource(str, Enum):
    """Spec 4.1."""

    APPOINTMENT = "APPOINTMENT"
    PROVIDER = "PROVIDER"
    PATIENT_SELF_SERVICE = "PATIENT_SELF_SERVICE"
    HEALTH_CAMPAIGN = "HEALTH_CAMPAIGN"
    FOLLOW_UP = "FOLLOW_UP"
    BACK_OFFICE = "BACK_OFFICE"
    SYSTEM = "SYSTEM"


class CompletionPolicy(str, Enum):
    """Spec 8.1 request example / 18.1 `completion_policy` check."""

    BEFORE_BOOKING = "BEFORE_BOOKING"
    BEFORE_CONFIRMATION = "BEFORE_CONFIRMATION"
    BEFORE_APPOINTMENT = "BEFORE_APPOINTMENT"
    BEFORE_CONSULTATION = "BEFORE_CONSULTATION"
    OPTIONAL = "OPTIONAL"


class AssignmentStatus(str, Enum):
    """Spec 5.1."""

    PENDING = "PENDING"
    IN_PROGRESS = "IN_PROGRESS"
    COMPLETED = "COMPLETED"
    EXPIRED = "EXPIRED"
    CANCELLED = "CANCELLED"
    REPLACED = "REPLACED"


ASSIGNMENT_TERMINAL_STATUSES: frozenset[str] = frozenset(
    {
        AssignmentStatus.COMPLETED.value,
        AssignmentStatus.EXPIRED.value,
        AssignmentStatus.CANCELLED.value,
        AssignmentStatus.REPLACED.value,
    }
)


class SessionStatus(str, Enum):
    """Spec 5.2."""

    CREATED = "CREATED"
    IN_PROGRESS = "IN_PROGRESS"
    READY_TO_SUBMIT = "READY_TO_SUBMIT"
    SUBMITTED = "SUBMITTED"
    ABANDONED = "ABANDONED"
    EXPIRED = "EXPIRED"
    CANCELLED = "CANCELLED"


SESSION_EDITABLE_STATUSES: frozenset[str] = frozenset(
    {SessionStatus.CREATED.value, SessionStatus.IN_PROGRESS.value, SessionStatus.READY_TO_SUBMIT.value}
)

SESSION_TERMINAL_STATUSES: frozenset[str] = frozenset(
    {
        SessionStatus.SUBMITTED.value,
        SessionStatus.ABANDONED.value,
        SessionStatus.EXPIRED.value,
        SessionStatus.CANCELLED.value,
    }
)


class RespondentType(str, Enum):
    """Spec 4.5."""

    PATIENT = "PATIENT"
    GUARDIAN = "GUARDIAN"
    AUTHORISED_CAREGIVER = "AUTHORISED_CAREGIVER"
    PROVIDER_ASSISTED = "PROVIDER_ASSISTED"
    BACK_OFFICE_ASSISTED = "BACK_OFFICE_ASSISTED"


class FileProcessingStatus(str, Enum):
    """Spec 5.3."""

    PENDING_UPLOAD = "PENDING_UPLOAD"
    UPLOADED = "UPLOADED"
    PROCESSING = "PROCESSING"
    AVAILABLE = "AVAILABLE"
    REJECTED = "REJECTED"
    DELETED = "DELETED"


# Question types whose "answered" state is tracked through
# `screening_answer_files` (at least one AVAILABLE file) rather than a
# freestanding scalar/JSON value — see `answer_service.py`'s module
# docstring for how the two tables stay in sync.
FILE_QUESTION_TYPES: frozenset[str] = frozenset({"FILE_UPLOAD", "IMAGE_UPLOAD"})

QUESTION_TYPES: frozenset[str] = frozenset(
    {
        "SINGLE_CHOICE",
        "MULTIPLE_CHOICE",
        "YES_NO",
        "SHORT_TEXT",
        "LONG_TEXT",
        "INTEGER",
        "DECIMAL",
        "DATE",
        "TIME",
        "DATETIME",
        "SCALE",
        "HEIGHT",
        "WEIGHT",
        "TEMPERATURE",
        "BLOOD_PRESSURE",
        "HEART_RATE",
        "OXYGEN_SATURATION",
        "FILE_UPLOAD",
        "IMAGE_UPLOAD",
        "MEDICATION_LIST",
        "CONDITION_LIST",
        "ALLERGY_LIST",
    }
)

VISIBILITY_COMPARISONS: frozenset[str] = frozenset(
    {
        "EQUALS",
        "NOT_EQUALS",
        "IN",
        "NOT_IN",
        "GREATER_THAN",
        "GREATER_THAN_OR_EQUAL",
        "LESS_THAN",
        "LESS_THAN_OR_EQUAL",
        "CONTAINS",
        "IS_EMPTY",
        "IS_NOT_EMPTY",
        "BETWEEN",
    }
)
