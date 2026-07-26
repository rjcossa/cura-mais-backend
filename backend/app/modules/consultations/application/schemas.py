"""Pydantic request/response DTOs for every Consultation endpoint. All
subclass `CamelModel` (`app.core.schema_base`) for automatic camelCase
aliasing, same convention as every other module's `schemas.py`.
"""

from __future__ import annotations

import datetime
import uuid

from pydantic import Field

from app.core.schema_base import CamelModel

# --- Consultation retrieval (spec section 9) ------------------------------


class ConsultationProviderRefOut(CamelModel):
    id: uuid.UUID
    display_name: str | None


class ConsultationPatientRefOut(CamelModel):
    id: uuid.UUID
    display_name: str | None


class ConsultationOut(CamelModel):
    id: uuid.UUID
    consultation_number: str
    appointment_id: uuid.UUID
    status: str
    documentation_status: str
    provisioning_status: str
    delivery_mode: str
    scheduled_start_at: datetime.datetime
    scheduled_end_at: datetime.datetime
    join_window_opens_at: datetime.datetime
    join_window_closes_at: datetime.datetime
    provider: ConsultationProviderRefOut
    patient: ConsultationPatientRefOut
    consent_state: str
    join_eligible: bool
    required_actions: list[str]
    recording_status: str
    emergency_escalation: bool
    version: int


class ConsultationSummaryOut(CamelModel):
    id: uuid.UUID
    consultation_number: str
    status: str
    provider_id: uuid.UUID
    patient_id: uuid.UUID
    scheduled_start_at: datetime.datetime
    scheduled_end_at: datetime.datetime
    delivery_mode: str


class PagedConsultationsOut(CamelModel):
    content: list[ConsultationSummaryOut]
    page: int
    size: int
    total_elements: int
    total_pages: int


# --- Join access and connection checks (spec sections 12, 13.4) -----------


class JoinAccessDeviceIn(CamelModel):
    device_id: str | None = None
    platform: str | None = None
    app_version: str | None = None


class JoinAccessRequest(CamelModel):
    device: JoinAccessDeviceIn | None = None
    requested_capabilities: list[str] = Field(default_factory=lambda: ["AUDIO", "VIDEO", "CHAT"])


class JoinAccessConfigurationOut(CamelModel):
    region: str | None
    connection_check_required: bool = True


class JoinAccessOut(CamelModel):
    access_grant_id: uuid.UUID
    session_provider: str = "MANAGED_WEBRTC"
    join_token: str
    expires_at: datetime.datetime
    capabilities: list[str]
    waiting_room: bool
    configuration: JoinAccessConfigurationOut


class ConnectionCheckRequest(CamelModel):
    microphone_ok: bool | None = None
    camera_ok: bool | None = None
    network_reachable: bool | None = None


class ConnectionCheckOut(CamelModel):
    result: str


# --- Presence (spec section 13.2) ------------------------------------------


class PresenceConnectionIn(CamelModel):
    device_class: str | None = None
    quality: str | None = None


class PresenceJoinedRequest(CamelModel):
    participant_id: uuid.UUID
    provider_event_id: str | None = None
    external_session_id: str | None = None
    external_participant_id: str | None = None
    occurred_at: datetime.datetime
    connection: PresenceConnectionIn | None = None


class PresenceLeftRequest(CamelModel):
    participant_id: uuid.UUID
    provider_event_id: str | None = None
    occurred_at: datetime.datetime
    termination_reason: str | None = None


# --- Consent (spec section 10.1-10.2) ---------------------------------------


class CaptureConsentRequest(CamelModel):
    consent_type: str
    policy_code: str = Field(min_length=1)
    policy_version: str = Field(min_length=1)
    decision: str
    capture_method: str
    subject_patient_id: uuid.UUID | None = None


class ConsentOut(CamelModel):
    id: uuid.UUID
    consent_type: str
    policy_code: str
    policy_version: str
    decision: str
    capture_method: str
    decided_at: datetime.datetime
    withdrawn_at: datetime.datetime | None


class WithdrawConsentRequest(CamelModel):
    reason: str = Field(min_length=1)


# --- Participants (spec section 10.3-10.5) -----------------------------------


class InviteParticipantRequest(CamelModel):
    participant_type: str
    identity_user_id: uuid.UUID
    subject_reference_id: uuid.UUID
    allowed_capabilities: list[str] = Field(default_factory=list)
    reason: str | None = None


class ParticipantOut(CamelModel):
    id: uuid.UUID
    participant_type: str
    display_name_snapshot: str
    invitation_status: str
    attendance_status: str
    allowed_capabilities: list[str]


class RevokeParticipantRequest(CamelModel):
    reason: str = Field(min_length=1)


# --- Encounter lifecycle (spec section 14) -----------------------------------


class StartConsultationRequest(CamelModel):
    expected_version: int
    identity_confirmed: bool = True
    consent_confirmed: bool = True


class PauseConsultationRequest(CamelModel):
    reason_code: str = Field(min_length=1)
    comments: str | None = None
    expected_version: int


class ResumeConsultationRequest(CamelModel):
    expected_version: int


class FollowUpIn(CamelModel):
    recommended: bool = False
    target_date: datetime.date | None = None
    recommended_service_id: uuid.UUID | None = None


class CompleteConsultationRequest(CamelModel):
    expected_version: int
    disposition: str
    follow_up: FollowUpIn | None = None
    patient_instructions: str | None = None
    prescription_requested: bool = False
    referral_requested: bool = False
    tests_requested: bool = False
    emergency_escalation: bool = False


class ConsultationLifecycleOut(CamelModel):
    id: uuid.UUID
    status: str
    documentation_status: str
    actual_start_at: datetime.datetime | None
    actual_end_at: datetime.datetime | None
    version: int


# --- Clinical notes (spec section 16) -----------------------------------------


class SaveNoteRequest(CamelModel):
    expected_note_version: int
    schema_version: str = "1.0"
    content: dict


class NoteVersionSummaryOut(CamelModel):
    version_number: int
    change_type: str
    author_user_id: uuid.UUID
    content_hash: str
    signed: bool
    amendment_reason_code: str | None
    created_at: datetime.datetime


class NoteOut(CamelModel):
    id: uuid.UUID
    note_type: str
    status: str
    current_version_number: int
    signed_at: datetime.datetime | None
    content: dict | None


class SignNoteRequest(CamelModel):
    note_version: int
    signature_method: str = "REAUTHENTICATED_ELECTRONIC_SIGNATURE"
    attestation: str = Field(min_length=1)
    recent_authentication_reference: str | None = None
    expected_consultation_version: int


class NoteSignatureOut(CamelModel):
    id: uuid.UUID
    note_id: uuid.UUID
    note_version_id: uuid.UUID
    signer_user_id: uuid.UUID
    signature_method: str
    content_hash: str
    signed_at: datetime.datetime


class AmendNoteRequest(CamelModel):
    base_signed_version: int
    amendment_reason_code: str = Field(min_length=1)
    amendment_reason: str = Field(min_length=1)
    content: dict
    signature_method: str = "REAUTHENTICATED_ELECTRONIC_SIGNATURE"
    recent_authentication_reference: str | None = None


class PatientSummaryOut(CamelModel):
    consultation_id: uuid.UUID
    signed_at: datetime.datetime | None
    patient_instructions: str | None
    follow_up: str | None
    diagnoses: list[dict]
    disposition: str | None
    follow_up_recommended: bool
    follow_up_target_date: str | None
    prescription_id: uuid.UUID | None
    referral_id: uuid.UUID | None


# --- Diagnoses (spec section 17.1-17.2) ---------------------------------------


class AddDiagnosisRequest(CamelModel):
    diagnosis_type: str
    coding_system: str | None = None
    coding_system_version: str | None = None
    code: str | None = None
    display: str | None = None
    clinical_text: str | None = None
    rank: int | None = Field(default=None, gt=0)
    patient_visible: bool = True


class DiagnosisOut(CamelModel):
    id: uuid.UUID
    diagnosis_type: str
    coding_system: str | None
    code: str | None
    display: str | None
    clinical_text: str | None
    rank: int | None
    patient_visible: bool
    status: str
    version: int


class UpdateDiagnosisRequest(CamelModel):
    expected_version: int
    diagnosis_type: str | None = None
    code: str | None = None
    display: str | None = None
    clinical_text: str | None = None
    rank: int | None = None
    patient_visible: bool | None = None
    status: str | None = None
    retraction_reason: str | None = None


# --- Observations (spec section 17.3) ------------------------------------------


class AddObservationRequest(CamelModel):
    code_system: str | None = None
    code_system_version: str | None = None
    code: str | None = None
    display: str = Field(min_length=1)
    value_type: str
    numeric_value: float | None = None
    text_value: str | None = None
    boolean_value: bool | None = None
    coded_value: dict | None = None
    unit_code: str | None = None
    source: str
    measured_at: datetime.datetime
    source_reference: uuid.UUID | None = None


class ObservationOut(CamelModel):
    id: uuid.UUID
    code_system: str | None
    code: str | None
    display: str
    value_type: str
    numeric_value: float | None
    text_value: str | None
    boolean_value: bool | None
    coded_value: dict | None
    unit_code: str | None
    source: str
    source_reference: uuid.UUID | None
    measured_at: datetime.datetime


# --- Attachments (spec section 18) --------------------------------------------


class CreateAttachmentUploadRequest(CamelModel):
    attachment_type: str
    file_name: str = Field(min_length=1)
    mime_type: str = Field(min_length=1)
    file_size: int = Field(gt=0)
    visibility: str = Field(alias="intendedVisibility", default="PATIENT_AND_PROVIDER")


class AttachmentUploadOut(CamelModel):
    attachment_id: uuid.UUID
    document_id: uuid.UUID
    upload_url: str
    expires_at: datetime.datetime


class ConfirmAttachmentUploadRequest(CamelModel):
    checksum: str = Field(min_length=1)
    caption: str | None = None
    include_in_medical_record: bool = False


class AttachmentOut(CamelModel):
    id: uuid.UUID
    document_id: uuid.UUID
    attachment_type: str
    visibility: str
    processing_status: str
    caption: str | None
    include_in_medical_record: bool
    uploaded_by_participant_id: uuid.UUID
    created_at: datetime.datetime


# --- Prescription, referral, and emergency orchestration (spec section 19) ---


class MedicationLineIn(CamelModel):
    medication_name: str = Field(min_length=1)
    dosage: str | None = None
    frequency: str | None = None
    duration: str | None = None
    instructions: str | None = None


class PrescriptionRequestIn(CamelModel):
    medication_lines: list[MedicationLineIn] = Field(min_length=1)
    clinical_justification: str | None = None


class PrescriptionRequestOut(CamelModel):
    prescription_id: uuid.UUID
    status: str


class ReferralRequestIn(CamelModel):
    target_speciality: str | None = None
    urgency: str = "ROUTINE"
    reason: str = Field(min_length=1)


class ReferralRequestOut(CamelModel):
    referral_id: uuid.UUID
    status: str


class EmergencyEscalationRequest(CamelModel):
    reason_code: str = Field(min_length=1)
    severity: str = "CRITICAL"
    patient_advised_to_contact_emergency_services: bool = True
    emergency_service_reference: str | None = None
    comments: str | None = None
    patient_location_confirmed: bool = False


class EmergencyEscalationOut(CamelModel):
    incident_id: uuid.UUID
    consultation_id: uuid.UUID
    category: str
    severity: str
    raised_at: datetime.datetime


# --- Recording (spec section 20) ----------------------------------------------


class RecordingOut(CamelModel):
    id: uuid.UUID
    consultation_id: uuid.UUID
    status: str
    started_at: datetime.datetime | None
    stopped_at: datetime.datetime | None


# --- Secure messaging (spec section 15) --------------------------------------


class SendMessageRequest(CamelModel):
    client_message_id: uuid.UUID
    message_type: str = "TEXT"
    text: str | None = None
    attachment_id: uuid.UUID | None = None
    reply_to_message_id: uuid.UUID | None = None


class MessageOut(CamelModel):
    message_id: uuid.UUID
    sequence_number: int
    sender_participant_id: uuid.UUID
    message_type: str
    text: str | None
    attachment_id: uuid.UUID | None
    reply_to_message_id: uuid.UUID | None
    sent_at: datetime.datetime
    tombstoned: bool


class MessageListOut(CamelModel):
    content: list[MessageOut]


# --- Status history --------------------------------------------------------


class StatusHistoryEntryOut(CamelModel):
    id: uuid.UUID
    status_dimension: str
    previous_status: str | None
    new_status: str
    reason_code: str | None
    comments: str | None
    created_at: datetime.datetime


# --- Back office (spec section 21) -----------------------------------------


class SimulateAppointmentConfirmedRequest(CamelModel):
    appointment_id: uuid.UUID


class ConsultationBackOfficeOut(CamelModel):
    id: uuid.UUID
    consultation_number: str
    appointment_id: uuid.UUID
    provider_id: uuid.UUID
    patient_id_masked: str
    status: str
    provisioning_status: str
    documentation_status: str
    delivery_mode: str
    scheduled_start_at: datetime.datetime
    scheduled_end_at: datetime.datetime
    failure_code: str | None
    cancellation_reason_code: str | None


class PagedConsultationsBackOfficeOut(CamelModel):
    content: list[ConsultationBackOfficeOut]
    page: int
    size: int
    total_elements: int
    total_pages: int


class IncidentSummaryOut(CamelModel):
    id: uuid.UUID
    category: str
    severity: str
    status: str
    raised_at: datetime.datetime


class ConsultationOperationalDetailOut(CamelModel):
    id: uuid.UUID
    consultation_number: str
    appointment_id: uuid.UUID
    provider_id: uuid.UUID
    patient_id_masked: str
    status: str
    provisioning_status: str
    documentation_status: str
    consent_state: str
    delivery_mode: str
    scheduled_start_at: datetime.datetime
    scheduled_end_at: datetime.datetime
    actual_start_at: datetime.datetime | None
    actual_end_at: datetime.datetime | None
    failure_code: str | None
    failure_summary: str | None
    cancellation_reason_code: str | None
    emergency_escalation: bool
    status_history: list[StatusHistoryEntryOut]
    incidents: list[IncidentSummaryOut]


class TerminateConsultationRequest(CamelModel):
    reason_code: str = Field(min_length=1)
    comments: str | None = None
    expected_version: int
