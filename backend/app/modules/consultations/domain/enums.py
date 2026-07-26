"""Enum value sets for the Consultation module (spec sections 4-5, 26).
Plain `str, Enum` classes transcribed directly from the spec's CHECK
constraints, same convention as every other module's `domain/enums.py`
(e.g. `app.modules.appointments.domain.enums`).

`DeliveryMode` is this module's own copy (5 values — no `GROUP_SESSION`,
unlike Appointments' 6-value enum) rather than an import from
`app.modules.appointments.domain.enums`, the same "own copy, not a
cross-module domain dependency" boundary Appointments itself already
keeps relative to Providers.
"""

from __future__ import annotations

from enum import Enum


class DeliveryMode(str, Enum):
    """Spec section 1 / 26.2 `delivery_mode` check."""

    VIDEO = "VIDEO"
    AUDIO = "AUDIO"
    SECURE_CHAT = "SECURE_CHAT"
    IN_PERSON = "IN_PERSON"
    HOME_VISIT = "HOME_VISIT"


VIRTUAL_DELIVERY_MODES: frozenset[str] = frozenset(
    {DeliveryMode.VIDEO.value, DeliveryMode.AUDIO.value, DeliveryMode.SECURE_CHAT.value}
)

# Default participant media capabilities by delivery mode (spec 12.1's
# `requestedCapabilities`/`capabilities` examples) — the maximum a
# PATIENT/PRIMARY_PROVIDER participant may ever be granted; join-access
# issuance further intersects this with what the caller actually requests.
DEFAULT_CAPABILITIES_BY_DELIVERY_MODE: dict[str, list[str]] = {
    DeliveryMode.VIDEO.value: ["AUDIO", "VIDEO", "CHAT"],
    DeliveryMode.AUDIO.value: ["AUDIO", "CHAT"],
    DeliveryMode.SECURE_CHAT.value: ["CHAT"],
    DeliveryMode.IN_PERSON.value: [],
    DeliveryMode.HOME_VISIT.value: [],
}


class ConsultationStatus(str, Enum):
    """Spec section 5.1/5.2."""

    SCHEDULED = "SCHEDULED"
    PROVISIONING = "PROVISIONING"
    READY = "READY"
    WAITING_ROOM = "WAITING_ROOM"
    IN_PROGRESS = "IN_PROGRESS"
    PAUSED = "PAUSED"
    COMPLETED = "COMPLETED"
    CANCELLED = "CANCELLED"
    FAILED = "FAILED"
    PATIENT_NO_SHOW = "PATIENT_NO_SHOW"
    PROVIDER_NO_SHOW = "PROVIDER_NO_SHOW"


# Spec section 5.2's transition table, applied by every application service
# before mutating `consultations.status` — same pattern as
# `appointments.domain.enums.APPOINTMENT_STATUS_TRANSITIONS`. `CANCELLED`
# from IN_PROGRESS/PAUSED is deliberately omitted here ("only through an
# incident override" per 5.2) — that path goes through the forced-
# termination service, which bypasses this table intentionally rather than
# adding CANCELLED as an ordinarily-reachable target from an active
# encounter.
CONSULTATION_STATUS_TRANSITIONS: dict[str, frozenset[str]] = {
    ConsultationStatus.SCHEDULED.value: frozenset(
        {ConsultationStatus.PROVISIONING.value, ConsultationStatus.CANCELLED.value}
    ),
    ConsultationStatus.PROVISIONING.value: frozenset(
        {ConsultationStatus.READY.value, ConsultationStatus.FAILED.value, ConsultationStatus.CANCELLED.value}
    ),
    ConsultationStatus.READY.value: frozenset(
        {
            ConsultationStatus.WAITING_ROOM.value,
            ConsultationStatus.IN_PROGRESS.value,
            ConsultationStatus.CANCELLED.value,
            ConsultationStatus.FAILED.value,
            ConsultationStatus.PATIENT_NO_SHOW.value,
            ConsultationStatus.PROVIDER_NO_SHOW.value,
        }
    ),
    ConsultationStatus.WAITING_ROOM.value: frozenset(
        {
            ConsultationStatus.IN_PROGRESS.value,
            ConsultationStatus.CANCELLED.value,
            ConsultationStatus.FAILED.value,
            ConsultationStatus.PATIENT_NO_SHOW.value,
            ConsultationStatus.PROVIDER_NO_SHOW.value,
        }
    ),
    ConsultationStatus.IN_PROGRESS.value: frozenset(
        {ConsultationStatus.PAUSED.value, ConsultationStatus.COMPLETED.value, ConsultationStatus.FAILED.value}
    ),
    ConsultationStatus.PAUSED.value: frozenset(
        {ConsultationStatus.IN_PROGRESS.value, ConsultationStatus.COMPLETED.value, ConsultationStatus.FAILED.value}
    ),
    ConsultationStatus.COMPLETED.value: frozenset(),
    ConsultationStatus.CANCELLED.value: frozenset(),
    ConsultationStatus.FAILED.value: frozenset(),
    ConsultationStatus.PATIENT_NO_SHOW.value: frozenset(),
    ConsultationStatus.PROVIDER_NO_SHOW.value: frozenset(),
}

# States from which an incident-override forced termination may still move
# straight to CANCELLED (spec 5.2's "only through an incident override").
FORCE_TERMINABLE_STATUSES: frozenset[str] = frozenset(
    {ConsultationStatus.IN_PROGRESS.value, ConsultationStatus.PAUSED.value}
)

ACTIVE_ENCOUNTER_STATUSES: frozenset[str] = frozenset(
    {ConsultationStatus.IN_PROGRESS.value, ConsultationStatus.PAUSED.value}
)

# Statuses an appointment cancellation may still cleanly cancel (spec 6.5) —
# everything before the encounter actually starts.
PRE_START_STATUSES: frozenset[str] = frozenset(
    {
        ConsultationStatus.SCHEDULED.value,
        ConsultationStatus.PROVISIONING.value,
        ConsultationStatus.READY.value,
        ConsultationStatus.WAITING_ROOM.value,
    }
)


def is_transition_allowed(current: str, target: str) -> bool:
    return target in CONSULTATION_STATUS_TRANSITIONS.get(current, frozenset())


class ProvisioningStatus(str, Enum):
    """Spec section 5.3."""

    NOT_REQUIRED = "NOT_REQUIRED"
    NOT_REQUESTED = "NOT_REQUESTED"
    PENDING = "PENDING"
    READY = "READY"
    RETRY_SCHEDULED = "RETRY_SCHEDULED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"
    EXPIRED = "EXPIRED"


class DocumentationStatus(str, Enum):
    """Spec section 5.4."""

    NOT_STARTED = "NOT_STARTED"
    DRAFT = "DRAFT"
    SIGNATURE_REQUIRED = "SIGNATURE_REQUIRED"
    SIGNED = "SIGNED"
    AMENDED = "AMENDED"
    OVERDUE = "OVERDUE"
    VOIDED = "VOIDED"


class ConsentState(str, Enum):
    """Spec section 5.5."""

    NOT_REQUIRED = "NOT_REQUIRED"
    PENDING = "PENDING"
    SATISFIED = "SATISFIED"
    DECLINED = "DECLINED"
    WITHDRAWN = "WITHDRAWN"
    EXPIRED = "EXPIRED"


class CommunicationSessionStatus(str, Enum):
    """Spec section 5.6."""

    PENDING = "PENDING"
    READY = "READY"
    ACTIVE = "ACTIVE"
    ENDED = "ENDED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"
    EXPIRED = "EXPIRED"


class ParticipantType(str, Enum):
    """Spec section 4.2 / 26.3 `participant_type` check."""

    PATIENT = "PATIENT"
    DEPENDANT = "DEPENDANT"
    GUARDIAN = "GUARDIAN"
    PRIMARY_PROVIDER = "PRIMARY_PROVIDER"
    ADDITIONAL_PROVIDER = "ADDITIONAL_PROVIDER"
    INTERPRETER = "INTERPRETER"
    OBSERVER = "OBSERVER"


CARE_SUBJECT_PARTICIPANT_TYPES: frozenset[str] = frozenset(
    {ParticipantType.PATIENT.value, ParticipantType.DEPENDANT.value}
)
PROVIDER_PARTICIPANT_TYPES: frozenset[str] = frozenset(
    {ParticipantType.PRIMARY_PROVIDER.value, ParticipantType.ADDITIONAL_PROVIDER.value}
)
# Participant types that may be invited post-creation via spec 10.3 (not
# created automatically at consultation-creation time). OBSERVER is
# excluded per spec 4.2/10.3: "disabled by default... prohibited unless a
# separate approved workflow enables it" — no such workflow exists yet.
INVITABLE_PARTICIPANT_TYPES: frozenset[str] = frozenset(
    {ParticipantType.ADDITIONAL_PROVIDER.value, ParticipantType.INTERPRETER.value}
)


class InvitationStatus(str, Enum):
    """Spec section 5.7."""

    NOT_REQUIRED = "NOT_REQUIRED"
    INVITED = "INVITED"
    ACCEPTED = "ACCEPTED"
    DECLINED = "DECLINED"
    REVOKED = "REVOKED"


class AttendanceStatus(str, Enum):
    """Spec section 5.7."""

    EXPECTED = "EXPECTED"
    IN_WAITING_ROOM = "IN_WAITING_ROOM"
    PRESENT = "PRESENT"
    LEFT = "LEFT"
    REMOVED = "REMOVED"
    NO_SHOW = "NO_SHOW"


class NoteStatus(str, Enum):
    """Spec section 5.8."""

    DRAFT = "DRAFT"
    SIGNED = "SIGNED"
    AMENDED = "AMENDED"
    VOIDED = "VOIDED"


class NoteType(str, Enum):
    """Spec section 26.10 `note_type` check."""

    ENCOUNTER_NOTE = "ENCOUNTER_NOTE"
    ADDITIONAL_PROVIDER_NOTE = "ADDITIONAL_PROVIDER_NOTE"
    SUPERVISOR_NOTE = "SUPERVISOR_NOTE"


class NoteVersionChangeType(str, Enum):
    """Spec section 26.11 `change_type` check."""

    DRAFT_SAVE = "DRAFT_SAVE"
    AMENDMENT = "AMENDMENT"
    ADMINISTRATIVE_VOID = "ADMINISTRATIVE_VOID"


class SignatureMethod(str, Enum):
    """Spec section 26.12 `signature_method` check."""

    REAUTHENTICATED_ELECTRONIC_SIGNATURE = "REAUTHENTICATED_ELECTRONIC_SIGNATURE"
    MFA_ELECTRONIC_SIGNATURE = "MFA_ELECTRONIC_SIGNATURE"
    DIGITAL_CERTIFICATE = "DIGITAL_CERTIFICATE"


class IdentityAssuranceLevel(str, Enum):
    """Spec section 26.12 `identity_assurance_level` check."""

    AAL2 = "AAL2"
    AAL3 = "AAL3"


class DiagnosisType(str, Enum):
    """Spec section 4.9 / 26.13 `diagnosis_type` check."""

    DIFFERENTIAL = "DIFFERENTIAL"
    WORKING = "WORKING"
    CONFIRMED = "CONFIRMED"
    RULED_OUT = "RULED_OUT"


class DiagnosisStatus(str, Enum):
    """Spec section 26.13 `status` check."""

    ACTIVE = "ACTIVE"
    RETRACTED = "RETRACTED"
    SUPERSEDED = "SUPERSEDED"


class ObservationValueType(str, Enum):
    """Spec section 26.14 `value_type` check."""

    NUMERIC = "NUMERIC"
    TEXT = "TEXT"
    BOOLEAN = "BOOLEAN"
    CODED = "CODED"


class ObservationSource(str, Enum):
    """Spec section 4.10 / 26.14 `source` check."""

    PATIENT_REPORTED = "PATIENT_REPORTED"
    PROVIDER_OBSERVED = "PROVIDER_OBSERVED"
    DEVICE_REPORTED = "DEVICE_REPORTED"
    SCREENING_IMPORTED = "SCREENING_IMPORTED"


class AbnormalFlag(str, Enum):
    """Spec section 26.14 `abnormal_flag` check."""

    LOW = "LOW"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"
    NORMAL = "NORMAL"
    UNKNOWN = "UNKNOWN"


class AttachmentType(str, Enum):
    """Spec section 18.3 / 26.15 `attachment_type` check."""

    PATIENT_SHARED_IMAGE = "PATIENT_SHARED_IMAGE"
    PATIENT_SHARED_DOCUMENT = "PATIENT_SHARED_DOCUMENT"
    PROVIDER_SHARED_DOCUMENT = "PROVIDER_SHARED_DOCUMENT"
    CLINICAL_IMAGE = "CLINICAL_IMAGE"
    SCREENSHOT = "SCREENSHOT"
    EXTERNAL_REPORT = "EXTERNAL_REPORT"
    OTHER = "OTHER"


# Disabled by default per spec 18.3 — "SHOULD be disabled by default and
# subject to additional privacy controls."
DEFAULT_DISABLED_ATTACHMENT_TYPES: frozenset[str] = frozenset({AttachmentType.SCREENSHOT.value})

# Spec 18.1's "MUST validate declared MIME type and size" — this module has
# no per-document-type requirement table like Onboarding's (spec gives no
# per-attachment-type variation), so a single global allow-list plays that
# role here. Paired with `Settings.consultation_attachment_max_file_size_bytes`.
ALLOWED_ATTACHMENT_MIME_TYPES: frozenset[str] = frozenset(
    {"application/pdf", "image/jpeg", "image/png", "image/heic"}
)


class AttachmentVisibility(str, Enum):
    """Spec section 26.15 `visibility` check."""

    ALL_PARTICIPANTS = "ALL_PARTICIPANTS"
    CLINICAL_TEAM = "CLINICAL_TEAM"
    PATIENT_AND_PROVIDER = "PATIENT_AND_PROVIDER"
    PROVIDER_ONLY = "PROVIDER_ONLY"


class AttachmentProcessingStatus(str, Enum):
    """Spec section 26.15 `processing_status` check."""

    PENDING_UPLOAD = "PENDING_UPLOAD"
    UPLOADED = "UPLOADED"
    PROCESSING = "PROCESSING"
    AVAILABLE = "AVAILABLE"
    REJECTED = "REJECTED"
    MALWARE_DETECTED = "MALWARE_DETECTED"
    REMOVED = "REMOVED"


class OutcomeDisposition(str, Enum):
    """Spec section 4.12 / 26.16 `disposition` check."""

    SELF_CARE = "SELF_CARE"
    ROUTINE_FOLLOW_UP = "ROUTINE_FOLLOW_UP"
    FOLLOW_UP_REQUIRED = "FOLLOW_UP_REQUIRED"
    REFERRED = "REFERRED"
    PRESCRIPTION_ISSUED = "PRESCRIPTION_ISSUED"
    TESTS_REQUESTED = "TESTS_REQUESTED"
    EMERGENCY_ESCALATION = "EMERGENCY_ESCALATION"
    HOSPITAL_ADMISSION_RECOMMENDED = "HOSPITAL_ADMISSION_RECOMMENDED"
    NO_CLINICAL_SERVICE_DELIVERED = "NO_CLINICAL_SERVICE_DELIVERED"
    OTHER = "OTHER"


class RecordingStatus(str, Enum):
    """Spec section 5.9."""

    DISABLED = "DISABLED"
    CONSENT_PENDING = "CONSENT_PENDING"
    READY = "READY"
    RECORDING = "RECORDING"
    STOPPED = "STOPPED"
    PROCESSING = "PROCESSING"
    AVAILABLE = "AVAILABLE"
    FAILED = "FAILED"
    DELETED = "DELETED"


ACTIVE_RECORDING_STATUSES: frozenset[str] = frozenset(
    {
        RecordingStatus.CONSENT_PENDING.value,
        RecordingStatus.READY.value,
        RecordingStatus.RECORDING.value,
        RecordingStatus.STOPPED.value,
        RecordingStatus.PROCESSING.value,
    }
)


class IncidentCategory(str, Enum):
    """Spec section 4.13 / 26.20 `category` check."""

    CONNECTION_FAILURE = "CONNECTION_FAILURE"
    IDENTITY_CONCERN = "IDENTITY_CONCERN"
    CONSENT_CONCERN = "CONSENT_CONCERN"
    INAPPROPRIATE_BEHAVIOUR = "INAPPROPRIATE_BEHAVIOUR"
    PRIVACY_BREACH = "PRIVACY_BREACH"
    CLINICAL_SAFETY = "CLINICAL_SAFETY"
    EMERGENCY_ESCALATION = "EMERGENCY_ESCALATION"
    PROVIDER_NO_SHOW = "PROVIDER_NO_SHOW"
    PATIENT_NO_SHOW = "PATIENT_NO_SHOW"
    OTHER = "OTHER"


class IncidentSeverity(str, Enum):
    """Spec section 26.20 `severity` check."""

    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"


class IncidentStatus(str, Enum):
    """Spec section 26.20 `status` check."""

    OPEN = "OPEN"
    UNDER_REVIEW = "UNDER_REVIEW"
    RESOLVED = "RESOLVED"
    CLOSED = "CLOSED"


class ConsentType(str, Enum):
    """Spec section 4.5 / 26.4 `consent_type` check."""

    TELECONSULTATION = "TELECONSULTATION"
    CLINICAL_DATA_PROCESSING = "CLINICAL_DATA_PROCESSING"
    PARTICIPANT_DATA_SHARING = "PARTICIPANT_DATA_SHARING"
    GUARDIAN_AUTHORITY = "GUARDIAN_AUTHORITY"
    INTERPRETER_PARTICIPATION = "INTERPRETER_PARTICIPATION"
    CONSULTATION_RECORDING = "CONSULTATION_RECORDING"


# Consent types resolved automatically at consultation-creation time (spec
# 6.3 "resolve consent requirements"). GUARDIAN_AUTHORITY/
# INTERPRETER_PARTICIPATION are resolved when the relevant participant is
# added instead; CONSULTATION_RECORDING is never mandatory up front since
# recording is opt-in per spec 20.1.
BASE_MANDATORY_CONSENT_TYPES: frozenset[str] = frozenset(
    {ConsentType.TELECONSULTATION.value, ConsentType.CLINICAL_DATA_PROCESSING.value}
)


class ConsentDecision(str, Enum):
    """Spec section 26.4 `decision` check."""

    GRANTED = "GRANTED"
    DECLINED = "DECLINED"


class ConsentCaptureMethod(str, Enum):
    """Spec section 26.4 `capture_method` check."""

    WEB_CHECKBOX = "WEB_CHECKBOX"
    MOBILE_CONFIRMATION = "MOBILE_CONFIRMATION"
    VERBAL_RECORDED = "VERBAL_RECORDED"
    ASSISTED_BACK_OFFICE = "ASSISTED_BACK_OFFICE"
    EXTERNAL_SIGNED_FORM = "EXTERNAL_SIGNED_FORM"


class MessageType(str, Enum):
    """Spec section 4.7 / 26.8 `message_type` check."""

    TEXT = "TEXT"
    SYSTEM = "SYSTEM"
    ATTACHMENT_REFERENCE = "ATTACHMENT_REFERENCE"
    CLINICAL_INSTRUCTION = "CLINICAL_INSTRUCTION"


# Message types an ordinary participant may submit via the API — SYSTEM is
# reserved for trusted backend services (spec 15.4 "System messages MUST be
# created only by trusted backend services").
PARTICIPANT_SUBMITTABLE_MESSAGE_TYPES: frozenset[str] = frozenset(
    {MessageType.TEXT.value, MessageType.ATTACHMENT_REFERENCE.value, MessageType.CLINICAL_INSTRUCTION.value}
)


class StatusDimension(str, Enum):
    """Spec section 26.19 `status_dimension` check."""

    OPERATIONAL = "OPERATIONAL"
    PROVISIONING = "PROVISIONING"
    DOCUMENTATION = "DOCUMENTATION"
    CONSENT = "CONSENT"
    RECORDING = "RECORDING"


class DeviceClass(str, Enum):
    """Spec section 26.7 `device_class` check."""

    WEB = "WEB"
    MOBILE = "MOBILE"
    TABLET = "TABLET"
    ROOM_SYSTEM = "ROOM_SYSTEM"
    OTHER = "OTHER"


class ConnectionQuality(str, Enum):
    """Spec section 13.3 / 26.7 `connection_quality` check."""

    GOOD = "GOOD"
    FAIR = "FAIR"
    POOR = "POOR"
    UNKNOWN = "UNKNOWN"


class ConnectionCheckResult(str, Enum):
    """Spec section 13.4 — bounded connection-check outcome."""

    PASS_ = "PASS"
    WARN = "WARN"
    FAIL = "FAIL"
