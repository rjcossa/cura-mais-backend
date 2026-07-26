"""Domain events published by the Screening evaluation module (spec
section 19).

Same transactional-outbox pattern as every other module: written to this
module's own `screening_event_outbox` table in the same transaction as
the business change, delivered by `app.core.outbox.OutboxDispatcher`
outside any request transaction. See `application/outbox_dispatcher.py`.

Per spec section 19: "Event payloads should not include full answer
sets" — every `enqueue(...)` call site in `application/*_service.py`
carries only IDs, codes, and priority/eligibility values, never raw
`answers` from a response snapshot.
"""

from __future__ import annotations


class ScreeningEvent:
    EVALUATION_STARTED = "ScreeningEvaluationStarted"
    EVALUATION_COMPLETED = "ScreeningEvaluationCompleted"
    EVALUATION_FAILED = "ScreeningEvaluationFailed"

    EMERGENCY_DETECTED = "ScreeningEmergencyDetected"
    URGENT_OUTCOME_DETECTED = "ScreeningUrgentOutcomeDetected"

    PROVIDER_REVIEW_REQUIRED = "ScreeningProviderReviewRequired"
    PROVIDER_REVIEW_STARTED = "ScreeningProviderReviewStarted"
    PROVIDER_REVIEW_COMPLETED = "ScreeningProviderReviewCompleted"

    BOOKING_ALLOWED = "ScreeningBookingAllowed"
    BOOKING_BLOCKED = "ScreeningBookingBlocked"

    EMERGENCY_ACKNOWLEDGED = "ScreeningEmergencyAcknowledged"
    PRIORITY_OVERRIDDEN = "ScreeningPriorityOverridden"
    FOLLOW_UP_REQUESTED = "ScreeningFollowUpRequested"


class ScreeningNotification:
    """Template codes requested from the (future) Notification module
    (spec section 15) — dispatched to the mocked adapters in
    `app/core/notifications.py`, same as every other module does today.
    Per spec section 15: "No SMS or email should include detailed
    symptom answers" — every `parameters` dict handed to these templates
    (see `application/outbox_dispatcher.py`) is limited to IDs, codes and
    priority labels.
    """

    EMERGENCY_RESULT_AVAILABLE = "SCREENING_EMERGENCY_RESULT_AVAILABLE"
    URGENT_PROVIDER_REVIEW = "SCREENING_URGENT_PROVIDER_REVIEW"
    PROVIDER_REVIEW_OVERDUE = "SCREENING_PROVIDER_REVIEW_OVERDUE"
    EVALUATION_FAILURE_OPS_ALERT = "SCREENING_EVALUATION_FAILURE_OPS_ALERT"
    FOLLOW_UP_REQUIRED = "SCREENING_FOLLOW_UP_REQUIRED"
    PROVIDER_REVIEW_COMPLETED = "SCREENING_PROVIDER_REVIEW_COMPLETED"
