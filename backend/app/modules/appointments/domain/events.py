"""Domain events published by the Appointments module (spec section 30).

Same transactional-outbox pattern as every other module: written to this
module's own `appointments_event_outbox` table in the same transaction as
the business change, delivered by `app.core.outbox.OutboxDispatcher`
outside any request transaction. See `application/outbox_dispatcher.py`.
"""

from __future__ import annotations


class AppointmentEvent:
    RULE_CREATED = "ProviderAvailabilityRuleCreated"
    RULE_UPDATED = "ProviderAvailabilityRuleUpdated"
    RULE_DEACTIVATED = "ProviderAvailabilityRuleDeactivated"
    EXCEPTION_CREATED = "ProviderAvailabilityExceptionCreated"
    AVAILABILITY_CHANGED = "ProviderAvailabilityChanged"

    SLOTS_GENERATED = "AppointmentSlotsGenerated"

    SLOT_HELD = "AppointmentSlotHeld"
    SLOT_HOLD_EXPIRED = "AppointmentSlotHoldExpired"

    BOOKING_CREATED = "AppointmentBookingCreated"
    PAYMENT_REQUESTED = "AppointmentPaymentRequested"
    CONFIRMED = "AppointmentConfirmed"
    PROVIDER_CONFIRMATION_REQUESTED = "AppointmentProviderConfirmationRequested"
    ACCEPTED_BY_PROVIDER = "AppointmentAcceptedByProvider"
    DECLINED_BY_PROVIDER = "AppointmentDeclinedByProvider"

    RESCHEDULED = "AppointmentRescheduled"
    RESCHEDULE_PROPOSED = "AppointmentRescheduleProposed"

    CANCELLED_BY_PATIENT = "AppointmentCancelledByPatient"
    CANCELLED_BY_PROVIDER = "AppointmentCancelledByProvider"
    CANCELLED_BY_PLATFORM = "AppointmentCancelledByPlatform"

    CHECK_IN_OPENED = "AppointmentCheckInOpened"
    PATIENT_CHECKED_IN = "AppointmentPatientCheckedIn"
    PROVIDER_CHECKED_IN = "AppointmentProviderCheckedIn"

    STARTED = "AppointmentStarted"
    COMPLETED = "AppointmentCompleted"

    PATIENT_NO_SHOW = "AppointmentPatientNoShow"
    PROVIDER_NO_SHOW = "AppointmentProviderNoShow"

    EXPIRED = "AppointmentExpired"
    REFUND_REQUESTED = "AppointmentRefundRequested"

    REMINDER_DUE = "AppointmentReminderDue"

    WAITLIST_AVAILABILITY_FOUND = "AppointmentWaitlistAvailabilityFound"


class AppointmentNotification:
    """Template codes requested from the (future) Notification module
    (spec section 24) — dispatched to the mocked adapters in
    `app/core/notifications.py`, same as every other module does today.
    """

    HOLD_CREATED = "APPOINTMENT_HOLD_CREATED"
    PENDING_PAYMENT = "APPOINTMENT_PENDING_PAYMENT"
    CONFIRMED = "APPOINTMENT_CONFIRMED"
    PROVIDER_CONFIRMATION_REQUIRED = "APPOINTMENT_PROVIDER_CONFIRMATION_REQUIRED"
    PROVIDER_ACCEPTED = "APPOINTMENT_PROVIDER_ACCEPTED"
    PROVIDER_DECLINED = "APPOINTMENT_PROVIDER_DECLINED"
    RESCHEDULED = "APPOINTMENT_RESCHEDULED"
    RESCHEDULE_PROPOSED = "APPOINTMENT_RESCHEDULE_PROPOSED"
    CANCELLED = "APPOINTMENT_CANCELLED"
    REFUND_INITIATED = "APPOINTMENT_REFUND_INITIATED"
    CHECK_IN_OPENED = "APPOINTMENT_CHECK_IN_OPENED"
    REMINDER = "APPOINTMENT_REMINDER"
    PROVIDER_RUNNING_LATE = "APPOINTMENT_PROVIDER_RUNNING_LATE"
    COMPLETED = "APPOINTMENT_COMPLETED"
    FOLLOW_UP_REQUIRED = "APPOINTMENT_FOLLOW_UP_REQUIRED"
    PATIENT_NO_SHOW = "APPOINTMENT_PATIENT_NO_SHOW"
    PROVIDER_NO_SHOW = "APPOINTMENT_PROVIDER_NO_SHOW"
    WAITLIST_AVAILABILITY_FOUND = "APPOINTMENT_WAITLIST_AVAILABILITY_FOUND"
