"""Domain events published by the Consultation module (spec section 25).

Same transactional-outbox pattern as every other module: written to this
module's own `consultation_event_outbox` table in the same transaction as
the business change, delivered by `app.core.outbox.OutboxDispatcher`
outside any request transaction. See `application/outbox_dispatcher.py`.

High-volume heartbeats, media packets, and connection statistics are
telemetry and deliberately do NOT get outbox events (spec 25, last line).
"""

from __future__ import annotations


class ConsultationEvent:
    CREATED = "ConsultationCreated"
    PROVISIONING_REQUESTED = "ConsultationProvisioningRequested"
    SESSION_CREATED = "ConsultationSessionCreated"
    COMMUNICATION_READY = "ConsultationCommunicationReady"
    PROVISIONING_FAILED = "ConsultationProvisioningFailed"

    CONSENT_GRANTED = "ConsultationConsentGranted"
    CONSENT_DECLINED = "ConsultationConsentDeclined"
    CONSENT_WITHDRAWN = "ConsultationConsentWithdrawn"

    PARTICIPANT_INVITED = "ConsultationParticipantInvited"
    PARTICIPANT_INVITATION_ACCEPTED = "ConsultationParticipantInvitationAccepted"
    PARTICIPANT_REVOKED = "ConsultationParticipantRevoked"
    PARTICIPANT_JOINED = "ConsultationParticipantJoined"
    PARTICIPANT_LEFT = "ConsultationParticipantLeft"

    STARTED = "ConsultationStarted"
    PAUSED = "ConsultationPaused"
    RESUMED = "ConsultationResumed"
    COMPLETED = "ConsultationCompleted"
    CANCELLED = "ConsultationCancelled"
    FAILED = "ConsultationFailed"
    PATIENT_NO_SHOW = "ConsultationPatientNoShow"
    PROVIDER_NO_SHOW = "ConsultationProviderNoShow"

    MESSAGE_SENT = "ConsultationMessageSent"
    ATTACHMENT_AVAILABLE = "ConsultationAttachmentAvailable"

    CLINICAL_NOTE_DRAFTED = "ConsultationClinicalNoteDrafted"
    CLINICAL_NOTE_SIGNED = "ConsultationClinicalNoteSigned"
    CLINICAL_NOTE_AMENDED = "ConsultationClinicalNoteAmended"

    DIAGNOSIS_RECORDED = "ConsultationDiagnosisRecorded"
    OBSERVATION_RECORDED = "ConsultationObservationRecorded"
    OUTCOME_RECORDED = "ConsultationOutcomeRecorded"

    PRESCRIPTION_REQUESTED = "ConsultationPrescriptionRequested"
    REFERRAL_REQUESTED = "ConsultationReferralRequested"
    FOLLOW_UP_RECOMMENDED = "ConsultationFollowUpRecommended"
    EMERGENCY_ESCALATION_DECLARED = "ConsultationEmergencyEscalationDeclared"

    RECORDING_STARTED = "ConsultationRecordingStarted"
    RECORDING_STOPPED = "ConsultationRecordingStopped"
    RECORDING_AVAILABLE = "ConsultationRecordingAvailable"

    INCIDENT_RAISED = "ConsultationIncidentRaised"

    # Internal-only outbox event types (not in spec 25's public list) used
    # to drive this module's own outbox-triggered side effects, same
    # "internal command as outbox event" idiom
    # `appointments/application/outbox_dispatcher.py` uses for
    # `_deliver_consultation_session_request`.
    MEDICAL_RECORD_ARTIFACT_REQUESTED = "MedicalRecordArtifactRequested"


class ConsultationNotification:
    """Template codes requested from the (future) Notification module
    (spec section 23.10) — dispatched to the mocked adapters in
    `app/core/notifications.py`, same as every other module does today.
    """

    COMMUNICATION_READY = "CONSULTATION_COMMUNICATION_READY"
    CONSENT_REQUIRED = "CONSULTATION_CONSENT_REQUIRED"
    JOIN_WINDOW_OPENED = "CONSULTATION_JOIN_WINDOW_OPENED"
    PARTICIPANT_INVITED = "CONSULTATION_PARTICIPANT_INVITED"
    PARTICIPANT_REMOVED = "CONSULTATION_PARTICIPANT_REMOVED"
    FAILED = "CONSULTATION_FAILED"
    SUMMARY_AVAILABLE = "CONSULTATION_SUMMARY_AVAILABLE"
    NOTE_OVERDUE = "CONSULTATION_NOTE_OVERDUE"
    FOLLOW_UP_RECOMMENDED = "CONSULTATION_FOLLOW_UP_RECOMMENDED"
    AMENDMENT_AVAILABLE = "CONSULTATION_AMENDMENT_AVAILABLE"
    RECORDING_AVAILABLE = "CONSULTATION_RECORDING_AVAILABLE"
