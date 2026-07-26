"""Domain event type constants published to this module's own outbox
(spec section 21). Plain string constants, same convention as
`app.modules.appointments.domain.events.AppointmentEvent`.
"""

from __future__ import annotations


class ScreeningRuntimeEvent:
    ASSIGNMENT_CREATED = "ScreeningAssignmentCreated"
    ASSIGNMENT_STARTED = "ScreeningAssignmentStarted"
    ASSIGNMENT_COMPLETED = "ScreeningAssignmentCompleted"
    ASSIGNMENT_EXPIRED = "ScreeningAssignmentExpired"
    ASSIGNMENT_CANCELLED = "ScreeningAssignmentCancelled"
    ASSIGNMENT_REPLACED = "ScreeningAssignmentReplaced"
    SESSION_STARTED = "ScreeningSessionStarted"
    ANSWER_SAVED = "ScreeningAnswerSaved"
    PROGRESS_CHANGED = "ScreeningProgressChanged"
    RESPONSE_SUBMITTED = "ScreeningResponseSubmitted"
    SESSION_ABANDONED = "ScreeningSessionAbandoned"
    FILE_UPLOADED = "ScreeningFileUploaded"
    FILE_REJECTED = "ScreeningFileRejected"
