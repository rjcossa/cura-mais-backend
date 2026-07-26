# Agent 1 Specification: Screening Definition, Authoring and Publishing

## 1. Mission

Implement the authoring half of the Health Platform Screening backend module.

This agent owns the creation, editing, validation, versioning, approval and publication of reusable screening definitions. A screening definition is a structured questionnaire that may be assigned to a patient before booking, after booking, before consultation, during a health campaign, or as a provider-created assessment.

The implementation must support:

- Provider-authored screening templates.
- Platform-managed clinical screening templates.
- Draft and published versions.
- Multiple question types.
- Sections and ordered questions.
- Conditional visibility and branching.
- Required-answer rules.
- Scoring dimensions.
- Evaluation-rule definitions.
- Emergency-rule definitions.
- Template approval where required.
- Template publication and retirement.
- Immutable published versions.
- Reference-data validation.
- Reliable domain events.
- Full unit and integration test coverage.

This agent must not implement patient response capture, runtime evaluation, appointment decisions, or provider review of completed responses. Those responsibilities belong to Agents 2 and 3.

---

## 2. Architectural Context

The Screening module is part of a modular monolith. It may run in the same deployable application as other modules but must preserve explicit module boundaries.

Recommended package root:

```text
com.healthplatform.screening.definition
```

Recommended package structure:

```text
com.healthplatform.screening.definition
├── api
│   ├── ScreeningTemplateController
│   ├── ScreeningVersionController
│   ├── ScreeningSectionController
│   ├── ScreeningQuestionController
│   ├── ScreeningRuleController
│   ├── ScreeningPublicationController
│   └── ScreeningReferenceController
├── application
│   ├── command
│   ├── query
│   ├── dto
│   ├── mapper
│   ├── validator
│   └── service
├── domain
│   ├── model
│   ├── rule
│   ├── event
│   ├── repository
│   ├── service
│   └── exception
└── infrastructure
    ├── persistence
    ├── identity
    ├── providers
    ├── onboarding
    ├── reference
    ├── audit
    └── configuration
```

Dependency direction:

```text
API → Application → Domain ← Infrastructure
```

The domain layer must not depend on Spring MVC, JPA, PostgreSQL, HTTP clients, or other modules' persistence implementations.

---

## 3. Ownership and Boundaries

### 3.1 Tables owned by this agent

This agent owns:

```text
screening_templates
screening_template_versions
screening_sections
screening_questions
screening_question_options
screening_visibility_rules
screening_scoring_dimensions
screening_scoring_rules
screening_evaluation_rules
screening_rule_conditions
screening_rule_actions
screening_template_approvals
screening_template_status_history
screening_definition_processed_events
event_outbox
```

### 3.2 Logical references

The implementation may store logical references to:

- Identity user IDs.
- Provider IDs.
- Institution IDs.
- Provider speciality IDs.
- Provider service IDs.
- Reference-data codes.
- Approval workflow references.

It must not create foreign keys into tables owned by another module unless the monolith team has explicitly adopted cross-module database foreign keys. Default implementation should use UUID or code references validated through module interfaces.

### 3.3 Responsibilities explicitly excluded

Do not implement:

- Patient screening assignments.
- Screening response sessions.
- Answer persistence.
- File uploads by patients.
- Runtime branching state.
- Score calculation for a completed response.
- Emergency notification dispatch.
- Appointment booking restrictions.
- Provider review decisions.
- Clinical notes.
- Diagnosis generation.
- AI-generated clinical advice.

---

## 4. Core Domain Concepts

### 4.1 Screening Template

A stable logical screening product.

Examples:

- General pre-consultation screening.
- Cardiology symptom screening.
- Nutrition intake assessment.
- Sports nutrition readiness assessment.
- Respiratory symptom screening.
- Medication-safety screening.

A template has a stable ID and code. Its content is stored in version records.

### 4.2 Template Version

An editable or immutable version of a template.

A published version is immutable. Changes require cloning the published version into a new draft version.

Version statuses:

```text
DRAFT
IN_REVIEW
APPROVED
PUBLISHED
RETIRED
REJECTED
```

Only one version of a template may be the current published version at a time.

### 4.3 Section

An ordered grouping of questions.

Examples:

- Demographics.
- Current symptoms.
- Medical history.
- Current medication.
- Lifestyle.
- Nutrition habits.
- Emergency indicators.

### 4.4 Question

A structured prompt presented to the patient or authorised respondent.

Supported question types:

```text
SINGLE_CHOICE
MULTIPLE_CHOICE
YES_NO
SHORT_TEXT
LONG_TEXT
INTEGER
DECIMAL
DATE
TIME
DATETIME
SCALE
HEIGHT
WEIGHT
TEMPERATURE
BLOOD_PRESSURE
HEART_RATE
OXYGEN_SATURATION
FILE_UPLOAD
IMAGE_UPLOAD
MEDICATION_LIST
CONDITION_LIST
ALLERGY_LIST
```

Question types may be introduced later. Unknown types must not be silently accepted.

### 4.5 Question Option

A selectable answer for choice-based questions.

An option may have:

- Display label.
- Stable value code.
- Order.
- Numeric score.
- Risk metadata.
- Follow-up metadata.

### 4.6 Visibility Rule

Determines whether a section or question is shown.

Example:

```text
Show pregnancy questions when gender = FEMALE and age is between 12 and 55.
```

### 4.7 Scoring Dimension

A named numeric dimension.

Examples:

- Urgency score.
- Cardiovascular risk score.
- Nutrition readiness score.
- Dehydration risk score.

Scoring is not a diagnosis. Scores must be clearly named and documented.

### 4.8 Evaluation Rule

A rule evaluated by Agent 3 after or during response completion.

Examples:

- If severe chest pain and shortness of breath are both true, create an emergency outcome.
- If symptom duration exceeds seven days, recommend full consultation.
- If no red flags and score is below threshold, mark as standard priority.

### 4.9 Rule Action

A declarative outcome that Agent 3 understands.

Supported initial action types:

```text
SET_PRIORITY
ADD_FLAG
ADD_RECOMMENDATION
REQUIRE_PROVIDER_REVIEW
BLOCK_BOOKING
ALLOW_BOOKING
REQUIRE_EMERGENCY_ACKNOWLEDGEMENT
REQUEST_FOLLOW_UP_QUESTIONNAIRE
```

No rule action may automatically diagnose a medical condition.

---

## 5. Template Status Rules

### 5.1 Initial creation

```text
Template status: ACTIVE
Version status: DRAFT
Version number: 1
```

### 5.2 Editing

Only `DRAFT` and, when explicitly returned for correction, `REJECTED` versions are editable.

### 5.3 Review

A version moves:

```text
DRAFT → IN_REVIEW
```

Submission must fail when:

- No sections exist.
- No questions exist.
- A required question has no valid configuration.
- Choice questions have fewer than the required number of options.
- Rule references are invalid.
- Branching rules contain cycles.
- Emergency rules are malformed.
- A required clinical disclaimer is missing.

### 5.4 Approval

Where approval is required:

```text
IN_REVIEW → APPROVED
```

Maker-checker should be supported for platform-owned clinical templates. The author must not approve their own template when the policy requires separation.

### 5.5 Publication

```text
APPROVED → PUBLISHED
```

For templates not requiring approval:

```text
DRAFT → PUBLISHED
```

Published content is immutable.

### 5.6 Retirement

A published version may be retired. Existing screening assignments and responses must retain the retired version snapshot.

---

## 6. API Conventions

Base path:

```http
/api/v1/screening-definitions
```

Protected endpoints require:

```http
Authorization: Bearer <access_token>
```

Mutable requests should include a version field or `If-Match` header.

Standard error example:

```json
{
  "success": false,
  "error": {
    "code": "SCREENING_TEMPLATE_INVALID",
    "message": "The screening template contains validation errors.",
    "details": {
      "errors": [
        {
          "path": "sections[0].questions[2].options",
          "message": "A single-choice question requires at least two active options."
        }
      ]
    }
  },
  "meta": {
    "requestId": "005feab7-1a67-4811-b185-5d12dca1c33e",
    "timestamp": "2026-07-21T10:00:00Z"
  }
}
```

---

## 7. Template APIs

### 7.1 Create Template

```http
POST /api/v1/screening-definitions/templates
```

Request:

```json
{
  "code": "GENERAL_PRE_CONSULTATION",
  "name": "General Pre-Consultation Screening",
  "description": "Collects symptoms and relevant history before a general consultation.",
  "templateType": "PRE_CONSULTATION",
  "ownerType": "PLATFORM",
  "ownerProviderId": null,
  "ownerInstitutionId": null,
  "applicableProviderTypes": ["DOCTOR"],
  "applicableSpecialityIds": [],
  "defaultLanguage": "pt-MZ",
  "supportedLanguages": ["pt-MZ", "en"],
  "requiresClinicalApproval": true
}
```

Response:

```json
{
  "success": true,
  "data": {
    "templateId": "f978ecef-c74f-4abf-ab1d-22dccd5f4780",
    "versionId": "50aab17b-e5bf-4ee0-b209-1ed56cf7f16e",
    "versionNumber": 1,
    "status": "DRAFT"
  }
}
```

Rules:

- Template code must be unique.
- Provider-owned templates require a valid provider.
- Institution-owned templates require a valid institution.
- The caller must be authorised for the owner scope.
- Default language must be included in supported languages.

### 7.2 List Templates

```http
GET /api/v1/screening-definitions/templates
```

Filters:

```text
ownerType=PLATFORM
ownerProviderId=<uuid>
templateType=PRE_CONSULTATION
status=ACTIVE
published=true
applicableProviderType=DOCTOR
page=0
size=20
sort=name,asc
```

### 7.3 Get Template

```http
GET /api/v1/screening-definitions/templates/{templateId}
```

### 7.4 Update Template Metadata

```http
PATCH /api/v1/screening-definitions/templates/{templateId}
```

Only metadata not tied to historical published content may be updated directly. Changes to clinical content require a new version.

### 7.5 Deactivate Template

```http
POST /api/v1/screening-definitions/templates/{templateId}/deactivate
```

Deactivation prevents new assignments but does not delete previous versions or responses.

---

## 8. Version APIs

### 8.1 List Versions

```http
GET /api/v1/screening-definitions/templates/{templateId}/versions
```

### 8.2 Get Version

```http
GET /api/v1/screening-definitions/versions/{versionId}
```

The response must include sections, questions, options, rules, scoring definitions and validation status.

### 8.3 Clone Version

```http
POST /api/v1/screening-definitions/versions/{versionId}/clone
```

Request:

```json
{
  "changeSummary": "Add respiratory red-flag questions."
}
```

Rules:

- Source version may be published, approved, retired or rejected.
- Clone receives the next version number.
- Clone status is `DRAFT`.
- IDs for sections, questions and rules must be regenerated.
- Stable question codes should be preserved where semantically unchanged.
- Rule references must be remapped to new IDs.

### 8.4 Validate Version

```http
POST /api/v1/screening-definitions/versions/{versionId}/validate
```

Response:

```json
{
  "success": true,
  "data": {
    "valid": false,
    "errors": [],
    "warnings": [
      {
        "code": "NO_STANDARD_OUTCOME_RULE",
        "message": "No rule defines the standard non-urgent completion outcome."
      }
    ]
  }
}
```

### 8.5 Submit for Review

```http
POST /api/v1/screening-definitions/versions/{versionId}/submit-review
```

Request:

```json
{
  "changeSummary": "Initial general screening definition.",
  "clinicalRationale": "Supports structured pre-consultation intake."
}
```

### 8.6 Approve Version

```http
POST /api/v1/screening-definitions/versions/{versionId}/approve
```

Request:

```json
{
  "comments": "Reviewed and approved for general consultation use."
}
```

### 8.7 Reject Version

```http
POST /api/v1/screening-definitions/versions/{versionId}/reject
```

Request:

```json
{
  "reasonCode": "EMERGENCY_RULE_INCOMPLETE",
  "comments": "Emergency escalation logic must include patient acknowledgement."
}
```

### 8.8 Publish Version

```http
POST /api/v1/screening-definitions/versions/{versionId}/publish
```

Request:

```json
{
  "effectiveFrom": "2026-08-01T00:00:00Z",
  "effectiveUntil": null
}
```

Publishing must:

1. Re-run full validation.
2. Verify approval where required.
3. Lock the version.
4. Mark any current published version as superseded or scheduled for retirement.
5. Set publication dates.
6. Create status history.
7. Write an audit event.
8. Publish `ScreeningTemplateVersionPublished`.

### 8.9 Retire Version

```http
POST /api/v1/screening-definitions/versions/{versionId}/retire
```

---

## 9. Section APIs

### 9.1 Add Section

```http
POST /api/v1/screening-definitions/versions/{versionId}/sections
```

Request:

```json
{
  "code": "CURRENT_SYMPTOMS",
  "title": {
    "pt-MZ": "Sintomas actuais",
    "en": "Current symptoms"
  },
  "description": {
    "pt-MZ": "Responda com base no que sente agora.",
    "en": "Answer based on how you feel now."
  },
  "displayOrder": 20,
  "optional": false
}
```

### 9.2 Update Section

```http
PATCH /api/v1/screening-definitions/sections/{sectionId}
```

### 9.3 Reorder Sections

```http
PUT /api/v1/screening-definitions/versions/{versionId}/sections/order
```

Request:

```json
{
  "orderedSectionIds": [
    "e9839d1f-bfb3-45ea-bc55-cdc791623bed",
    "cb78ded0-96de-46de-826f-abf37efe4bc9"
  ]
}
```

### 9.4 Delete Section

```http
DELETE /api/v1/screening-definitions/sections/{sectionId}
```

Deletion is only allowed for editable versions.

---

## 10. Question APIs

### 10.1 Add Question

```http
POST /api/v1/screening-definitions/sections/{sectionId}/questions
```

Request:

```json
{
  "code": "CHEST_PAIN",
  "questionType": "YES_NO",
  "prompt": {
    "pt-MZ": "Está a sentir dor no peito?",
    "en": "Are you experiencing chest pain?"
  },
  "helpText": {
    "pt-MZ": "Inclua pressão, aperto ou dor.",
    "en": "Include pressure, tightness or pain."
  },
  "required": true,
  "displayOrder": 10,
  "clinicalDataCode": "SYMPTOM_CHEST_PAIN",
  "answerConfiguration": {
    "allowUnknown": false
  }
}
```

### 10.2 Update Question

```http
PATCH /api/v1/screening-definitions/questions/{questionId}
```

### 10.3 Reorder Questions

```http
PUT /api/v1/screening-definitions/sections/{sectionId}/questions/order
```

### 10.4 Delete Question

```http
DELETE /api/v1/screening-definitions/questions/{questionId}
```

### 10.5 Add Question Option

```http
POST /api/v1/screening-definitions/questions/{questionId}/options
```

Request:

```json
{
  "valueCode": "SEVERE",
  "label": {
    "pt-MZ": "Severa",
    "en": "Severe"
  },
  "displayOrder": 30,
  "scoreValue": 3,
  "metadata": {
    "riskMarker": "HIGH"
  }
}
```

### 10.6 Question Configuration Requirements

#### Text

Support:

- Minimum length.
- Maximum length.
- Pattern.
- Prohibited-value patterns.

#### Number

Support:

- Minimum.
- Maximum.
- Decimal precision.
- Unit.
- Clinically plausible range.
- Hard versus warning range.

#### Scale

Support:

- Minimum.
- Maximum.
- Step.
- End labels.

#### Date

Support:

- Earliest allowed date.
- Latest allowed date.
- Relative date constraints.

#### File/Image

Support:

- Allowed MIME types.
- Maximum file size.
- Maximum file count.
- Required description.

#### Blood Pressure

Capture systolic and diastolic components separately.

---

## 11. Visibility and Branching APIs

### 11.1 Add Visibility Rule

```http
POST /api/v1/screening-definitions/versions/{versionId}/visibility-rules
```

Request:

```json
{
  "targetType": "QUESTION",
  "targetId": "0ab7ab9b-666d-4eae-b3bd-78d75ba5ce94",
  "expression": {
    "operator": "AND",
    "conditions": [
      {
        "sourceQuestionCode": "HAS_CURRENT_MEDICATION",
        "comparison": "EQUALS",
        "value": true
      }
    ]
  }
}
```

Supported comparisons:

```text
EQUALS
NOT_EQUALS
IN
NOT_IN
GREATER_THAN
GREATER_THAN_OR_EQUAL
LESS_THAN
LESS_THAN_OR_EQUAL
CONTAINS
IS_EMPTY
IS_NOT_EMPTY
BETWEEN
```

### 11.2 Validation Requirements

- Target and source questions must exist in the same version.
- A rule may only depend on questions guaranteed to be answered earlier.
- Circular dependencies must be rejected.
- Invalid data-type comparisons must be rejected.
- Hidden required questions must not block completion.
- Rules must be deterministic.

---

## 12. Scoring APIs

### 12.1 Create Scoring Dimension

```http
POST /api/v1/screening-definitions/versions/{versionId}/scoring-dimensions
```

Request:

```json
{
  "code": "URGENCY_SCORE",
  "name": "Urgency score",
  "description": "Internal prioritisation score. Not a diagnosis.",
  "minimumScore": 0,
  "maximumScore": 20
}
```

### 12.2 Add Scoring Rule

```http
POST /api/v1/screening-definitions/scoring-dimensions/{dimensionId}/rules
```

Request:

```json
{
  "questionCode": "SYMPTOM_SEVERITY",
  "answerMatcher": {
    "operator": "EQUALS",
    "value": "SEVERE"
  },
  "score": 3
}
```

Rules:

- Scores must fit within configured dimension limits after aggregation, or the aggregation policy must define clamping.
- A rule must reference a stable question code.
- Decimal scores should be supported.
- Scoring must remain explainable.

---

## 13. Evaluation Rule APIs

### 13.1 Create Evaluation Rule

```http
POST /api/v1/screening-definitions/versions/{versionId}/evaluation-rules
```

Request:

```json
{
  "code": "CHEST_PAIN_EMERGENCY",
  "name": "Chest pain emergency rule",
  "priority": 1000,
  "ruleCategory": "EMERGENCY",
  "stopProcessingOnMatch": true,
  "conditions": {
    "operator": "AND",
    "conditions": [
      {
        "sourceType": "ANSWER",
        "sourceCode": "CHEST_PAIN",
        "comparison": "EQUALS",
        "value": true
      },
      {
        "sourceType": "ANSWER",
        "sourceCode": "SHORTNESS_OF_BREATH",
        "comparison": "EQUALS",
        "value": true
      }
    ]
  },
  "actions": [
    {
      "actionType": "SET_PRIORITY",
      "configuration": {
        "priority": "EMERGENCY"
      }
    },
    {
      "actionType": "ADD_FLAG",
      "configuration": {
        "flagCode": "POSSIBLE_EMERGENCY"
      }
    },
    {
      "actionType": "BLOCK_BOOKING",
      "configuration": {
        "reasonCode": "EMERGENCY_GUIDANCE_REQUIRED"
      }
    },
    {
      "actionType": "REQUIRE_EMERGENCY_ACKNOWLEDGEMENT",
      "configuration": {}
    }
  ]
}
```

### 13.2 Rule Categories

```text
EMERGENCY
URGENT
STANDARD
ADMINISTRATIVE
ELIGIBILITY
SCORING
FOLLOW_UP
```

### 13.3 Safety Restrictions

- Rule names and actions must not assert a diagnosis.
- Emergency rules require a configured patient-facing safety message.
- Templates with medical emergency screening must contain an explicit statement that the platform is not an emergency service.
- Rules must be explainable from stored conditions and actions.
- Runtime evaluation must not execute arbitrary code.
- Expressions must use a validated declarative model.

---

## 14. Approval APIs

### 14.1 Get Approval Status

```http
GET /api/v1/screening-definitions/versions/{versionId}/approval
```

### 14.2 Assign Reviewer

```http
POST /api/v1/screening-definitions/versions/{versionId}/approval/assign
```

### 14.3 Record Review Checklist

```http
PUT /api/v1/screening-definitions/versions/{versionId}/approval/checklist
```

Checklist should cover:

- Clinical appropriateness.
- Emergency guidance.
- Question clarity.
- Language quality.
- Data minimisation.
- Rule validity.
- Non-diagnostic wording.
- Supported provider/service use.

---

## 15. PostgreSQL Schema

### 15.1 Screening Templates

```sql
CREATE TABLE screening_templates (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    code VARCHAR(120) NOT NULL,
    name VARCHAR(255) NOT NULL,
    description TEXT,
    template_type VARCHAR(50) NOT NULL,
    owner_type VARCHAR(40) NOT NULL,
    owner_provider_id UUID,
    owner_institution_id UUID,
    applicable_provider_types JSONB NOT NULL DEFAULT '[]'::jsonb,
    applicable_speciality_ids JSONB NOT NULL DEFAULT '[]'::jsonb,
    default_language VARCHAR(20) NOT NULL,
    supported_languages JSONB NOT NULL,
    requires_clinical_approval BOOLEAN NOT NULL DEFAULT TRUE,
    active BOOLEAN NOT NULL DEFAULT TRUE,
    current_published_version_id UUID,
    created_by UUID NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    deleted_at TIMESTAMPTZ,
    version BIGINT NOT NULL DEFAULT 0,
    CONSTRAINT screening_template_type_check CHECK (
        template_type IN (
            'PRE_CONSULTATION',
            'POST_BOOKING',
            'NUTRITION_ASSESSMENT',
            'HEALTH_CAMPAIGN',
            'FOLLOW_UP',
            'GENERAL_ASSESSMENT'
        )
    ),
    CONSTRAINT screening_template_owner_check CHECK (
        owner_type IN ('PLATFORM', 'PROVIDER', 'INSTITUTION')
    ),
    CONSTRAINT screening_template_owner_reference_check CHECK (
        (owner_type = 'PLATFORM' AND owner_provider_id IS NULL AND owner_institution_id IS NULL)
        OR (owner_type = 'PROVIDER' AND owner_provider_id IS NOT NULL)
        OR (owner_type = 'INSTITUTION' AND owner_institution_id IS NOT NULL)
    )
);

CREATE UNIQUE INDEX ux_screening_templates_code
    ON screening_templates(code)
    WHERE deleted_at IS NULL;
```

### 15.2 Template Versions

```sql
CREATE TABLE screening_template_versions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    template_id UUID NOT NULL REFERENCES screening_templates(id),
    version_number INTEGER NOT NULL,
    status VARCHAR(30) NOT NULL DEFAULT 'DRAFT',
    change_summary TEXT,
    clinical_rationale TEXT,
    introduction_content JSONB,
    completion_content JSONB,
    emergency_disclaimer_content JSONB,
    estimated_completion_minutes INTEGER,
    effective_from TIMESTAMPTZ,
    effective_until TIMESTAMPTZ,
    immutable BOOLEAN NOT NULL DEFAULT FALSE,
    submitted_at TIMESTAMPTZ,
    approved_at TIMESTAMPTZ,
    published_at TIMESTAMPTZ,
    retired_at TIMESTAMPTZ,
    created_by UUID NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    version BIGINT NOT NULL DEFAULT 0,
    CONSTRAINT screening_version_status_check CHECK (
        status IN ('DRAFT', 'IN_REVIEW', 'APPROVED', 'PUBLISHED', 'RETIRED', 'REJECTED')
    ),
    CONSTRAINT screening_version_number_check CHECK (version_number > 0),
    CONSTRAINT screening_version_effective_dates_check CHECK (
        effective_until IS NULL OR effective_from IS NULL OR effective_until >= effective_from
    ),
    CONSTRAINT ux_screening_template_version UNIQUE(template_id, version_number)
);
```

After both tables exist:

```sql
ALTER TABLE screening_templates
ADD CONSTRAINT fk_screening_current_published_version
FOREIGN KEY (current_published_version_id)
REFERENCES screening_template_versions(id);
```

### 15.3 Sections

```sql
CREATE TABLE screening_sections (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    version_id UUID NOT NULL REFERENCES screening_template_versions(id),
    code VARCHAR(120) NOT NULL,
    title JSONB NOT NULL,
    description JSONB,
    display_order INTEGER NOT NULL,
    optional BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    version BIGINT NOT NULL DEFAULT 0,
    CONSTRAINT ux_screening_section_code UNIQUE(version_id, code),
    CONSTRAINT ux_screening_section_order UNIQUE(version_id, display_order)
);
```

### 15.4 Questions

```sql
CREATE TABLE screening_questions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    version_id UUID NOT NULL REFERENCES screening_template_versions(id),
    section_id UUID NOT NULL REFERENCES screening_sections(id),
    code VARCHAR(120) NOT NULL,
    question_type VARCHAR(50) NOT NULL,
    prompt JSONB NOT NULL,
    help_text JSONB,
    required BOOLEAN NOT NULL DEFAULT FALSE,
    display_order INTEGER NOT NULL,
    clinical_data_code VARCHAR(150),
    answer_configuration JSONB NOT NULL DEFAULT '{}'::jsonb,
    active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    version BIGINT NOT NULL DEFAULT 0,
    CONSTRAINT screening_question_type_check CHECK (
        question_type IN (
            'SINGLE_CHOICE',
            'MULTIPLE_CHOICE',
            'YES_NO',
            'SHORT_TEXT',
            'LONG_TEXT',
            'INTEGER',
            'DECIMAL',
            'DATE',
            'TIME',
            'DATETIME',
            'SCALE',
            'HEIGHT',
            'WEIGHT',
            'TEMPERATURE',
            'BLOOD_PRESSURE',
            'HEART_RATE',
            'OXYGEN_SATURATION',
            'FILE_UPLOAD',
            'IMAGE_UPLOAD',
            'MEDICATION_LIST',
            'CONDITION_LIST',
            'ALLERGY_LIST'
        )
    ),
    CONSTRAINT ux_screening_question_code UNIQUE(version_id, code),
    CONSTRAINT ux_screening_question_order UNIQUE(section_id, display_order)
);
```

### 15.5 Question Options

```sql
CREATE TABLE screening_question_options (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    question_id UUID NOT NULL REFERENCES screening_questions(id),
    value_code VARCHAR(120) NOT NULL,
    label JSONB NOT NULL,
    display_order INTEGER NOT NULL,
    score_value NUMERIC(12,4),
    metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
    active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT ux_screening_option_value UNIQUE(question_id, value_code),
    CONSTRAINT ux_screening_option_order UNIQUE(question_id, display_order)
);
```

### 15.6 Visibility Rules

```sql
CREATE TABLE screening_visibility_rules (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    version_id UUID NOT NULL REFERENCES screening_template_versions(id),
    target_type VARCHAR(30) NOT NULL,
    target_id UUID NOT NULL,
    expression JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT screening_visibility_target_type_check CHECK (
        target_type IN ('SECTION', 'QUESTION')
    )
);
```

### 15.7 Scoring Dimensions

```sql
CREATE TABLE screening_scoring_dimensions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    version_id UUID NOT NULL REFERENCES screening_template_versions(id),
    code VARCHAR(120) NOT NULL,
    name VARCHAR(255) NOT NULL,
    description TEXT,
    minimum_score NUMERIC(12,4),
    maximum_score NUMERIC(12,4),
    aggregation_method VARCHAR(30) NOT NULL DEFAULT 'SUM',
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT screening_scoring_aggregation_check CHECK (
        aggregation_method IN ('SUM', 'MAX', 'MIN', 'AVERAGE', 'COUNT')
    ),
    CONSTRAINT ux_screening_dimension_code UNIQUE(version_id, code)
);
```

### 15.8 Scoring Rules

```sql
CREATE TABLE screening_scoring_rules (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    dimension_id UUID NOT NULL REFERENCES screening_scoring_dimensions(id),
    question_code VARCHAR(120) NOT NULL,
    answer_matcher JSONB NOT NULL,
    score NUMERIC(12,4) NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
```

### 15.9 Evaluation Rules

```sql
CREATE TABLE screening_evaluation_rules (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    version_id UUID NOT NULL REFERENCES screening_template_versions(id),
    code VARCHAR(120) NOT NULL,
    name VARCHAR(255) NOT NULL,
    priority INTEGER NOT NULL DEFAULT 0,
    rule_category VARCHAR(30) NOT NULL,
    stop_processing_on_match BOOLEAN NOT NULL DEFAULT FALSE,
    enabled BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT screening_rule_category_check CHECK (
        rule_category IN (
            'EMERGENCY',
            'URGENT',
            'STANDARD',
            'ADMINISTRATIVE',
            'ELIGIBILITY',
            'SCORING',
            'FOLLOW_UP'
        )
    ),
    CONSTRAINT ux_screening_evaluation_rule_code UNIQUE(version_id, code)
);
```

### 15.10 Rule Conditions and Actions

```sql
CREATE TABLE screening_rule_conditions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    rule_id UUID NOT NULL REFERENCES screening_evaluation_rules(id),
    condition_expression JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE screening_rule_actions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    rule_id UUID NOT NULL REFERENCES screening_evaluation_rules(id),
    action_type VARCHAR(60) NOT NULL,
    configuration JSONB NOT NULL DEFAULT '{}'::jsonb,
    display_order INTEGER NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT screening_rule_action_type_check CHECK (
        action_type IN (
            'SET_PRIORITY',
            'ADD_FLAG',
            'ADD_RECOMMENDATION',
            'REQUIRE_PROVIDER_REVIEW',
            'BLOCK_BOOKING',
            'ALLOW_BOOKING',
            'REQUIRE_EMERGENCY_ACKNOWLEDGEMENT',
            'REQUEST_FOLLOW_UP_QUESTIONNAIRE'
        )
    )
);
```

### 15.11 Approvals and Status History

```sql
CREATE TABLE screening_template_approvals (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    version_id UUID NOT NULL REFERENCES screening_template_versions(id),
    reviewer_id UUID NOT NULL,
    decision VARCHAR(30),
    checklist_results JSONB,
    comments TEXT,
    assigned_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    decided_at TIMESTAMPTZ,
    CONSTRAINT screening_approval_decision_check CHECK (
        decision IS NULL OR decision IN ('APPROVED', 'REJECTED', 'CHANGES_REQUIRED')
    )
);

CREATE TABLE screening_template_status_history (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    version_id UUID NOT NULL REFERENCES screening_template_versions(id),
    previous_status VARCHAR(30),
    new_status VARCHAR(30) NOT NULL,
    changed_by UUID,
    reason_code VARCHAR(100),
    comments TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
```

---

## 16. Internal Interfaces

### 16.1 Definition Query Service

```text
getTemplate(templateId)
getVersion(versionId)
getCurrentPublishedVersion(templateId, atTimestamp)
getPublishedVersionByCode(templateCode, atTimestamp)
getCompleteDefinition(versionId)
validateApplicability(versionId, providerId, serviceId)
isVersionPublished(versionId)
```

### 16.2 Definition Command Service

```text
createTemplate(...)
cloneVersion(...)
addSection(...)
addQuestion(...)
addVisibilityRule(...)
addScoringRule(...)
addEvaluationRule(...)
submitForReview(...)
approveVersion(...)
publishVersion(...)
retireVersion(...)
```

### 16.3 Provider Integration

```text
isProviderActive(providerId)
getProviderType(providerId)
getProviderSpecialities(providerId)
canProviderAuthorScreening(providerId)
```

### 16.4 Service Integration

```text
getService(serviceId)
validateTemplateForService(versionId, serviceId)
```

---

## 17. Domain Events

Publish:

```text
ScreeningTemplateCreated
ScreeningTemplateMetadataUpdated
ScreeningTemplateVersionCreated
ScreeningTemplateVersionCloned
ScreeningDefinitionChanged
ScreeningTemplateValidationFailed
ScreeningTemplateSubmittedForReview
ScreeningTemplateApproved
ScreeningTemplateRejected
ScreeningTemplateVersionPublished
ScreeningTemplateVersionRetired
ScreeningTemplateDeactivated
```

All events must use the transactional outbox.

Event payloads must include stable template and version IDs. They must not include confidential reviewer notes unless the consumer is explicitly authorised.

---

## 18. Security and Permissions

Provider-authoring permissions:

```text
SCREENING_TEMPLATE_CREATE_SELF
SCREENING_TEMPLATE_READ_SELF
SCREENING_TEMPLATE_UPDATE_SELF
SCREENING_TEMPLATE_SUBMIT_SELF
```

Platform authoring permissions:

```text
SCREENING_TEMPLATE_CREATE_PLATFORM
SCREENING_TEMPLATE_UPDATE_PLATFORM
SCREENING_TEMPLATE_REVIEW
SCREENING_TEMPLATE_APPROVE
SCREENING_TEMPLATE_PUBLISH
SCREENING_TEMPLATE_RETIRE
```

Rules:

- Providers may only modify templates they own.
- Institution users may only modify templates owned by their institution.
- Published versions are immutable even for administrators.
- Approval and publication actions require elevated permissions.
- Clinical templates may require MFA or recent authentication for publication.
- Every clinical-content change must be audited.

---

## 19. Required Error Codes

```text
SCREENING_TEMPLATE_NOT_FOUND
SCREENING_TEMPLATE_CODE_ALREADY_EXISTS
SCREENING_TEMPLATE_OWNER_INVALID
SCREENING_TEMPLATE_NOT_EDITABLE
SCREENING_VERSION_NOT_FOUND
SCREENING_VERSION_NOT_EDITABLE
SCREENING_VERSION_ALREADY_PUBLISHED
SCREENING_TEMPLATE_INVALID
SCREENING_SECTION_NOT_FOUND
SCREENING_SECTION_ORDER_CONFLICT
SCREENING_QUESTION_NOT_FOUND
SCREENING_QUESTION_CODE_ALREADY_EXISTS
SCREENING_QUESTION_TYPE_INVALID
SCREENING_QUESTION_CONFIGURATION_INVALID
SCREENING_OPTION_INVALID
SCREENING_VISIBILITY_RULE_INVALID
SCREENING_VISIBILITY_RULE_CYCLE
SCREENING_SCORING_RULE_INVALID
SCREENING_EVALUATION_RULE_INVALID
SCREENING_EMERGENCY_RULE_REQUIRED
SCREENING_APPROVAL_REQUIRED
SCREENING_MAKER_CHECKER_VIOLATION
SCREENING_PUBLICATION_NOT_ALLOWED
SCREENING_VERSION_CONFLICT
```

---

## 20. Transaction Boundaries

### 20.1 Template creation

```text
Create template
→ Create version 1
→ Create status history
→ Create audit event
→ Create outbox event
```

### 20.2 Clone version

```text
Lock template
→ Allocate next version number
→ Clone sections
→ Clone questions/options
→ Remap rule references
→ Clone rules
→ Create status history
→ Create audit event
→ Create outbox event
```

### 20.3 Publication

```text
Lock template and version
→ Validate complete graph
→ Verify approval
→ Mark previous published version superseded where applicable
→ Mark version PUBLISHED and immutable
→ Update current version reference
→ Create history
→ Create audit event
→ Create outbox event
```

---

## 21. Unit Test Requirements

Use mocks or fakes for repositories, clock, event publisher, provider interface, service interface and audit interface.

### 21.1 Template creation tests

**Successful platform template creation**

Verify:

- Template and version 1 are created.
- Version is `DRAFT`.
- Default language is included.
- Status history and event are written.

**Duplicate code**

Verify:

- Creation fails with `SCREENING_TEMPLATE_CODE_ALREADY_EXISTS`.
- No version is created.

**Provider-owned template for unauthorised provider**

Verify:

- Creation fails.
- No records are persisted.

**Invalid language configuration**

Verify:

- Creation fails when default language is absent from supported languages.

### 21.2 Section tests

**Add valid section**

Verify order and translations are stored.

**Duplicate section code**

Verify rejection.

**Duplicate display order**

Verify order conflict.

**Edit published section**

Verify `SCREENING_VERSION_NOT_EDITABLE`.

### 21.3 Question tests

**Add valid yes/no question**

Verify stable code and configuration.

**Choice question without enough options**

Verify template validation fails.

**Invalid numeric range**

Verify question creation or validation fails.

**Invalid blood-pressure configuration**

Verify rejection.

**Duplicate question code**

Verify rejection.

**Delete question referenced by rule**

Verify deletion is blocked or dependent rules must be explicitly removed in the same transaction.

### 21.4 Visibility-rule tests

**Valid earlier-question dependency**

Verify rule is accepted.

**Dependency on later question**

Verify validation failure.

**Circular dependency**

Verify `SCREENING_VISIBILITY_RULE_CYCLE`.

**Type mismatch**

Verify numeric comparison against a text answer is rejected.

**Hidden required question**

Verify runtime definition records that hidden questions do not block completion.

### 21.5 Scoring tests

**Create scoring dimension**

Verify valid range.

**Score rule references missing question**

Verify rejection.

**Invalid score range**

Verify validation warning or failure according to configured policy.

**Explainability**

Verify every score contribution identifies the source question and matching condition.

### 21.6 Evaluation-rule tests

**Create emergency rule**

Verify conditions and actions are stored.

**Emergency rule without acknowledgement action**

Verify validation failure.

**Arbitrary executable expression**

Verify rejected.

**Unknown question reference**

Verify validation failure.

**Duplicate rule code**

Verify rejection.

**Priority ordering**

Verify higher-priority rules sort before lower-priority rules.

### 21.7 Clone tests

**Clone published version**

Verify:

- New IDs.
- Next version number.
- Stable question codes retained.
- Rule references remapped.
- Clone is editable.

**Concurrent clone**

Verify only one version receives each version number.

### 21.8 Review tests

**Submit valid version**

Verify status becomes `IN_REVIEW`.

**Submit invalid version**

Verify status remains `DRAFT`.

**Author approves own template where maker-checker required**

Verify `SCREENING_MAKER_CHECKER_VIOLATION`.

**Reviewer rejects**

Verify status and comments are stored.

### 21.9 Publication tests

**Publish approved version**

Verify:

- Version becomes immutable.
- Template current version changes.
- Event is written.

**Publish without approval**

Verify `SCREENING_APPROVAL_REQUIRED`.

**Publish invalid version**

Verify rejection.

**Edit after publication**

Verify all mutation APIs fail.

**Retire published version**

Verify new assignments are prevented while historical usage remains valid.

### 21.10 Transaction tests

**Failure during outbox persistence**

Verify business changes roll back.

**Failure after commit during event delivery**

Verify version remains published and event remains retryable.

---

## 22. Integration Test Requirements

Use Testcontainers PostgreSQL.

Cover:

- Unique template codes.
- Unique version numbers.
- Section and question order constraints.
- Published-version immutability enforcement in application services.
- Clone transaction.
- Optimistic locking.
- JSONB persistence.
- Rule graph loading.
- Publication transaction.
- Outbox persistence.
- Concurrent version creation.
- Access-control contracts.

---

## 23. Acceptance Criteria

Agent 1 is complete when:

1. Templates and draft versions can be created.
2. Sections, questions and options can be authored.
3. Conditional visibility is supported.
4. Scoring definitions are supported.
5. Evaluation and emergency rules are declarative and validated.
6. Published versions are immutable.
7. Version cloning works.
8. Clinical review and maker-checker controls work.
9. Publication events are reliable.
10. Complete PostgreSQL migrations are provided.
11. Unit tests cover all business branches.
12. Integration tests validate constraints and transactions.
13. Agent 2 can obtain a complete immutable published definition using the internal query interface.
14. Agent 3 can obtain scoring and evaluation rules without reading Agent 1 tables directly.

---

## 24. Deliverables

Produce:

```text
src/main/... implementation
database migration scripts
OpenAPI definitions
unit tests
integration tests
README for local execution
sample seed template
```

Do not begin implementing Agent 2 or Agent 3 responsibilities.
