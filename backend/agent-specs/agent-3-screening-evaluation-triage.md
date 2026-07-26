# Agent 3 Specification: Screening Evaluation, Triage, Safety and Provider Review

## 1. Mission

Implement the clinical evaluation and triage half of the Health Platform Screening backend module.

This agent consumes immutable submitted screening response snapshots from Agent 2 and evaluation definitions from Agent 1. It produces explainable, auditable and policy-controlled outcomes.

This agent owns:

- Evaluation orchestration.
- Declarative rule execution.
- Score calculation.
- Priority and triage classification.
- Emergency and urgent safety flags.
- Patient-facing safety messages.
- Booking eligibility outcomes.
- Provider-review requirements.
- Provider review queues.
- Provider review decisions and overrides.
- Emergency acknowledgement records.
- Appointment and consultation integration.
- Result publication to authorised users.
- Evaluation history.
- Re-evaluation when explicitly required.
- Reliable domain events.
- Unit and integration test coverage.

This agent must never present an automated screening result as a confirmed diagnosis. It must not prescribe treatment or medication.

---

## 2. Architectural Context

Recommended package root:

```text
com.healthplatform.screening.evaluation
```

Recommended structure:

```text
com.healthplatform.screening.evaluation
├── api
│   ├── ScreeningResultController
│   ├── ProviderScreeningReviewController
│   ├── EmergencyAcknowledgementController
│   ├── BackOfficeScreeningEvaluationController
│   └── ScreeningEvaluationReferenceController
├── application
│   ├── command
│   ├── query
│   ├── dto
│   ├── mapper
│   ├── validator
│   └── service
├── domain
│   ├── model
│   ├── engine
│   ├── policy
│   ├── event
│   ├── repository
│   ├── service
│   └── exception
└── infrastructure
    ├── persistence
    ├── definition
    ├── runtime
    ├── appointments
    ├── providers
    ├── patients
    ├── consultation
    ├── notification
    ├── emergency
    ├── audit
    └── configuration
```

---

## 3. Ownership and Boundaries

### 3.1 Tables owned by this agent

```text
screening_evaluations
screening_score_results
screening_rule_matches
screening_outcomes
screening_flags
screening_recommendations
screening_provider_reviews
screening_provider_review_history
screening_emergency_acknowledgements
screening_evaluation_status_history
screening_evaluation_processed_events
event_outbox
```

### 3.2 Logical references

Store logical references to:

- Response snapshot ID.
- Screening version ID.
- Patient ID.
- Provider ID.
- Service ID.
- Appointment ID.
- Consultation ID.
- Rule and scoring codes.
- Reviewer user ID.
- Notification references.

### 3.3 Responsibilities excluded

Do not implement:

- Template authoring.
- Patient draft answers.
- Assignment or session management.
- Appointment booking persistence.
- Medical records.
- Diagnosis confirmation.
- Treatment plans.
- Prescriptions.
- Emergency-service dispatch unless a separate explicitly integrated service is available and legally approved.

---

## 4. Clinical Safety Principles

The implementation must follow these mandatory principles:

1. Screening outcomes are decision-support and prioritisation outputs, not diagnoses.
2. Rule execution must be deterministic and explainable.
3. No arbitrary scripting or remote code execution is permitted.
4. Emergency rules must take precedence over lower-priority rules.
5. The system must fail safely when evaluation cannot complete.
6. A failed evaluation must not be treated as low risk.
7. Patient-facing emergency guidance must be immediately available.
8. Automated outputs must be clearly labelled as screening results.
9. Provider overrides must retain the automated result and reason.
10. All clinical-content access must be audited.
11. The platform must state that it is not an emergency service.
12. Emergency guidance must be configurable for the operating country and service area.
13. Agent 3 must not generate free-form AI medical advice in the MVP.

---

## 5. Core Domain Concepts

### 5.1 Evaluation

One execution of a published definition against one immutable response snapshot.

Evaluation statuses:

```text
PENDING
PROCESSING
COMPLETED
FAILED
REQUIRES_MANUAL_REVIEW
SUPERSEDED
```

A response snapshot should normally have one current evaluation. Re-evaluation creates a new record and supersedes the prior result.

### 5.2 Score Result

A calculated numeric score for one dimension.

It must store:

- Dimension code.
- Raw score.
- Normalised score where applicable.
- Contribution details.
- Calculation version.

### 5.3 Rule Match

An explainable record showing:

- Rule code.
- Rule category.
- Whether it matched.
- Which conditions matched.
- Which actions were applied.
- Evaluation order.

### 5.4 Outcome

The overall classification produced by evaluation.

Initial priority values:

```text
EMERGENCY
URGENT
PRIORITY
STANDARD
LOW
UNDETERMINED
```

Outcome types:

```text
TRIAGE_PRIORITY
BOOKING_ELIGIBILITY
PROVIDER_REVIEW
PATIENT_GUIDANCE
FOLLOW_UP_REQUIREMENT
```

### 5.5 Flag

A structured clinical or operational warning.

Examples:

```text
POSSIBLE_EMERGENCY
URGENT_PROVIDER_REVIEW
INCOMPLETE_CLINICAL_CONTEXT
CONFLICTING_ANSWERS
BOOKING_BLOCKED
SCREENING_EXPIRED
```

### 5.6 Recommendation

A controlled, predefined recommendation.

Examples:

- Seek emergency medical assistance now.
- Contact a healthcare professional urgently.
- Proceed to standard consultation.
- Complete an additional questionnaire.
- Provider review is required before confirmation.

Recommendations must use approved templates, not unrestricted generated text.

### 5.7 Provider Review

A clinician’s review of the screening result.

Review decisions:

```text
ACCEPT_AUTOMATED_OUTCOME
UPGRADE_PRIORITY
DOWNGRADE_PRIORITY
REQUEST_MORE_INFORMATION
ALLOW_BOOKING
BLOCK_BOOKING
MARK_NOT_CLINICALLY_APPLICABLE
REFER_TO_EMERGENCY_GUIDANCE
```

---

## 6. Evaluation Trigger and Idempotency

Agent 3 consumes:

```text
ScreeningResponseSubmitted
```

Expected event:

```json
{
  "eventId": "5ed4d870-e84a-4707-9074-38eb346af090",
  "eventType": "ScreeningResponseSubmitted",
  "payload": {
    "responseSnapshotId": "14a2f379-1d21-4df7-94ab-0c2db18857bd",
    "templateVersionId": "50aab17b-e5bf-4ee0-b209-1ed56cf7f16e",
    "patientId": "6851ab9a-2398-44f4-af4d-fca57fa3b50d",
    "providerId": "ce7271bb-fea3-41b0-8491-d8fa51825f59",
    "serviceId": "126d2258-ed12-49ec-a5c0-d51220376a6f",
    "appointmentId": "4ddf2207-2684-47be-a593-d7274a3ac1d6"
  }
}
```

Processing must be idempotent by event ID and response snapshot ID.

---

## 7. Evaluation Pipeline

```text
Receive event
→ Verify event idempotency
→ Load immutable response snapshot from Agent 2
→ Load published definition and rules from Agent 1
→ Verify definition checksum/version
→ Validate response structural integrity
→ Calculate scoring dimensions
→ Evaluate rules by descending priority
→ Apply stop-processing policy
→ Resolve outcome precedence
→ Create flags and recommendations
→ Determine booking eligibility
→ Determine provider-review requirement
→ Persist full explainability records
→ Create audit event
→ Publish result events
```

### 7.1 Fail-safe rules

When:

- Definition cannot be loaded.
- Checksum differs.
- Required evaluation metadata is absent.
- Rule execution fails.
- An unsupported action exists.
- Data is structurally inconsistent.

Then:

```text
evaluation status = FAILED or REQUIRES_MANUAL_REVIEW
priority = UNDETERMINED
booking eligibility = REVIEW_REQUIRED or BLOCKED according to policy
```

Never default to standard or low risk.

---

## 8. Outcome Precedence

Recommended precedence:

```text
EMERGENCY
URGENT
PRIORITY
STANDARD
LOW
UNDETERMINED
```

A lower-priority rule must not reduce an emergency outcome.

Booking eligibility precedence:

```text
BLOCKED
REVIEW_REQUIRED
ALLOWED
UNDETERMINED
```

When conflicting actions occur, the most restrictive applicable action wins unless a later authorised provider review overrides it.

---

## 9. Patient Result APIs

### 9.1 Get Screening Result

```http
GET /api/v1/screenings/results/by-session/{sessionId}
```

or:

```http
GET /api/v1/screenings/results/{evaluationId}
```

Patient response example:

```json
{
  "success": true,
  "data": {
    "evaluationId": "80c5e4ea-1093-44ad-98f1-b5462dbf7f5e",
    "status": "COMPLETED",
    "screeningResult": {
      "priority": "URGENT",
      "label": "Urgent review recommended",
      "isDiagnosis": false
    },
    "guidance": [
      {
        "code": "CONTACT_PROVIDER_URGENTLY",
        "message": "Please contact a healthcare professional urgently."
      }
    ],
    "bookingEligibility": "REVIEW_REQUIRED",
    "providerReviewRequired": true,
    "emergencyAcknowledgementRequired": false,
    "evaluatedAt": "2026-08-01T10:05:03Z"
  }
}
```

Patient-facing results must not expose:

- Internal score thresholds.
- Rule expressions.
- Reviewer internal notes.
- Unsupported medical interpretations.
- Diagnostic labels.

### 9.2 Emergency Result

Example:

```json
{
  "success": true,
  "data": {
    "evaluationId": "80c5e4ea-1093-44ad-98f1-b5462dbf7f5e",
    "status": "COMPLETED",
    "screeningResult": {
      "priority": "EMERGENCY",
      "label": "Possible medical emergency",
      "isDiagnosis": false
    },
    "guidance": [
      {
        "code": "SEEK_EMERGENCY_HELP",
        "message": "Your answers may indicate an emergency. Seek immediate medical assistance or contact local emergency services."
      }
    ],
    "bookingEligibility": "BLOCKED",
    "emergencyAcknowledgementRequired": true
  }
}
```

---

## 10. Emergency Acknowledgement API

```http
POST /api/v1/screenings/results/{evaluationId}/emergency-acknowledgements
```

Request:

```json
{
  "acknowledged": true,
  "selectedAction": "SEEK_EMERGENCY_HELP",
  "displayedEmergencyContactCode": "MZ_EMERGENCY_DEFAULT"
}
```

Rules:

- Only the patient or authorised respondent may acknowledge.
- The exact guidance version displayed must be stored.
- Acknowledgement does not mean the emergency is resolved.
- Booking remains blocked when the evaluation requires it.
- Notification/escalation policies run independently of acknowledgement.

---

## 11. Provider Review APIs

### 11.1 List Review Queue

```http
GET /api/v1/providers/me/screening-reviews
```

Filters:

```text
status=PENDING
priority=URGENT
appointmentId=<uuid>
dueBefore=2026-08-03T05:00:00Z
page=0
size=20
```

Queue summaries must minimise patient data.

### 11.2 Get Review Detail

```http
GET /api/v1/providers/me/screening-reviews/{reviewId}
```

The authorised provider may receive:

- Patient identity summary.
- Screening purpose.
- Relevant answers.
- Score results.
- Matched rules.
- Flags.
- Automated outcome.
- Appointment context.
- Previous review decisions.

The provider must not receive unrelated patient data.

### 11.3 Start Review

```http
POST /api/v1/providers/me/screening-reviews/{reviewId}/start
```

### 11.4 Complete Review

```http
POST /api/v1/providers/me/screening-reviews/{reviewId}/complete
```

Request:

```json
{
  "decision": "ALLOW_BOOKING",
  "finalPriority": "PRIORITY",
  "comments": "Patient may proceed with an expedited consultation.",
  "patientMessageCode": "EXPEDITED_CONSULTATION_RECOMMENDED"
}
```

Rules:

- Reviewer must be authorised for the provider/service context.
- Comments are mandatory for overrides.
- Downgrading an emergency result should require elevated clinical permission and possibly second review.
- Automated outcome remains immutable.
- Final clinical-review outcome is stored separately.
- Review completion publishes downstream events.

### 11.5 Request More Information

```http
POST /api/v1/providers/me/screening-reviews/{reviewId}/request-information
```

This may trigger a new assignment through Agent 2 using an approved follow-up template.

---

## 12. Back-Office APIs

### 12.1 Search Evaluations

```http
GET /api/v1/back-office/screening-evaluations
```

Filters:

```text
status=FAILED
priority=EMERGENCY
providerReviewRequired=true
providerId=<uuid>
patientId=<uuid>
dateFrom=2026-08-01
dateTo=2026-08-31
page=0
size=20
```

### 12.2 Retry Failed Evaluation

```http
POST /api/v1/back-office/screening-evaluations/{evaluationId}/retry
```

Re-evaluation must create a new evaluation record or a new attempt record. It must not silently overwrite a previous failed or completed evaluation.

### 12.3 Administrative Escalation

```http
POST /api/v1/back-office/screening-evaluations/{evaluationId}/escalate
```

Administrative users must not make clinical decisions unless they hold an authorised clinical role.

---

## 13. Appointment Integration

Agent 3 exposes:

```text
getScreeningDecisionForAppointment(appointmentId)
isBookingAllowed(appointmentId or screening context)
isProviderReviewComplete(appointmentId)
getScreeningPriority(appointmentId)
```

Publish events:

```text
ScreeningBookingAllowed
ScreeningBookingBlocked
ScreeningProviderReviewRequired
ScreeningProviderReviewCompleted
ScreeningEmergencyDetected
```

Appointments decides how to transition its own records.

Possible policy:

- `ALLOWED`: booking or confirmation may proceed.
- `REVIEW_REQUIRED`: appointment remains pending confirmation.
- `BLOCKED`: booking or confirmation is blocked and patient guidance is shown.
- Emergency result: appointment may be blocked or diverted according to approved policy.

Agent 3 must not directly update appointment tables.

---

## 14. Consultation Integration

Consultation may query:

```text
getEvaluationSummaryForConsultation(appointmentId)
getProviderReviewedScreening(appointmentId)
```

Consultation receives:

- Priority.
- Flags.
- Relevant responses.
- Provider-review result.
- Safety acknowledgements.

Clinical notes and diagnosis remain owned by the Consultation or Medical Records module.

---

## 15. Notification and Emergency Integration

Notifications may be requested for:

- Emergency result shown to patient.
- Urgent provider review.
- Provider review overdue.
- Evaluation failure requiring operations.
- Follow-up questionnaire required.
- Provider-review completion.

No SMS or email should include detailed symptom answers.

An optional Emergency Guidance service may provide country-specific contact information:

```text
getEmergencyGuidance(countryCode, location, language)
```

Agent 3 must not claim that emergency services were contacted unless an actual integrated dispatch action succeeded and was legally enabled.

---

## 16. PostgreSQL Schema

### 16.1 Evaluations

```sql
CREATE TABLE screening_evaluations (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    response_snapshot_id UUID NOT NULL,
    template_version_id UUID NOT NULL,
    patient_id UUID NOT NULL,
    dependant_id UUID,
    provider_id UUID,
    service_id UUID,
    appointment_id UUID,
    status VARCHAR(40) NOT NULL DEFAULT 'PENDING',
    overall_priority VARCHAR(30) NOT NULL DEFAULT 'UNDETERMINED',
    booking_eligibility VARCHAR(30) NOT NULL DEFAULT 'UNDETERMINED',
    provider_review_required BOOLEAN NOT NULL DEFAULT FALSE,
    emergency_acknowledgement_required BOOLEAN NOT NULL DEFAULT FALSE,
    evaluation_engine_version VARCHAR(60) NOT NULL,
    definition_checksum VARCHAR(255) NOT NULL,
    started_at TIMESTAMPTZ,
    completed_at TIMESTAMPTZ,
    failed_at TIMESTAMPTZ,
    failure_code VARCHAR(100),
    failure_message VARCHAR(500),
    supersedes_evaluation_id UUID REFERENCES screening_evaluations(id),
    current BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    version BIGINT NOT NULL DEFAULT 0,
    CONSTRAINT screening_evaluation_status_check CHECK (
        status IN (
            'PENDING',
            'PROCESSING',
            'COMPLETED',
            'FAILED',
            'REQUIRES_MANUAL_REVIEW',
            'SUPERSEDED'
        )
    ),
    CONSTRAINT screening_evaluation_priority_check CHECK (
        overall_priority IN (
            'EMERGENCY',
            'URGENT',
            'PRIORITY',
            'STANDARD',
            'LOW',
            'UNDETERMINED'
        )
    ),
    CONSTRAINT screening_booking_eligibility_check CHECK (
        booking_eligibility IN (
            'ALLOWED',
            'REVIEW_REQUIRED',
            'BLOCKED',
            'UNDETERMINED'
        )
    )
);

CREATE UNIQUE INDEX ux_screening_current_evaluation
    ON screening_evaluations(response_snapshot_id)
    WHERE current = TRUE;

CREATE INDEX ix_screening_evaluations_review_queue
    ON screening_evaluations(provider_id, provider_review_required, overall_priority, status);

CREATE INDEX ix_screening_evaluations_appointment
    ON screening_evaluations(appointment_id)
    WHERE appointment_id IS NOT NULL;
```

### 16.2 Score Results

```sql
CREATE TABLE screening_score_results (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    evaluation_id UUID NOT NULL REFERENCES screening_evaluations(id),
    dimension_code VARCHAR(120) NOT NULL,
    raw_score NUMERIC(14,4) NOT NULL,
    normalised_score NUMERIC(14,4),
    minimum_score NUMERIC(14,4),
    maximum_score NUMERIC(14,4),
    contribution_details JSONB NOT NULL,
    calculation_version VARCHAR(60) NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT ux_screening_score_dimension UNIQUE(evaluation_id, dimension_code)
);
```

### 16.3 Rule Matches

```sql
CREATE TABLE screening_rule_matches (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    evaluation_id UUID NOT NULL REFERENCES screening_evaluations(id),
    rule_code VARCHAR(120) NOT NULL,
    rule_category VARCHAR(30) NOT NULL,
    evaluation_order INTEGER NOT NULL,
    matched BOOLEAN NOT NULL,
    matched_conditions JSONB NOT NULL DEFAULT '[]'::jsonb,
    applied_actions JSONB NOT NULL DEFAULT '[]'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT ux_screening_rule_match UNIQUE(evaluation_id, rule_code)
);
```

### 16.4 Outcomes

```sql
CREATE TABLE screening_outcomes (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    evaluation_id UUID NOT NULL REFERENCES screening_evaluations(id),
    outcome_type VARCHAR(50) NOT NULL,
    outcome_code VARCHAR(120) NOT NULL,
    outcome_value JSONB NOT NULL,
    source_type VARCHAR(30) NOT NULL,
    source_reference VARCHAR(255),
    active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT screening_outcome_type_check CHECK (
        outcome_type IN (
            'TRIAGE_PRIORITY',
            'BOOKING_ELIGIBILITY',
            'PROVIDER_REVIEW',
            'PATIENT_GUIDANCE',
            'FOLLOW_UP_REQUIREMENT'
        )
    ),
    CONSTRAINT screening_outcome_source_check CHECK (
        source_type IN ('AUTOMATED_RULE', 'PROVIDER_REVIEW', 'ADMINISTRATIVE')
    )
);
```

### 16.5 Flags

```sql
CREATE TABLE screening_flags (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    evaluation_id UUID NOT NULL REFERENCES screening_evaluations(id),
    flag_code VARCHAR(120) NOT NULL,
    severity VARCHAR(20) NOT NULL,
    source_rule_code VARCHAR(120),
    status VARCHAR(30) NOT NULL DEFAULT 'OPEN',
    resolution_comments TEXT,
    resolved_by UUID,
    resolved_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT screening_flag_severity_check CHECK (
        severity IN ('INFO', 'LOW', 'MEDIUM', 'HIGH', 'CRITICAL')
    ),
    CONSTRAINT screening_flag_status_check CHECK (
        status IN ('OPEN', 'ACKNOWLEDGED', 'RESOLVED', 'DISMISSED')
    )
);

CREATE INDEX ix_screening_flags_open
    ON screening_flags(evaluation_id, status, severity);
```

### 16.6 Recommendations

```sql
CREATE TABLE screening_recommendations (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    evaluation_id UUID NOT NULL REFERENCES screening_evaluations(id),
    recommendation_code VARCHAR(120) NOT NULL,
    audience VARCHAR(30) NOT NULL,
    message_template_code VARCHAR(150) NOT NULL,
    priority INTEGER NOT NULL DEFAULT 0,
    source_rule_code VARCHAR(120),
    active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT screening_recommendation_audience_check CHECK (
        audience IN ('PATIENT', 'PROVIDER', 'BACK_OFFICE')
    )
);
```

### 16.7 Provider Reviews

```sql
CREATE TABLE screening_provider_reviews (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    evaluation_id UUID NOT NULL REFERENCES screening_evaluations(id),
    provider_id UUID NOT NULL,
    assigned_reviewer_user_id UUID,
    status VARCHAR(30) NOT NULL DEFAULT 'PENDING',
    due_at TIMESTAMPTZ,
    started_at TIMESTAMPTZ,
    completed_at TIMESTAMPTZ,
    decision VARCHAR(50),
    final_priority VARCHAR(30),
    booking_eligibility VARCHAR(30),
    comments TEXT,
    patient_message_code VARCHAR(150),
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    version BIGINT NOT NULL DEFAULT 0,
    CONSTRAINT screening_provider_review_status_check CHECK (
        status IN ('PENDING', 'IN_PROGRESS', 'COMPLETED', 'CANCELLED', 'EXPIRED')
    ),
    CONSTRAINT screening_provider_review_decision_check CHECK (
        decision IS NULL OR decision IN (
            'ACCEPT_AUTOMATED_OUTCOME',
            'UPGRADE_PRIORITY',
            'DOWNGRADE_PRIORITY',
            'REQUEST_MORE_INFORMATION',
            'ALLOW_BOOKING',
            'BLOCK_BOOKING',
            'MARK_NOT_CLINICALLY_APPLICABLE',
            'REFER_TO_EMERGENCY_GUIDANCE'
        )
    )
);

CREATE INDEX ix_screening_provider_review_queue
    ON screening_provider_reviews(provider_id, status, due_at);
```

### 16.8 Provider Review History

```sql
CREATE TABLE screening_provider_review_history (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    review_id UUID NOT NULL REFERENCES screening_provider_reviews(id),
    action VARCHAR(50) NOT NULL,
    actor_user_id UUID NOT NULL,
    previous_values JSONB,
    new_values JSONB,
    reason TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
```

### 16.9 Emergency Acknowledgements

```sql
CREATE TABLE screening_emergency_acknowledgements (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    evaluation_id UUID NOT NULL REFERENCES screening_evaluations(id),
    acknowledged_by_user_id UUID NOT NULL,
    respondent_type VARCHAR(40) NOT NULL,
    selected_action VARCHAR(100),
    guidance_code VARCHAR(150) NOT NULL,
    guidance_version VARCHAR(60) NOT NULL,
    acknowledged_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    ip_address INET,
    user_agent TEXT
);

CREATE INDEX ix_screening_emergency_ack
    ON screening_emergency_acknowledgements(evaluation_id, acknowledged_at);
```

### 16.10 Evaluation Status History

```sql
CREATE TABLE screening_evaluation_status_history (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    evaluation_id UUID NOT NULL REFERENCES screening_evaluations(id),
    previous_status VARCHAR(40),
    new_status VARCHAR(40) NOT NULL,
    changed_by UUID,
    reason_code VARCHAR(100),
    comments TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
```

---

## 17. Rule Engine Requirements

The rule engine must:

- Accept only validated declarative rules.
- Support boolean groups: AND, OR, NOT.
- Support typed comparisons.
- Support score references.
- Support patient-context references approved by policy.
- Process rules in deterministic order.
- Record every evaluated rule.
- Record all applied actions.
- Support stop-on-match.
- Detect unsupported conditions.
- Be side-effect free during rule calculation.
- Apply side effects only after a complete evaluation result is resolved.

Supported source types:

```text
ANSWER
SCORE
PATIENT_CONTEXT
ASSIGNMENT_CONTEXT
```

No dynamic database queries or scripting languages should execute inside rules.

---

## 18. Internal Interfaces

### 18.1 Evaluation Query Service

```text
getEvaluation(evaluationId)
getCurrentEvaluationBySnapshot(snapshotId)
getEvaluationByAppointment(appointmentId)
getPatientFacingResult(evaluationId)
getProviderReview(reviewId)
isBookingAllowed(appointmentId)
isProviderReviewComplete(appointmentId)
```

### 18.2 Evaluation Command Service

```text
evaluateResponse(snapshotId)
retryEvaluation(evaluationId)
acknowledgeEmergency(...)
startProviderReview(...)
completeProviderReview(...)
requestFollowUp(...)
```

### 18.3 Agent 1 Definition Interface

```text
getEvaluationDefinition(versionId)
getScoringDimensions(versionId)
getEvaluationRules(versionId)
getDefinitionChecksum(versionId)
```

### 18.4 Agent 2 Runtime Interface

```text
getResponseSnapshot(snapshotId)
createFollowUpAssignment(...)
```

---

## 19. Domain Events

Publish:

```text
ScreeningEvaluationStarted
ScreeningEvaluationCompleted
ScreeningEvaluationFailed
ScreeningEmergencyDetected
ScreeningUrgentOutcomeDetected
ScreeningProviderReviewRequired
ScreeningBookingAllowed
ScreeningBookingBlocked
ScreeningEmergencyAcknowledged
ScreeningProviderReviewStarted
ScreeningProviderReviewCompleted
ScreeningPriorityOverridden
ScreeningFollowUpRequested
```

Event payloads should not include full answer sets.

Emergency events should contain:

- Evaluation ID.
- Patient ID.
- Appointment/provider context.
- Priority.
- Guidance code.
- No detailed symptoms unless sent over a specifically approved clinical channel.

---

## 20. Security and Permissions

Patient permissions:

```text
SCREENING_RESULT_READ_SELF
SCREENING_EMERGENCY_ACKNOWLEDGE_SELF
```

Provider permissions:

```text
SCREENING_REVIEW_QUEUE_READ_SELF
SCREENING_REVIEW_READ_SELF
SCREENING_REVIEW_START_SELF
SCREENING_REVIEW_COMPLETE_SELF
SCREENING_PRIORITY_OVERRIDE
```

Back-office permissions:

```text
SCREENING_EVALUATION_SEARCH
SCREENING_EVALUATION_RETRY
SCREENING_EVALUATION_AUDIT_READ
SCREENING_REVIEW_REASSIGN
```

Rules:

- Patients may read only their own patient-facing result.
- Providers may review only screenings linked to them, their service or their institution role.
- Emergency downgrades require elevated permission and comments.
- All answer/result reads by providers or staff are audited.
- Automated results and provider-reviewed outcomes must be clearly separated.
- Internal rule expressions are not patient-visible.

---

## 21. Error Codes

```text
SCREENING_EVALUATION_NOT_FOUND
SCREENING_EVALUATION_ALREADY_EXISTS
SCREENING_EVALUATION_IN_PROGRESS
SCREENING_EVALUATION_FAILED
SCREENING_EVALUATION_DEFINITION_MISMATCH
SCREENING_EVALUATION_RULE_INVALID
SCREENING_EVALUATION_UNSUPPORTED_ACTION
SCREENING_EVALUATION_RESULT_UNDETERMINED
SCREENING_RESULT_NOT_AVAILABLE
SCREENING_EMERGENCY_ACKNOWLEDGEMENT_NOT_REQUIRED
SCREENING_EMERGENCY_ACKNOWLEDGEMENT_ALREADY_RECORDED
SCREENING_PROVIDER_REVIEW_NOT_FOUND
SCREENING_PROVIDER_REVIEW_NOT_AUTHORISED
SCREENING_PROVIDER_REVIEW_ALREADY_COMPLETED
SCREENING_PROVIDER_REVIEW_DECISION_INVALID
SCREENING_PRIORITY_DOWNGRADE_NOT_AUTHORISED
SCREENING_BOOKING_BLOCKED
SCREENING_REEVALUATION_NOT_ALLOWED
SCREENING_VERSION_CONFLICT
```

---

## 22. Transaction Boundaries

### 22.1 Evaluation

```text
Create/lock evaluation
→ Load and validate snapshot/definition
→ Calculate scores in memory
→ Evaluate rules in memory
→ Resolve outcomes in memory
→ Persist scores, matches, flags, recommendations and outcomes
→ Create provider review when required
→ Mark evaluation completed
→ Create history and audit
→ Create outbox events
```

No notification, appointment or consultation API call should occur inside the database transaction.

### 22.2 Provider review completion

```text
Lock review and evaluation
→ Validate authority
→ Validate decision
→ Preserve automated result
→ Persist reviewed outcome
→ Update review
→ Update final booking decision where applicable
→ Create history and audit
→ Create outbox events
```

### 22.3 Re-evaluation

```text
Lock current evaluation
→ Mark old evaluation non-current/superseded
→ Create new evaluation
→ Evaluate using explicitly selected definition/engine version
→ Preserve linkage
→ Publish reevaluation event
```

---

## 23. Unit Test Requirements

### 23.1 Evaluation orchestration tests

**Successful standard evaluation**

Verify completed status, scores, matches and outcome.

**Duplicate event**

Verify idempotent handling.

**Missing snapshot**

Verify failed/manual-review outcome.

**Definition checksum mismatch**

Verify safe failure and no low-risk default.

**Unsupported action**

Verify `REQUIRES_MANUAL_REVIEW`.

### 23.2 Scoring tests

**Sum contributions**

Verify exact contribution details.

**Maximum aggregation**

Verify correct result.

**No matching rules**

Verify configured default.

**Out-of-bound score**

Verify clamping or failure according to dimension policy.

**Explainability**

Verify each score contains source question and rule.

### 23.3 Rule-engine tests

**AND condition match**

Verify actions applied.

**OR condition match**

Verify deterministic result.

**NOT condition**

Verify correct inversion.

**Typed comparison**

Verify invalid type does not silently coerce.

**Rule priority**

Verify emergency rule processes first.

**Stop processing**

Verify later lower-priority rules do not alter restricted outcome.

**Conflicting actions**

Verify restrictive precedence.

### 23.4 Emergency tests

**Emergency rule match**

Verify:

- Priority `EMERGENCY`.
- Booking `BLOCKED`.
- Critical flag.
- Approved guidance.
- Acknowledgement required.
- Emergency event.

**Emergency and standard rule match**

Verify emergency wins.

**Evaluation failure**

Verify no emergency is ruled out; result is undetermined/manual review.

**Emergency acknowledgement**

Verify exact guidance code/version stored.

**Duplicate acknowledgement**

Verify idempotent handling.

### 23.5 Booking eligibility tests

**Allowed outcome**

Verify event.

**Review required**

Verify provider review created.

**Blocked outcome**

Verify blocked event.

**Conflicting allow/block actions**

Verify blocked wins.

### 23.6 Provider-review tests

**Create review for assigned provider**

Verify queue record and due date.

**Unauthorised provider**

Verify access denied.

**Accept automated outcome**

Verify reviewed result.

**Upgrade priority**

Verify higher final priority.

**Downgrade emergency without elevated permission**

Verify rejection.

**Downgrade with permission**

Verify comments required and full audit.

**Request more information**

Verify follow-up assignment command/event.

**Duplicate completion**

Verify no duplicate downstream event.

### 23.7 Patient-result tests

**Standard result mapping**

Verify no internal rules exposed.

**Emergency result mapping**

Verify approved message and non-diagnostic label.

**Failed evaluation**

Verify patient sees a safe unavailable/manual-review message.

**Other patient access**

Verify denied.

### 23.8 Appointment integration tests

**Booking allowed query**

Verify result.

**Review-required query**

Verify blocked/pending state returned.

**Provider review completion**

Verify appointment event produced.

**No appointment context**

Verify evaluation still completes.

### 23.9 Notification privacy tests

Verify notifications contain no detailed answers.

### 23.10 Re-evaluation tests

**Explicit retry after technical failure**

Verify new evaluation and old superseded state.

**Re-evaluate completed result without authority**

Verify rejection.

**Engine-version change**

Verify version stored.

### 23.11 Transaction tests

**Failure persisting rule matches**

Verify evaluation transaction rolls back.

**Failure writing outbox**

Verify no completed evaluation remains without an event.

**Delivery failure after commit**

Verify result persists and event retries.

---

## 24. Integration Test Requirements

Use Testcontainers PostgreSQL.

Cover:

- One current evaluation per snapshot.
- Evaluation transaction.
- Provider-review queue indexes.
- Concurrent event handling.
- Processed-event idempotency.
- Agent 1 definition adapter.
- Agent 2 snapshot adapter.
- Appointment contract.
- Notification contract.
- Outbox persistence.
- Retry/re-evaluation.
- Provider-review optimistic locking.
- Result access controls.

---

## 25. Acceptance Criteria

Agent 3 is complete when:

1. Submitted response snapshots are evaluated idempotently.
2. Scores are explainable.
3. Rules execute deterministically.
4. Emergency outcomes take precedence.
5. Evaluation failures fail safely.
6. Patient-facing results are non-diagnostic.
7. Booking eligibility is exposed to Appointments.
8. Provider-review queues work.
9. Provider overrides preserve automated results and reasons.
10. Emergency acknowledgements are auditable.
11. Notifications avoid detailed health data.
12. Re-evaluation is versioned.
13. Unit tests cover clinical-safety branches.
14. Integration tests validate transactions and event handling.
15. Agent 3 never edits Agent 1 or Agent 2 tables directly.

---

## 26. Deliverables

Produce:

```text
evaluation engine
patient-result APIs
provider-review APIs
database migrations
Agent 1 and Agent 2 adapters
appointment/consultation event integrations
unit tests
integration tests
sample emergency and standard evaluations
README
```

Do not implement Agent 1 authoring or Agent 2 response capture.
