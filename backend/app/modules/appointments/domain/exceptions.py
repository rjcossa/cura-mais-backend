"""Appointments module error codes (spec section 32) mapped to HTTP status
codes, following the exact same pattern as
`app.modules.providers.domain.exceptions.ProviderError`.
"""

from __future__ import annotations

from app.core.exceptions import AppError, ErrorField

_REGISTRY: dict[str, tuple[int, str]] = {
    # 32.1 Availability
    "AVAILABILITY_RULE_NOT_FOUND": (404, "The availability rule was not found."),
    "AVAILABILITY_RULE_INVALID": (422, "The availability rule is invalid."),
    "AVAILABILITY_RULE_OVERLAP": (409, "This rule overlaps with an existing availability rule."),
    "AVAILABILITY_RULE_NOT_EDITABLE": (409, "This availability rule can no longer be edited."),
    "AVAILABILITY_EXCEPTION_NOT_FOUND": (404, "The availability exception was not found."),
    "AVAILABILITY_EXCEPTION_CONFLICTS_WITH_APPOINTMENTS": (
        409,
        "This exception conflicts with existing appointments that must be rescheduled or cancelled first.",
    ),
    "AVAILABILITY_TIMEZONE_INVALID": (422, "The supplied time zone is not recognised."),
    "AVAILABILITY_SLOT_GENERATION_FAILED": (500, "Slot generation failed."),
    # 32.2 Slot and hold
    "APPOINTMENT_SLOT_NOT_FOUND": (404, "The appointment slot was not found."),
    "APPOINTMENT_SLOT_NOT_AVAILABLE": (409, "The selected appointment time is no longer available."),
    "APPOINTMENT_SLOT_FULL": (409, "This appointment slot is fully booked."),
    "APPOINTMENT_SLOT_EXPIRED": (409, "This appointment slot has expired."),
    "APPOINTMENT_HOLD_NOT_FOUND": (404, "The slot hold was not found."),
    "APPOINTMENT_HOLD_EXPIRED": (409, "This hold has expired. Please search for availability again."),
    "APPOINTMENT_HOLD_ALREADY_CONSUMED": (409, "This hold has already been used."),
    "APPOINTMENT_HOLD_OWNERSHIP_INVALID": (403, "This hold does not belong to you."),
    "APPOINTMENT_ACTIVE_HOLD_LIMIT_REACHED": (429, "You have reached the maximum number of active holds."),
    # 32.3 Booking
    "APPOINTMENT_NOT_FOUND": (404, "The appointment was not found."),
    "APPOINTMENT_ALREADY_EXISTS": (409, "An appointment already exists for this request."),
    "APPOINTMENT_STATE_INVALID": (409, "This action is not allowed in the appointment's current state."),
    "APPOINTMENT_BOOKING_NOT_ALLOWED": (403, "You are not allowed to book this appointment."),
    "APPOINTMENT_PROVIDER_NOT_BOOKABLE": (409, "This provider is not currently accepting bookings."),
    "APPOINTMENT_SERVICE_NOT_ACTIVE": (409, "This service is not currently available for booking."),
    "APPOINTMENT_LOCATION_INVALID": (422, "The selected location is invalid for this booking."),
    "APPOINTMENT_DELIVERY_MODE_INVALID": (422, "This delivery mode is not supported for the selected service."),
    "APPOINTMENT_PATIENT_AGE_NOT_ALLOWED": (422, "The patient's age does not meet this service's requirements."),
    "APPOINTMENT_PATIENT_CONFLICT": (409, "The patient already has a conflicting appointment at this time."),
    "APPOINTMENT_PROVIDER_CONFLICT": (409, "The provider already has a conflicting appointment at this time."),
    "APPOINTMENT_SCREENING_REQUIRED": (409, "A completed screening is required before this booking can proceed."),
    "APPOINTMENT_SCREENING_NOT_ELIGIBLE": (409, "The screening outcome does not permit this booking."),
    "APPOINTMENT_CANCELLATION_POLICY_NOT_ACCEPTED": (422, "The cancellation policy must be accepted to book."),
    "APPOINTMENT_VERSION_CONFLICT": (409, "The appointment was modified elsewhere. Please refresh and try again."),
    # 32.4 Payment
    "APPOINTMENT_PAYMENT_REQUIRED": (402, "Payment is required to confirm this appointment."),
    "APPOINTMENT_PAYMENT_PENDING": (409, "Payment for this appointment is still pending."),
    "APPOINTMENT_PAYMENT_FAILED": (402, "Payment for this appointment failed."),
    "APPOINTMENT_PAYMENT_AMOUNT_MISMATCH": (409, "The payment amount does not match the booked price."),
    "APPOINTMENT_PAYMENT_CURRENCY_MISMATCH": (409, "The payment currency does not match the booked price."),
    "APPOINTMENT_PAYMENT_DEADLINE_EXPIRED": (409, "The payment deadline for this appointment has passed."),
    "APPOINTMENT_REFUND_FAILED": (502, "The refund could not be processed."),
    "APPOINTMENT_PAYMENT_ADJUSTMENT_REQUIRED": (
        409,
        "A payment adjustment is required before this appointment can be confirmed.",
    ),
    # 32.5 Rescheduling and cancellation
    "APPOINTMENT_RESCHEDULE_NOT_ALLOWED": (409, "This appointment cannot be rescheduled."),
    "APPOINTMENT_RESCHEDULE_NOTICE_VIOLATION": (
        409,
        "This appointment can no longer be rescheduled without an approved override — the notice period has passed.",
    ),
    "APPOINTMENT_RESCHEDULE_LIMIT_EXCEEDED": (
        409,
        "This appointment has already been rescheduled the maximum number of times.",
    ),
    "APPOINTMENT_NEW_SLOT_REQUIRED": (422, "A new slot hold is required to reschedule this appointment."),
    "APPOINTMENT_CANCELLATION_NOT_ALLOWED": (409, "This appointment cannot be cancelled."),
    "APPOINTMENT_CANCELLATION_NOTICE_VIOLATION": (
        409,
        "This appointment can no longer be cancelled free of charge — the notice period has passed.",
    ),
    "APPOINTMENT_ALREADY_CANCELLED": (409, "This appointment has already been cancelled."),
    "APPOINTMENT_ALREADY_COMPLETED": (409, "This appointment has already been completed."),
    # 32.6 Check-in
    "APPOINTMENT_CHECK_IN_NOT_OPEN": (409, "Check-in is not yet open for this appointment."),
    "APPOINTMENT_ALREADY_CHECKED_IN": (409, "This participant has already checked in."),
    "APPOINTMENT_CHECK_IN_CLOSED": (409, "The check-in window for this appointment has closed."),
    "APPOINTMENT_ATTENDANCE_UPDATE_NOT_ALLOWED": (409, "Attendance can no longer be updated for this appointment."),
    # Waitlist / back-office — not given dedicated codes in spec section 32,
    # named to match its convention (same discretion Providers' own
    # exceptions.py already exercises for its own out-of-spec-33 codes).
    "APPOINTMENT_WAITLIST_ENTRY_NOT_FOUND": (404, "The waitlist entry was not found."),
    "APPOINTMENT_WAITLIST_ENTRY_INVALID": (422, "The waitlist entry is invalid."),
}


class AppointmentError(AppError):
    @classmethod
    def for_code(
        cls,
        code: str,
        message: str | None = None,
        *,
        fields: list[ErrorField] | None = None,
        details: dict | None = None,
    ) -> AppointmentError:
        status_code, default_message = _REGISTRY.get(code, (400, "The request could not be completed."))
        return cls(
            code=code, message=message or default_message, status_code=status_code, fields=fields, details=details
        )
