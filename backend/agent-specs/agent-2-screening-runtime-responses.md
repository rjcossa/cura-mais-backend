# Agent 2 Specification: Screening Assignment, Patient Sessions and Response Capture

## 1. Mission

Implement the runtime response-capture half of the Health Platform Screening backend module.

This agent owns:

- Assigning a published screening version to a patient.
- Creating patient screening sessions.
- Serving the correct runtime questionnaire.
- Evaluating question and section visibility for navigation only.
- Validating and storing answers.
- Saving drafts.
- Tracking progress.
- Supporting patient, dependant and authorised guardian respondents.
- Managing uploaded answer references.
- Completing and submitting screening responses.
- Enforcing assignment deadlines and attempt limits.
- Integrating with Appointments, Patients, Providers, Documents and Notifications.
- Publishing reliable response lifecycle events.
- Providing a complete immutable response snapshot to Agent 3.

This agent must not author screening templates or evaluate clinical outcomes. It consumes published definitions from Agent 1 and sends completed responses to Agent 3.

---

## 2. Architectural Context

Recommended package root:

```text
com.healthplatform.screening.runtime
```

Recommended structure:

```text
com.healthplatform.screening.runtime
├── api
│   ├── ScreeningAssignmentController
│   ├── PatientScreeningController
│   ├── ScreeningAnswerController
│   ├── ScreeningUploadController
│   ├── ScreeningProgressController
│   └── BackOfficeScreeningRuntimeController
├── application
│   ├── command
│   ├── query
│   ├── dto
│   ├── mapper
│   ├── validator
│   └── service
├── domain
│   ├── model
│   ├── navigation
│   ├── event
│   ├── repository
│   ├── service
│   └── exception
└── infrastructure
    ├── persistence
    ├── definition
    ├── patients
    ├── providers
    ├── appointments
    ├── documents
    ├── notification
    ├── audit
    └── configuration
```

---

## 3. Ownership and Boundaries

### 3.1 Tables owned by this agent

```text
screening_assignments
screening_sessions
screening_session_sections
screening_answers
screening_answer_files
screening_response_snapshots
screening_runtime_status_history
screening_runtime_processed_events
event_outbox
```

### 3.2 Logical references

Store logical references to:

- Published screening version IDs.
- Patient IDs.
- Dependant IDs.
- Respondent user IDs.
- Provider IDs.
- Provider service IDs.
- Appointment IDs.
- Institution IDs.
- Document IDs.
- Evaluation IDs created by Agent 3.

### 3.3 Responsibilities excluded

Do not implement:

- Template authoring.
- Rule authoring.
- Clinical score calculation.
- Triage outcome calculation.
- Emergency clinical decision logic.
- Provider clinical review.
- Appointment cancellation.
- Medical-record persistence.
- Diagnosis.
- Treatment recommendations.

Runtime visibility evaluation is allowed only to determine which questions are shown and which answers are required. It must use the published definition supplied by Agent 1.

---

## 4. Core Domain Concepts

### 4.1 Screening Assignment

A request for a specific patient to complete a specific published screening version.

Assignment sources:

```text
APPOINTMENT
PROVIDER
PATIENT_SELF_SERVICE
HEALTH_CAMPAIGN
FOLLOW_UP
BACK_OFFICE
SYSTEM
```

An assignment contains:

- Patient.
- Optional dependant.
- Published version.
- Source.
- Provider/service context.
- Appointment context.
- Due date.
- Maximum attempts.
- Completion requirement.
- Status.

### 4.2 Screening Session

One attempt to complete an assignment.

A session contains:

- Assignment.
- Respondent.
- Start time.
- Last activity.
- Current section.
- Progress.
- Status.
- Submission time.
- Definition checksum or snapshot reference.
- Locale.

### 4.3 Answer

A typed answer to one question.

Only one current answer per question and session should exist, with answer history optional. The recommended MVP stores current answers and immutable submission snapshots.

### 4.4 Response Snapshot

An immutable copy of all visible answered questions, relevant definition metadata and respondent context at submission time.

Agent 3 evaluates the snapshot rather than querying mutable draft answer rows.

### 4.5 Respondent

The person entering answers.

Respondent types:

```text
PATIENT
GUARDIAN
AUTHORISED_CAREGIVER
PROVIDER_ASSISTED
BACK_OFFICE_ASSISTED
```

The subject remains the patient or dependant even when another person responds.

---

## 5. Status Models

### 5.1 Assignment Status

```text
PENDING
IN_PROGRESS
COMPLETED
EXPIRED
CANCELLED
REPLACED
```

### 5.2 Session Status

```text
CREATED
IN_PROGRESS
READY_TO_SUBMIT
SUBMITTED
ABANDONED
EXPIRED
CANCELLED
```

### 5.3 File Processing Status

```text
PENDING_UPLOAD
UPLOADED
PROCESSING
AVAILABLE
REJECTED
DELETED
```

---

## 6. Assignment Rules

An assignment may be created only when:

- The screening version is published and effective.
- The patient exists and is active.
- The requesting actor is authorised.
- The template is applicable to the provider/service context.
- The patient or guardian can legally complete the screening.
- No equivalent active assignment exists unless duplicates are allowed.
- The due date is valid.
- Attempt count is positive.

Assignment idempotency should use:

```text
source type + source reference + patient + template/version
```

For appointment-based assignments, use the appointment ID as the source reference.

---

## 7. API Conventions

Patient-facing base path:

```http
/api/v1/screenings
```

Internal assignment path:

```http
/api/v1/internal/screenings
```

Protected endpoints require bearer authentication.

All answer writes should support optimistic locking or session versioning.

---

## 8. Assignment APIs

### 8.1 Create Assignment Internally

```http
POST /api/v1/internal/screenings/assignments
```

Request:

```json
{
  "templateVersionId": "50aab17b-e5bf-4ee0-b209-1ed56cf7f16e",
  "patientId": "6851ab9a-2398-44f4-af4d-fca57fa3b50d",
  "dependantId": null,
  "sourceType": "APPOINTMENT",
  "sourceReferenceId": "4ddf2207-2684-47be-a593-d7274a3ac1d6",
  "providerId": "ce7271bb-fea3-41b0-8491-d8fa51825f59",
  "serviceId": "126d2258-ed12-49ec-a5c0-d51220376a6f",
  "required": true,
  "dueAt": "2026-08-03T05:00:00Z",
  "maximumAttempts": 2,
  "completionPolicy": "BEFORE_APPOINTMENT"
}
```

Response:

```json
{
  "success": true,
  "data": {
    "assignmentId": "827ef70e-f62b-49e8-a2fc-c547443bc18b",
    "status": "PENDING",
    "dueAt": "2026-08-03T05:00:00Z"
  }
}
```

### 8.2 List My Assignments

```http
GET /api/v1/screenings/me/assignments
```

Filters:

```text
status=PENDING
sourceType=APPOINTMENT
dueBefore=2026-08-03T05:00:00Z
page=0
size=20
```

### 8.3 Get Assignment

```http
GET /api/v1/screenings/assignments/{assignmentId}
```

Response must include:

- Screening name.
- Purpose.
- Required status.
- Due date.
- Completion estimate.
- Attempt count.
- Appointment or provider context.
- Current session summary.
- Emergency disclaimer.

### 8.4 Cancel Assignment Internally

```http
POST /api/v1/internal/screenings/assignments/{assignmentId}/cancel
```

Cancellation must not delete submitted responses.

### 8.5 Replace Assignment

Used when a template version is replaced before the patient starts.

```http
POST /api/v1/internal/screenings/assignments/{assignmentId}/replace
```

A started or submitted session must remain on its original version.

---

## 9. Session APIs

### 9.1 Start Session

```http
POST /api/v1/screenings/assignments/{assignmentId}/sessions
```

Request:

```json
{
  "respondentType": "PATIENT",
  "locale": "pt-MZ",
  "acceptEmergencyDisclaimer": true
}
```

Response:

```json
{
  "success": true,
  "data": {
    "sessionId": "3bf6b7fc-eb29-4479-b5ca-57f58bd48dc0",
    "status": "IN_PROGRESS",
    "currentSection": {
      "sectionCode": "CURRENT_SYMPTOMS",
      "title": "Sintomas actuais"
    },
    "progressPercentage": 0,
    "expiresAt": "2026-08-03T05:00:00Z"
  }
}
```

Rules:

- Verify respondent authority.
- Verify attempt limit.
- Verify assignment not expired or cancelled.
- Reuse an existing in-progress session unless a new attempt is explicitly allowed.
- Persist the version ID and definition checksum.
- Mark assignment `IN_PROGRESS`.

### 9.2 Resume Session

```http
GET /api/v1/screenings/sessions/{sessionId}
```

Response should include the next visible unanswered question or current section.

### 9.3 Get Runtime Definition

```http
GET /api/v1/screenings/sessions/{sessionId}/form
```

The response should contain only the visible current runtime structure appropriate to the patient’s answers and locale.

It must not expose:

- Rule actions.
- Emergency thresholds.
- Internal score values.
- Hidden clinical metadata.
- Provider-only notes.

### 9.4 Abandon Session

```http
POST /api/v1/screenings/sessions/{sessionId}/abandon
```

Abandonment should not automatically cancel the assignment if another attempt remains.

---

## 10. Answer APIs

### 10.1 Save Single Answer

```http
PUT /api/v1/screenings/sessions/{sessionId}/answers/{questionCode}
```

Request examples:

Boolean:

```json
{
  "answer": true,
  "sessionVersion": 4
}
```

Choice:

```json
{
  "answer": "SEVERE",
  "sessionVersion": 5
}
```

Multiple choice:

```json
{
  "answer": ["HEADACHE", "NAUSEA"],
  "sessionVersion": 6
}
```

Measurement:

```json
{
  "answer": {
    "value": 38.2,
    "unit": "CELSIUS"
  },
  "sessionVersion": 7
}
```

Blood pressure:

```json
{
  "answer": {
    "systolic": 145,
    "diastolic": 95,
    "unit": "MMHG"
  },
  "sessionVersion": 8
}
```

### 10.2 Save Answer Batch

```http
PUT /api/v1/screenings/sessions/{sessionId}/answers
```

Request:

```json
{
  "answers": [
    {
      "questionCode": "CHEST_PAIN",
      "answer": false
    },
    {
      "questionCode": "SYMPTOM_DURATION_DAYS",
      "answer": 2
    }
  ],
  "sessionVersion": 9
}
```

Batch updates must be atomic.

### 10.3 Delete Draft Answer

```http
DELETE /api/v1/screenings/sessions/{sessionId}/answers/{questionCode}
```

Only draft answers in an editable session may be deleted.

### 10.4 Answer Validation

Validate against the immutable published definition:

- Question exists.
- Question is visible.
- Data type matches.
- Required structure exists.
- Value range.
- Option membership.
- Maximum selections.
- Text length.
- Date range.
- Unit.
- File availability.
- Clinically implausible warning policy.

Hard validation errors reject the write.

Warning-level ranges may accept the answer and return warnings:

```json
{
  "success": true,
  "data": {
    "saved": true,
    "warnings": [
      {
        "code": "VALUE_OUTSIDE_EXPECTED_RANGE",
        "message": "Please confirm the temperature entered."
      }
    ],
    "progressPercentage": 55
  }
}
```

### 10.5 Visibility Changes

After every relevant answer change:

1. Re-evaluate visibility.
2. Mark newly hidden answers as excluded from completion and submission.
3. Do not physically delete hidden answers immediately.
4. Exclude hidden answers from the submitted snapshot unless policy requires retention.
5. Return the next visible question.

---

## 11. File Answer APIs

### 11.1 Create Upload Request

```http
POST /api/v1/screenings/sessions/{sessionId}/questions/{questionCode}/files/upload-request
```

Request:

```json
{
  "fileName": "rash-photo.jpg",
  "mimeType": "image/jpeg",
  "fileSize": 845201
}
```

Response:

```json
{
  "success": true,
  "data": {
    "answerFileId": "a00c7f15-6eb8-429d-a260-02a0def1f6ff",
    "documentId": "f5370a30-4823-4b33-ab95-ab3aa7f90250",
    "uploadUrl": "<short-lived-url>",
    "expiresAt": "2026-08-01T10:15:00Z"
  }
}
```

### 11.2 Confirm Upload

```http
POST /api/v1/screenings/sessions/{sessionId}/files/{answerFileId}/confirm
```

Files must pass:

- Ownership validation.
- Size validation.
- MIME validation.
- Malware scanning.
- Image safety processing where applicable.
- Availability confirmation.

A session cannot be submitted while a required file answer is still processing.

---

## 12. Progress APIs

### 12.1 Get Progress

```http
GET /api/v1/screenings/sessions/{sessionId}/progress
```

Response:

```json
{
  "success": true,
  "data": {
    "status": "IN_PROGRESS",
    "progressPercentage": 70,
    "visibleQuestionCount": 20,
    "answeredVisibleQuestionCount": 14,
    "requiredVisibleQuestionCount": 16,
    "answeredRequiredQuestionCount": 12,
    "missingRequiredQuestionCodes": [
      "CURRENT_MEDICATIONS",
      "KNOWN_ALLERGIES"
    ],
    "readyToSubmit": false
  }
}
```

Progress should be calculated from currently visible questions, not all definition questions.

### 12.2 Validate Completion

```http
POST /api/v1/screenings/sessions/{sessionId}/validate
```

This endpoint returns errors and warnings without submitting.

---

## 13. Submission API

### 13.1 Submit Session

```http
POST /api/v1/screenings/sessions/{sessionId}/submit
```

Request:

```json
{
  "confirmAccuracy": true,
  "confirmNoEmergencyReliance": true,
  "sessionVersion": 15
}
```

Submission validation:

- Session is editable.
- Assignment is active.
- Required visible questions are answered.
- Required files are available.
- Respondent authority remains valid.
- Confirmation declarations are accepted.
- Version checksum matches the stored definition.
- No unresolved hard validation error exists.

Submission transaction:

```text
Lock session
→ Re-evaluate visibility
→ Validate completion
→ Build immutable response snapshot
→ Mark session SUBMITTED
→ Mark assignment COMPLETED when completion policy is satisfied
→ Create status history
→ Create audit event
→ Create outbox event
```

Response:

```json
{
  "success": true,
  "data": {
    "sessionId": "3bf6b7fc-eb29-4479-b5ca-57f58bd48dc0",
    "responseSnapshotId": "14a2f379-1d21-4df7-94ab-0c2db18857bd",
    "status": "SUBMITTED",
    "evaluationStatus": "PENDING"
  }
}
```

The response must not return a clinical result before Agent 3 evaluates it.

---

## 14. Appointment Integration

Appointments may query:

```text
getAssignmentByAppointment(appointmentId)
isRequiredScreeningCompleted(appointmentId, patientId)
getScreeningCompletionStatus(appointmentId)
```

Appointments may command:

```text
createAppointmentScreeningAssignment(...)
cancelAppointmentScreeningAssignment(...)
```

When an assignment is completed, publish:

```text
ScreeningAssignmentCompleted
```

The Appointments module decides whether booking, confirmation, check-in or consultation may proceed. Agent 2 only reports completion state.

---

## 15. Provider Integration

Providers or consultation services may create assignments for:

- Pre-consultation intake.
- Follow-up assessment.
- Nutrition assessment.
- Health monitoring.

The provider may not read answers through Agent 2 public APIs unless Agent 3 exposes an authorised reviewed result or provider-review interface.

Agent 2 may expose an internal response snapshot only to Agent 3 and authorised medical-record workflows.

---

## 16. Patient and Guardian Integration

Required interfaces:

```text
getPatient(patientId)
isPatientActive(patientId)
canUserRespondForPatient(userId, patientId)
canUserRespondForDependant(userId, dependantId)
getPatientDateOfBirth(patientId)
getPatientGenderForClinicalRules(patientId)
```

Only minimum patient attributes required for visibility or validation should be retrieved.

Do not duplicate a broad patient profile in screening tables.

---

## 17. Notification Integration

Request notifications for:

- Screening assigned.
- Screening due soon.
- Screening overdue.
- Screening started but incomplete.
- Screening completed.
- Assignment cancelled or replaced.

Notifications must not contain answers, symptoms or outcomes.

---

## 18. PostgreSQL Schema

### 18.1 Assignments

```sql
CREATE TABLE screening_assignments (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    template_version_id UUID NOT NULL,
    patient_id UUID NOT NULL,
    dependant_id UUID,
    source_type VARCHAR(40) NOT NULL,
    source_reference_id UUID,
    provider_id UUID,
    service_id UUID,
    institution_id UUID,
    required BOOLEAN NOT NULL DEFAULT TRUE,
    completion_policy VARCHAR(50) NOT NULL,
    status VARCHAR(30) NOT NULL DEFAULT 'PENDING',
    due_at TIMESTAMPTZ,
    maximum_attempts INTEGER NOT NULL DEFAULT 1,
    attempts_started INTEGER NOT NULL DEFAULT 0,
    completed_session_id UUID,
    created_by UUID NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    cancelled_at TIMESTAMPTZ,
    version BIGINT NOT NULL DEFAULT 0,
    CONSTRAINT screening_assignment_source_check CHECK (
        source_type IN (
            'APPOINTMENT',
            'PROVIDER',
            'PATIENT_SELF_SERVICE',
            'HEALTH_CAMPAIGN',
            'FOLLOW_UP',
            'BACK_OFFICE',
            'SYSTEM'
        )
    ),
    CONSTRAINT screening_assignment_completion_policy_check CHECK (
        completion_policy IN (
            'BEFORE_BOOKING',
            'BEFORE_CONFIRMATION',
            'BEFORE_APPOINTMENT',
            'BEFORE_CONSULTATION',
            'OPTIONAL'
        )
    ),
    CONSTRAINT screening_assignment_status_check CHECK (
        status IN ('PENDING', 'IN_PROGRESS', 'COMPLETED', 'EXPIRED', 'CANCELLED', 'REPLACED')
    ),
    CONSTRAINT screening_assignment_attempts_check CHECK (
        maximum_attempts > 0
        AND attempts_started >= 0
        AND attempts_started <= maximum_attempts
    )
);

CREATE INDEX ix_screening_assignments_patient
    ON screening_assignments(patient_id, status, due_at);

CREATE INDEX ix_screening_assignments_source
    ON screening_assignments(source_type, source_reference_id);

CREATE UNIQUE INDEX ux_screening_assignment_source
    ON screening_assignments(
        source_type,
        source_reference_id,
        patient_id,
        template_version_id
    )
    WHERE source_reference_id IS NOT NULL
      AND status IN ('PENDING', 'IN_PROGRESS', 'COMPLETED');
```

### 18.2 Sessions

```sql
CREATE TABLE screening_sessions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    assignment_id UUID NOT NULL REFERENCES screening_assignments(id),
    attempt_number INTEGER NOT NULL,
    respondent_user_id UUID NOT NULL,
    respondent_type VARCHAR(40) NOT NULL,
    locale VARCHAR(20) NOT NULL,
    status VARCHAR(30) NOT NULL DEFAULT 'CREATED',
    current_section_code VARCHAR(120),
    progress_percentage INTEGER NOT NULL DEFAULT 0,
    definition_checksum VARCHAR(255) NOT NULL,
    started_at TIMESTAMPTZ,
    last_activity_at TIMESTAMPTZ,
    ready_at TIMESTAMPTZ,
    submitted_at TIMESTAMPTZ,
    expires_at TIMESTAMPTZ,
    abandoned_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    version BIGINT NOT NULL DEFAULT 0,
    CONSTRAINT screening_session_respondent_check CHECK (
        respondent_type IN (
            'PATIENT',
            'GUARDIAN',
            'AUTHORISED_CAREGIVER',
            'PROVIDER_ASSISTED',
            'BACK_OFFICE_ASSISTED'
        )
    ),
    CONSTRAINT screening_session_status_check CHECK (
        status IN (
            'CREATED',
            'IN_PROGRESS',
            'READY_TO_SUBMIT',
            'SUBMITTED',
            'ABANDONED',
            'EXPIRED',
            'CANCELLED'
        )
    ),
    CONSTRAINT screening_session_progress_check CHECK (
        progress_percentage BETWEEN 0 AND 100
    ),
    CONSTRAINT ux_screening_session_attempt UNIQUE(assignment_id, attempt_number)
);

CREATE INDEX ix_screening_sessions_assignment
    ON screening_sessions(assignment_id, status);
```

### 18.3 Section Runtime State

```sql
CREATE TABLE screening_session_sections (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    session_id UUID NOT NULL REFERENCES screening_sessions(id),
    section_code VARCHAR(120) NOT NULL,
    visible BOOLEAN NOT NULL DEFAULT TRUE,
    completed BOOLEAN NOT NULL DEFAULT FALSE,
    first_viewed_at TIMESTAMPTZ,
    completed_at TIMESTAMPTZ,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT ux_screening_session_section UNIQUE(session_id, section_code)
);
```

### 18.4 Answers

```sql
CREATE TABLE screening_answers (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    session_id UUID NOT NULL REFERENCES screening_sessions(id),
    question_code VARCHAR(120) NOT NULL,
    question_type VARCHAR(50) NOT NULL,
    answer_value JSONB NOT NULL,
    visible_at_last_evaluation BOOLEAN NOT NULL DEFAULT TRUE,
    excluded_from_submission BOOLEAN NOT NULL DEFAULT FALSE,
    validation_warnings JSONB NOT NULL DEFAULT '[]'::jsonb,
    answered_by_user_id UUID NOT NULL,
    answered_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    version BIGINT NOT NULL DEFAULT 0,
    CONSTRAINT ux_screening_answer_question UNIQUE(session_id, question_code)
);

CREATE INDEX ix_screening_answers_session
    ON screening_answers(session_id);
```

### 18.5 Answer Files

```sql
CREATE TABLE screening_answer_files (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    session_id UUID NOT NULL REFERENCES screening_sessions(id),
    question_code VARCHAR(120) NOT NULL,
    document_id UUID NOT NULL,
    file_name VARCHAR(255) NOT NULL,
    mime_type VARCHAR(120) NOT NULL,
    file_size BIGINT NOT NULL,
    processing_status VARCHAR(30) NOT NULL DEFAULT 'PENDING_UPLOAD',
    current BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    deleted_at TIMESTAMPTZ,
    CONSTRAINT screening_answer_file_status_check CHECK (
        processing_status IN (
            'PENDING_UPLOAD',
            'UPLOADED',
            'PROCESSING',
            'AVAILABLE',
            'REJECTED',
            'DELETED'
        )
    )
);

CREATE INDEX ix_screening_answer_files
    ON screening_answer_files(session_id, question_code, current);
```

### 18.6 Response Snapshots

```sql
CREATE TABLE screening_response_snapshots (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    session_id UUID NOT NULL UNIQUE REFERENCES screening_sessions(id),
    assignment_id UUID NOT NULL REFERENCES screening_assignments(id),
    template_version_id UUID NOT NULL,
    patient_id UUID NOT NULL,
    dependant_id UUID,
    provider_id UUID,
    service_id UUID,
    appointment_id UUID,
    respondent_user_id UUID NOT NULL,
    respondent_type VARCHAR(40) NOT NULL,
    locale VARCHAR(20) NOT NULL,
    definition_checksum VARCHAR(255) NOT NULL,
    snapshot_payload JSONB NOT NULL,
    submitted_at TIMESTAMPTZ NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX ix_screening_snapshots_patient
    ON screening_response_snapshots(patient_id, submitted_at);

CREATE INDEX ix_screening_snapshots_appointment
    ON screening_response_snapshots(appointment_id)
    WHERE appointment_id IS NOT NULL;
```

### 18.7 Status History

```sql
CREATE TABLE screening_runtime_status_history (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    entity_type VARCHAR(30) NOT NULL,
    entity_id UUID NOT NULL,
    previous_status VARCHAR(30),
    new_status VARCHAR(30) NOT NULL,
    changed_by UUID,
    reason_code VARCHAR(100),
    comments TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT screening_runtime_entity_type_check CHECK (
        entity_type IN ('ASSIGNMENT', 'SESSION')
    )
);

CREATE INDEX ix_screening_runtime_status_history
    ON screening_runtime_status_history(entity_type, entity_id, created_at);
```

---

## 19. Response Snapshot Contract

The immutable snapshot payload must contain:

```json
{
  "template": {
    "templateId": "uuid",
    "versionId": "uuid",
    "versionNumber": 3,
    "templateCode": "GENERAL_PRE_CONSULTATION"
  },
  "subject": {
    "patientId": "uuid",
    "dependantId": null
  },
  "context": {
    "providerId": "uuid",
    "serviceId": "uuid",
    "appointmentId": "uuid"
  },
  "respondent": {
    "userId": "uuid",
    "type": "PATIENT"
  },
  "answers": [
    {
      "questionCode": "CHEST_PAIN",
      "questionType": "YES_NO",
      "answer": true,
      "visible": true,
      "answeredAt": "2026-08-01T10:00:00Z"
    }
  ],
  "submittedAt": "2026-08-01T10:05:00Z"
}
```

Do not include:

- Passwords.
- Access tokens.
- Rule actions.
- Hidden internal scoring metadata.
- Irrelevant patient-profile fields.

---

## 20. Internal Interfaces

### 20.1 Runtime Query Service

```text
getAssignment(assignmentId)
getAssignmentByAppointment(appointmentId)
getSession(sessionId)
getSessionProgress(sessionId)
isAssignmentCompleted(assignmentId)
isRequiredScreeningCompleted(appointmentId, patientId)
getResponseSnapshot(snapshotId)
```

### 20.2 Runtime Command Service

```text
createAssignment(...)
startSession(...)
saveAnswer(...)
saveAnswerBatch(...)
requestAnswerFileUpload(...)
submitSession(...)
cancelAssignment(...)
expireAssignment(...)
```

### 20.3 Definition Interface to Agent 1

```text
getPublishedDefinition(versionId)
validatePublishedVersion(versionId)
evaluateVisibility(versionId, answers, patientContext)
getDefinitionChecksum(versionId)
validateAnswer(versionId, questionCode, answer)
```

Agent 2 must not query Agent 1 tables directly.

### 20.4 Evaluation Interface to Agent 3

Agent 2 publishes:

```text
ScreeningResponseSubmitted
```

Agent 3 queries:

```text
getResponseSnapshot(snapshotId)
```

---

## 21. Domain Events

Publish:

```text
ScreeningAssignmentCreated
ScreeningAssignmentStarted
ScreeningAssignmentCompleted
ScreeningAssignmentExpired
ScreeningAssignmentCancelled
ScreeningAssignmentReplaced
ScreeningSessionStarted
ScreeningAnswerSaved
ScreeningProgressChanged
ScreeningResponseSubmitted
ScreeningSessionAbandoned
ScreeningFileUploaded
ScreeningFileRejected
```

Do not publish answer values on a general event bus. `ScreeningResponseSubmitted` should carry the snapshot ID, patient ID, version ID and context IDs, not the full answers.

---

## 22. Security and Access Control

Patient permissions:

```text
SCREENING_ASSIGNMENT_READ_SELF
SCREENING_SESSION_START_SELF
SCREENING_SESSION_READ_SELF
SCREENING_ANSWER_WRITE_SELF
SCREENING_FILE_UPLOAD_SELF
SCREENING_SESSION_SUBMIT_SELF
```

Provider/internal permissions:

```text
SCREENING_ASSIGNMENT_CREATE
SCREENING_ASSIGNMENT_CANCEL
SCREENING_RESPONSE_SNAPSHOT_READ_CLINICAL
```

Rules:

- A patient may only access their own assignment.
- A guardian must be authorised for the dependant.
- Provider-assisted completion requires explicit permission and audit.
- Submitted answers are immutable.
- Draft answers are confidential health information.
- Back-office access must be minimum necessary.
- All answer reads by staff must be audited.
- Public APIs must never expose assignments or responses.

---

## 23. Error Codes

```text
SCREENING_ASSIGNMENT_NOT_FOUND
SCREENING_ASSIGNMENT_ALREADY_EXISTS
SCREENING_ASSIGNMENT_NOT_ACTIVE
SCREENING_ASSIGNMENT_EXPIRED
SCREENING_ASSIGNMENT_ATTEMPT_LIMIT_REACHED
SCREENING_ASSIGNMENT_VERSION_NOT_PUBLISHED
SCREENING_RESPONDENT_NOT_AUTHORISED
SCREENING_SESSION_NOT_FOUND
SCREENING_SESSION_NOT_EDITABLE
SCREENING_SESSION_ALREADY_SUBMITTED
SCREENING_SESSION_VERSION_CONFLICT
SCREENING_QUESTION_NOT_VISIBLE
SCREENING_QUESTION_NOT_FOUND
SCREENING_ANSWER_INVALID
SCREENING_REQUIRED_ANSWER_MISSING
SCREENING_FILE_NOT_AVAILABLE
SCREENING_FILE_REJECTED
SCREENING_DEFINITION_CHECKSUM_MISMATCH
SCREENING_SUBMISSION_NOT_READY
SCREENING_CONFIRMATION_REQUIRED
SCREENING_DUPLICATE_SOURCE_ASSIGNMENT
```

---

## 24. Transaction Boundaries

### 24.1 Create assignment

```text
Validate definition and patient
→ Create assignment
→ Create status history
→ Create audit event
→ Create outbox event
```

### 24.2 Start session

```text
Lock assignment
→ Validate attempt policy
→ Increment attempts
→ Create session
→ Initialise section runtime state
→ Update assignment
→ Create history
→ Create outbox event
```

### 24.3 Save answers

```text
Lock session
→ Validate visibility and type
→ Upsert answers
→ Re-evaluate visibility
→ Recalculate progress
→ Update section state
→ Increment session version
→ Create audit event
```

### 24.4 Submit

```text
Lock session and assignment
→ Re-evaluate definition
→ Validate required visible answers
→ Verify files
→ Build immutable snapshot
→ Mark session submitted
→ Mark assignment completed
→ Create history
→ Create audit event
→ Create outbox event
```

---

## 25. Unit Test Requirements

### 25.1 Assignment tests

**Create appointment assignment**

Verify published version, patient and context validation.

**Duplicate appointment assignment**

Verify idempotent return or duplicate error.

**Unpublished version**

Verify rejection.

**Invalid patient**

Verify no assignment is created.

**Due date before creation**

Verify rejection.

### 25.2 Session tests

**Start first session**

Verify assignment becomes in progress and attempt count increments.

**Resume existing session**

Verify no duplicate attempt.

**Attempt limit exceeded**

Verify rejection.

**Unauthorised guardian**

Verify access denied.

**Expired assignment**

Verify session cannot start.

### 25.3 Answer validation tests

**Valid yes/no answer**

Verify persistence and progress update.

**Invalid type**

Verify `SCREENING_ANSWER_INVALID`.

**Unknown option**

Verify rejection.

**Out-of-range number**

Verify hard error or warning based on definition.

**Hidden question answer**

Verify rejection.

**Batch atomicity**

If one answer is invalid, no answer in the batch is changed.

**Optimistic conflict**

Verify stale session version is rejected.

### 25.4 Visibility tests

**Follow-up question becomes visible**

Verify next runtime form includes it.

**Question becomes hidden after answer change**

Verify it is excluded from completion.

**Hidden required question**

Verify it does not block submission.

**Cycle cannot occur**

Agent 2 should still fail safely if it receives an invalid published definition.

### 25.5 File tests

**Valid file upload request**

Verify Documents module is called.

**Disallowed MIME**

Verify rejection.

**Required file processing**

Verify submission is blocked.

**Malware-rejected file**

Verify answer cannot complete.

### 25.6 Progress tests

**Progress based on visible questions**

Verify hidden questions are excluded.

**Completion transition**

Verify session becomes ready when all required visible answers exist.

**Answer deletion**

Verify progress decreases correctly.

### 25.7 Submission tests

**Successful submission**

Verify immutable snapshot, assignment completion and event.

**Missing required answer**

Verify rejection.

**Declaration not accepted**

Verify rejection.

**Definition checksum mismatch**

Verify safe failure and no submission.

**Duplicate submit**

Verify idempotent response and no duplicate snapshot.

**Submitted answer mutation**

Verify all answer mutation APIs reject.

### 25.8 Appointment integration tests

**Completion status by appointment**

Verify correct assignment is returned.

**Assignment cancelled after appointment cancellation**

Verify session handling policy.

**Appointment rescheduled**

Verify assignment remains attached unless due date must change.

### 25.9 Expiry tests

Using a fixed clock:

- Assignment expires at due date.
- In-progress session expires according to policy.
- Submitted session does not expire.
- Reminder events are not duplicated.

### 25.10 Event privacy tests

Verify events do not contain answers or symptom values.

### 25.11 Transaction tests

**Snapshot write failure**

Verify session remains editable and assignment not completed.

**Outbox failure**

Verify submission rolls back.

**Delivery failure after commit**

Verify snapshot remains and event retries.

---

## 26. Integration Test Requirements

Use Testcontainers PostgreSQL.

Cover:

- Assignment uniqueness.
- Session attempt uniqueness.
- Optimistic locking.
- Answer upsert.
- Batch rollback.
- Snapshot immutability.
- File-processing event handling.
- Appointment assignment contract.
- Definition adapter contract.
- Patient/guardian authorisation contract.
- Outbox persistence.
- Expiry jobs.
- Concurrent answer writes.
- Submitted-session immutability.

---

## 27. Acceptance Criteria

Agent 2 is complete when:

1. Published screening versions can be assigned.
2. Assignments are idempotent.
3. Patients and guardians can start authorised sessions.
4. Runtime forms respect conditional visibility.
5. Answers are strongly typed and validated.
6. Draft progress is saved.
7. File answers integrate with the Documents module.
8. Required visible answers determine completion.
9. Submitted responses become immutable snapshots.
10. Agent 3 receives a response-submitted event without sensitive answer payloads.
11. Appointments can query screening completion.
12. All health data access is permission-controlled and audited.
13. Unit tests cover all major branches.
14. Integration tests validate transactions and concurrency.
15. No clinical outcome is calculated by Agent 2.

---

## 28. Deliverables

Produce:

```text
runtime APIs and OpenAPI definitions
database migrations
definition adapter
patient and appointment adapters
Documents integration
unit tests
integration tests
sample assignment flow
README
```

Do not implement Agent 1 authoring or Agent 3 clinical evaluation.
