"""Consultation module error codes (spec section 30) mapped to HTTP status
codes, following the exact same pattern as
`app.modules.appointments.domain.exceptions.AppointmentError`.
"""

from __future__ import annotations

from app.core.exceptions import AppError, ErrorField

_REGISTRY: dict[str, tuple[int, str]] = {
    # 30.1 Consultation lifecycle
    "CONSULTATION_NOT_FOUND": (404, "The consultation was not found."),
    "CONSULTATION_ALREADY_EXISTS": (409, "A consultation already exists for this appointment."),
    "CONSULTATION_STATE_INVALID": (409, "This action is not allowed in the consultation's current state."),
    "CONSULTATION_VERSION_CONFLICT": (409, "The consultation was modified elsewhere. Please refresh and try again."),
    "CONSULTATION_NOT_READY": (409, "The consultation is not yet ready."),
    "CONSULTATION_ALREADY_STARTED": (409, "This consultation has already started."),
    "CONSULTATION_ALREADY_COMPLETED": (409, "This consultation has already been completed."),
    "CONSULTATION_CANCELLED": (409, "This consultation has been cancelled."),
    "CONSULTATION_FAILED": (409, "This consultation has failed."),
    "CONSULTATION_START_WINDOW_NOT_OPEN": (409, "The provider start window is not yet open."),
    "CONSULTATION_JOIN_WINDOW_NOT_OPEN": (409, "The join window is not yet open."),
    "CONSULTATION_JOIN_WINDOW_CLOSED": (410, "The join window for this consultation has closed."),
    "CONSULTATION_PROVIDER_NOT_AUTHORISED": (
        403,
        "You are not authorised to perform this action for this consultation.",
    ),
    "CONSULTATION_PARTICIPANT_NOT_AUTHORISED": (403, "You are not authorised to access this consultation."),
    "CONSULTATION_PARTICIPANT_NOT_FOUND": (404, "The participant was not found."),
    "CONSULTATION_PARTICIPANT_TYPE_NOT_ALLOWED": (422, "This participant type is not allowed."),
    "CONSULTATION_PARTICIPANT_INVITATION_INVALID": (409, "This invitation is not valid."),
    "CONSULTATION_PARTICIPANT_INVITATION_EXPIRED": (410, "This invitation has expired."),
    "CONSULTATION_REQUIRED_PARTICIPANT_ABSENT": (409, "A required participant is not present."),
    # 30.2 Consent and access
    "CONSULTATION_CONSENT_REQUIRED": (409, "Required consent has not been granted."),
    "CONSULTATION_CONSENT_DECLINED": (409, "Required consent was declined."),
    "CONSULTATION_CONSENT_WITHDRAWN": (409, "Required consent has been withdrawn."),
    "CONSULTATION_CONSENT_POLICY_INVALID": (422, "The consent policy is not valid for this consultation."),
    "CONSULTATION_GUARDIAN_AUTHORITY_INVALID": (403, "Guardian authority could not be validated."),
    "CONSULTATION_ACCESS_GRANT_INVALID": (403, "This access grant is not valid."),
    "CONSULTATION_ACCESS_GRANT_EXPIRED": (410, "This access grant has expired."),
    "CONSULTATION_ACCESS_GRANT_REVOKED": (403, "This access grant has been revoked."),
    "CONSULTATION_CAPABILITY_NOT_ALLOWED": (403, "This capability is not allowed for your participant role."),
    "CONSULTATION_ACTIVE_SESSION_LIMIT_REACHED": (429, "Too many active sessions for this participant."),
    # 30.3 Provisioning and real-time
    "CONSULTATION_PROVISIONING_PENDING": (409, "The communication session is still being provisioned."),
    "CONSULTATION_PROVISIONING_FAILED": (502, "The communication session could not be provisioned."),
    "CONSULTATION_COMMUNICATION_SESSION_NOT_FOUND": (404, "No communication session exists for this consultation."),
    "CONSULTATION_COMMUNICATION_SESSION_NOT_READY": (409, "The communication session is not yet ready."),
    "CONSULTATION_COMMUNICATION_PROVIDER_UNAVAILABLE": (
        503,
        "The real-time communication provider is currently unavailable.",
    ),
    "CONSULTATION_WEBHOOK_SIGNATURE_INVALID": (401, "The webhook signature could not be verified."),
    "CONSULTATION_WEBHOOK_REPLAY_DETECTED": (409, "This webhook event has already been processed."),
    "CONSULTATION_PRESENCE_EVENT_INVALID": (422, "The presence event is invalid."),
    # 30.4 Messaging
    "CONSULTATION_MESSAGE_NOT_FOUND": (404, "The message was not found."),
    "CONSULTATION_MESSAGE_WINDOW_CLOSED": (409, "Messaging is not available for this consultation."),
    "CONSULTATION_MESSAGE_TOO_LARGE": (422, "The message exceeds the maximum allowed length."),
    "CONSULTATION_MESSAGE_TYPE_NOT_ALLOWED": (422, "This message type may not be submitted directly."),
    "CONSULTATION_MESSAGE_RATE_LIMITED": (429, "You are sending messages too quickly. Please slow down."),
    "CONSULTATION_MESSAGE_ATTACHMENT_INVALID": (422, "The referenced attachment is not valid for this message."),
    # 30.5 Notes and clinical data
    "CONSULTATION_NOTE_NOT_FOUND": (404, "The clinical note was not found."),
    "CONSULTATION_NOTE_NOT_EDITABLE": (409, "This note can no longer be edited."),
    "CONSULTATION_NOTE_INCOMPLETE": (422, "The note is missing required fields."),
    "CONSULTATION_NOTE_ALREADY_SIGNED": (409, "This note version has already been signed."),
    "CONSULTATION_NOTE_VERSION_CONFLICT": (409, "The note was modified elsewhere. Please refresh and try again."),
    "CONSULTATION_NOTE_SIGNATURE_REQUIRED": (409, "A signature is required to complete this action."),
    "CONSULTATION_NOTE_SIGNATURE_INVALID": (422, "The signature request is not valid."),
    "CONSULTATION_NOTE_AMENDMENT_REASON_REQUIRED": (422, "An amendment reason is required."),
    "CONSULTATION_NOTE_VOID_NOT_ALLOWED": (403, "This note cannot be voided."),
    "CONSULTATION_DIAGNOSIS_NOT_FOUND": (404, "The diagnosis was not found."),
    "CONSULTATION_DIAGNOSIS_CODE_INVALID": (422, "The diagnosis code is not valid."),
    "CONSULTATION_DIAGNOSIS_LOCKED": (409, "This diagnosis is part of a signed note and cannot be modified directly."),
    "CONSULTATION_OBSERVATION_INVALID": (422, "The observation is not valid."),
    "CONSULTATION_OBSERVATION_NOT_FOUND": (404, "The observation was not found."),
    "CONSULTATION_DOCUMENTATION_WINDOW_CLOSED": (409, "The documentation window for this consultation has closed."),
    "CONSULTATION_SUMMARY_NOT_AVAILABLE": (404, "A signed summary is not yet available for this consultation."),
    # 30.6 Attachments and recording
    "CONSULTATION_ATTACHMENT_NOT_FOUND": (404, "The attachment was not found."),
    "CONSULTATION_ATTACHMENT_TYPE_NOT_ALLOWED": (422, "This attachment type is not allowed."),
    "CONSULTATION_ATTACHMENT_FILE_TOO_LARGE": (422, "The file exceeds the maximum allowed size."),
    "CONSULTATION_ATTACHMENT_MIME_TYPE_NOT_ALLOWED": (422, "This file type is not allowed."),
    "CONSULTATION_ATTACHMENT_PROCESSING": (409, "This attachment is still being processed."),
    "CONSULTATION_ATTACHMENT_REJECTED": (409, "This attachment was rejected."),
    "CONSULTATION_ATTACHMENT_MALWARE_DETECTED": (409, "This attachment failed a security scan."),
    "CONSULTATION_ATTACHMENT_LOCKED": (
        409,
        "This attachment is part of a signed clinical record and cannot be removed.",
    ),
    "CONSULTATION_RECORDING_NOT_ALLOWED": (403, "Recording is not permitted for this consultation."),
    "CONSULTATION_RECORDING_CONSENT_REQUIRED": (
        409,
        "Recording consent has not been granted by every required participant.",
    ),
    "CONSULTATION_RECORDING_ALREADY_ACTIVE": (409, "A recording is already active for this consultation."),
    "CONSULTATION_RECORDING_NOT_ACTIVE": (409, "No active recording exists for this consultation."),
    "CONSULTATION_RECORDING_PROVIDER_FAILED": (502, "The recording could not be started or stopped."),
    # 30.7 Integrations
    "CONSULTATION_APPOINTMENT_INVALID": (422, "The appointment is not eligible for a consultation."),
    "CONSULTATION_PATIENT_INVALID": (422, "The patient could not be validated."),
    "CONSULTATION_PROVIDER_INVALID": (422, "The provider could not be validated."),
    "CONSULTATION_SCREENING_REQUIRED": (409, "A completed screening is required before this consultation can proceed."),
    "CONSULTATION_SCREENING_EMERGENCY_FLAG": (409, "The screening outcome flagged an emergency."),
    "CONSULTATION_PRESCRIPTION_REQUEST_FAILED": (502, "The prescription request could not be submitted."),
    "CONSULTATION_REFERRAL_REQUEST_FAILED": (502, "The referral request could not be submitted."),
    "CONSULTATION_MEDICAL_RECORD_HANDOFF_FAILED": (
        502,
        "The signed record could not be handed off to Medical Records.",
    ),
    # Incidents / back-office
    "CONSULTATION_INCIDENT_NOT_FOUND": (404, "The incident was not found."),
}


class ConsultationError(AppError):
    @classmethod
    def for_code(
        cls,
        code: str,
        message: str | None = None,
        *,
        fields: list[ErrorField] | None = None,
        details: dict | None = None,
    ) -> ConsultationError:
        status_code, default_message = _REGISTRY.get(code, (400, "The request could not be completed."))
        return cls(
            code=code, message=message or default_message, status_code=status_code, fields=fields, details=details
        )
