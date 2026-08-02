# Cura Mais Backend API Smoke Test Plan

## 1. Purpose

This plan defines the execution order for smoke testing the Cura Mais backend
using the existing VS Code REST Client `.http` collections in this directory.

Every executable request is identified by a file-scoped test-case comment:

```http
# Test Case: TC-<MODULE>-<NUMBER>
```

The collections contain 545 tagged requests across 29 files. This plan selects
and sequences the requests needed to prove that the major modules and their
cross-module handoffs are operational.

## 2. Smoke-test pass criteria

A smoke run passes when:

- Liveness and readiness checks succeed.
- Every green-path request returns its documented successful HTTP status and
  `success: true`.
- Expected-negative cases return the documented error status and error code.
- IDs created in one step can be retrieved in the next step.
- State transitions occur in the expected order.
- Cross-module records are created after their source events are dispatched.
- No unexpected `5xx`, unhandled exception, integrity error, or background
  worker failure appears in the API logs.

Stop the run on the first unexpected failure. Continuing after an upstream
failure will usually produce misleading downstream errors.

## 3. Preconditions

Before beginning:

1. Use a fresh, isolated smoke-test database.
2. Apply all migrations.
3. Seed roles, permissions, document requirements, and medical specialities.
4. Start the API with its background and outbox dispatchers running.
5. Keep the mock email, SMS, and document providers enabled unless a collection
   explicitly requires a real integration.
6. Bootstrap every patient, provider, reviewer, approver, administrator,
   pharmacist, seller, and nutritionist account documented in the relevant
   file header.
7. Create the Pharmacy, Pharmacy Branch, staff-assignment, listing, price, and
   inventory rows required by the Prescriptions and Orders collections.
8. Use unique emails, mobile numbers, event IDs, source references, and
   idempotency keys for each run.
9. Keep a run sheet containing all IDs handed between files:

   - User and patient ID
   - Provider ID
   - Onboarding application and document IDs
   - Screening assignment, session, response, evaluation, and review IDs
   - Service, slot, hold, and appointment IDs
   - Consultation and participant IDs
   - Prescription, access-grant, claim, and dispensation IDs
   - Pharmacy, branch, listing, checkout, order, and seller-order IDs
   - Nutrition engagement, assessment, goal, and calculation IDs

REST Client named-response variables are file-scoped. Copy cross-file values
into the destination file before executing dependent requests.

## 4. Ordered green-path smoke sequence

### Phase 1 — Platform health

File: [`system.http`](system.http)

Run in order:

1. `TC-SYS-001` — Liveness
2. `TC-SYS-002` — Readiness and database connectivity
3. `TC-SYS-003` — OpenAPI JSON
4. `TC-SYS-004` — Swagger UI

Do not proceed unless both health endpoints pass.

### Phase 2 — Identity and users

File: [`auth.http`](auth.http)

Run:

1. `TC-AUTH-001` — Register patient
2. `TC-AUTH-002` — Register doctor applicant
3. `TC-AUTH-003` — Login
4. `TC-AUTH-004` — Refresh-token rotation
5. `TC-AUTH-007` → `TC-AUTH-008` — Email-verification flow
6. `TC-AUTH-009` → `TC-AUTH-010` — Mobile-verification flow
7. `TC-AUTH-014` → `TC-AUTH-015` — MFA enrolment and confirmation
8. Rerun `TC-AUTH-003` to receive an MFA challenge.
9. `TC-AUTH-016` — Verify the MFA challenge
10. `TC-AUTH-017` — Regenerate recovery codes
11. `TC-AUTH-019` — List active sessions

Defer logout, session revocation, MFA removal, password mutation, and social
authentication to the optional branches.

File: [`users.http`](users.http)

Run:

1. `TC-USER-001` → `TC-USER-004` — Login, retrieve, and update profile
2. `TC-USER-005` → `TC-USER-006` — Email-change flow
3. `TC-USER-007` → `TC-USER-008` — Mobile-change flow
4. `TC-USER-010` → `TC-USER-011` — Assign and revoke a role
5. `TC-USER-012` → `TC-USER-013` — Suspend and reactivate the target user

Use a disposable target account for administration tests. Do not deactivate
an account needed by later phases.

### Phase 3 — Provider onboarding and approval

File: [`onboarding-applicant.http`](onboarding-applicant.http)

Run:

1. `TC-ONB-AP-001` → `TC-ONB-AP-005`
2. `TC-ONB-AP-006` → `TC-ONB-AP-009`
3. Repeat `TC-ONB-AP-010` → `TC-ONB-AP-011` for every required document.
4. `TC-ONB-AP-012`
5. Rerun `TC-ONB-AP-005` and confirm the application is complete.
6. `TC-ONB-AP-015` — Submit for review

Do not run document deletion or application withdrawal on this application.

File: [`onboarding-back-office.http`](onboarding-back-office.http)

Run in this state-dependent order:

1. `TC-ONB-BO-001`
2. `TC-ONB-BO-003` → `TC-ONB-BO-005`
3. `TC-ONB-BO-007` — Claim the application
4. `TC-ONB-BO-010` → `TC-ONB-BO-011` — Raise and resolve a risk flag
5. `TC-ONB-BO-012`
6. `TC-ONB-BO-013` → `TC-ONB-BO-014`
7. Repeat `TC-ONB-BO-015` for every mandatory checklist item.
8. Repeat `TC-ONB-BO-016` for every mandatory application document.
9. `TC-ONB-BO-018` → `TC-ONB-BO-019`
10. `TC-ONB-BO-017` — Complete the review
11. Rerun `TC-ONB-BO-001` using a different approver account.
12. `TC-ONB-BO-021` — Approve the application

Wait for the onboarding outbox to promote the Identity role and activate the
Provider profile before proceeding.

### Phase 4 — Provider lifecycle

File: [`providers-tests.http`](providers-tests.http)

Run `TC-PROV-E2E-001` → `TC-PROV-E2E-052` in order. This collection already
states the exact PASS result expected from every request. Stop temporarily
while the provider is published.

Point the following collections at the published E2E provider.

File: [`providers-self-service.http`](providers-self-service.http)

Run the read-oriented spot checks:

- `TC-PROV-SS-001` → `TC-PROV-SS-005`
- `TC-PROV-SS-010`
- `TC-PROV-SS-014` → `TC-PROV-SS-015`
- `TC-PROV-SS-020`
- `TC-PROV-SS-025`
- `TC-PROV-SS-032`
- `TC-PROV-SS-037`
- `TC-PROV-SS-045` → `TC-PROV-SS-046`

File: [`providers-back-office.http`](providers-back-office.http)

Run `TC-PROV-BO-001` → `TC-PROV-BO-006`.

Return to [`providers-tests.http`](providers-tests.http) and run
`TC-PROV-E2E-053` → `TC-PROV-E2E-061` to cover unpublication, suspension,
history, and reinstatement.

### Phase 5 — Screening Definitions

File: [`screening-definitions.http`](screening-definitions.http)

Run `TC-SCR-DEF-001` → `TC-SCR-DEF-023` in order:

- Author and assemble the definition.
- Validate it.
- Submit it for review.
- Approve it with a different user.
- Publish it.
- Clone and verify the clone.

Defer `TC-SCR-DEF-024`, which retires the published version, until cleanup.

### Phase 6 — Screening Runtime

File: [`screening-runtime-back-office.http`](screening-runtime-back-office.http)

Run `TC-SCR-RUN-BO-001` → `TC-SCR-RUN-BO-009` to verify assignment creation,
idempotent replay, replacement, cancellation, and cancelled-state retrieval.

File: [`screening-runtime-self-service.http`](screening-runtime-self-service.http)

Run `TC-SCR-RUN-SS-001` → `TC-SCR-RUN-SS-018` in order to verify:

- Assignment creation and patient visibility
- Session start and resume
- Runtime form rendering
- Single and batch answer capture
- Progress and validation
- Immutable submission and completed assignment state

### Phase 7 — Screening Evaluation

File: [`screening-evaluation-back-office.http`](screening-evaluation-back-office.http)

Run `TC-SCR-EVAL-BO-001` → `TC-SCR-EVAL-BO-010`. Capture the failed
evaluation ID from `TC-SCR-EVAL-BO-005` before running the retry case.

File: [`screening-evaluation-self-service.http`](screening-evaluation-self-service.http)

Run:

- `TC-SCR-EVAL-SS-001` → `TC-SCR-EVAL-SS-015`
- `TC-SCR-EVAL-SS-018`

Cases `TC-SCR-EVAL-SS-016` and `TC-SCR-EVAL-SS-017` are alternative review
decisions. Exercise them on separate, newly created reviews.

### Phase 8 — Appointments

File: [`appointments-self-service.http`](appointments-self-service.http)

Run:

- `TC-APPT-SS-001` → `TC-APPT-SS-013`
- `TC-APPT-SS-020` → `TC-APPT-SS-021`

This creates service availability, holds and books a paid appointment, verifies
patient and provider retrieval, and checks waitlist join/leave.

File: [`appointments-back-office.http`](appointments-back-office.http)

Copy the appointment ID and run:

1. `TC-APPT-BO-001` → `TC-APPT-BO-003`
2. `TC-APPT-BO-010` — Simulate successful payment
3. Rerun `TC-APPT-BO-002` → `TC-APPT-BO-003`

Confirm the appointment becomes `CONFIRMED` and its confirmation event is
dispatched.

### Phase 9 — Consultations

File: [`consultations-self-service.http`](consultations-self-service.http)

Run `TC-CONS-SS-001` → `TC-CONS-SS-023` to verify appointment-triggered
creation, retrieval, consent, join access, connection checks, messaging, and
patient attachments.

File: [`consultations-back-office.http`](consultations-back-office.http)

Run:

- `TC-CONS-BO-001` → `TC-CONS-BO-007`
- `TC-CONS-BO-010` → `TC-CONS-BO-013`

The internal cases require real participant and external-session IDs plus the
configured internal-service token.

File: [`consultations-provider.http`](consultations-provider.http)

Using a separate consultation, run `TC-CONS-PR-001` → `TC-CONS-PR-046` in
order. This covers provider MFA, encounter start/pause/resume, signed notes,
amendments, diagnoses, observations, attachments, orchestration requests,
participants, recording, and completion.

Run `TC-CONS-SS-024` only after a provider has signed the note for the same
consultation being accessed by that patient.

### Phase 10 — Prescriptions

File: [`prescriptions-provider.http`](prescriptions-provider.http)

Run `TC-RX-PR-001` → `TC-RX-PR-010` twice:

- RX-A is used for the pharmacy-dispensation flow.
- RX-B is preserved for the prescription-order flow.

Record both prescription IDs, numbers, and verification information.

File: [`prescriptions-self-service.http`](prescriptions-self-service.http)

For RX-A, run `TC-RX-SS-001` → `TC-RX-SS-006`.

File: [`prescriptions-back-office.http`](prescriptions-back-office.http)

Run:

- `TC-RX-BO-001` → `TC-RX-BO-006`
- `TC-RX-BO-009` → `TC-RX-BO-010`

This covers search, restricted detail, integrity verification,
block/unblock, and recall/lift without voiding the prescription.

File: [`prescriptions-pharmacy.http`](prescriptions-pharmacy.http)

Run `TC-RX-PH-001` → `TC-RX-PH-006` using RX-A:

1. Verify prescription and grant
2. Create and approve pharmacy review
3. Create dispense claim
4. Record dispensation

Return to [`prescriptions-self-service.http`](prescriptions-self-service.http)
and run `TC-RX-SS-007` to revoke the access grant.

### Phase 11 — Orders

#### OTC order

File: [`orders-customer.http`](orders-customer.http)

Run `TC-ORD-CU-001` → `TC-ORD-CU-010`.

File: [`orders-back-office.http`](orders-back-office.http)

Copy the order and seller-order IDs, then run `TC-ORD-BO-001` →
`TC-ORD-BO-007`. The payment amount and currency must exactly match the
seller order.

File: [`orders-seller.http`](orders-seller.http)

Run:

- `TC-ORD-SE-001` → `TC-ORD-SE-004`
- `TC-ORD-SE-006` → `TC-ORD-SE-008`

Return to [`orders-back-office.http`](orders-back-office.http) and run
`TC-ORD-BO-003` → `TC-ORD-BO-006` to confirm final operational state and
timeline.

#### Prescription order

Using RX-B:

1. Run `TC-ORD-CU-014` → `TC-ORD-CU-017` in
   [`orders-customer.http`](orders-customer.http).
2. Run `TC-ORD-SE-010` → `TC-ORD-SE-011` in
   [`orders-seller.http`](orders-seller.http).
3. Point `TC-ORD-CU-010` at the prescription seller order and initiate
   payment.
4. Point `TC-ORD-BO-007` at the prescription order and simulate successful
   payment.
5. Point `TC-ORD-SE-006` → `TC-ORD-SE-008` at the prescription seller order.
6. Rerun `TC-ORD-CU-017` and confirm allocation progression.

### Phase 12 — Nutrition

File: [`nutrition-provider.http`](nutrition-provider.http)

Run `TC-NUTR-PR-001` → `TC-NUTR-PR-016`.

File: [`nutrition-self-service.http`](nutrition-self-service.http)

Run `TC-NUTR-SS-001` → `TC-NUTR-SS-006` while the engagement and goal are
active.

Return to [`nutrition-provider.http`](nutrition-provider.http) and run
`TC-NUTR-PR-017` → `TC-NUTR-PR-038` to cover:

- Goal completion
- Care-team membership
- Engagement pause/resume
- Height and weight measurements
- BMI, BMR, TDEE, energy, macro, and hydration calculations
- Macro reconciliation
- Professional review/override
- Calculation reproduction

File: [`nutrition-back-office.http`](nutrition-back-office.http)

Copy the patient and engagement IDs, then run `TC-NUTR-BO-001` →
`TC-NUTR-BO-004`.

File: [`nutrition-recipes.http`](nutrition-recipes.http)

Run:

- `TC-NUTR-RCP-001` → `TC-NUTR-RCP-012`
- `TC-NUTR-RCP-014` → `TC-NUTR-RCP-020`

This tests private recipe authoring/publication/versioning and a separate
platform recipe through approval. Run `TC-NUTR-RCP-021` only against another
platform recipe intended for rejection.

File: [`nutrition-plans.http`](nutrition-plans.http)

Run in order — the file is a single chained flow and later requests depend on
IDs captured earlier:

- `TC-NUTR-PLAN-001` → `TC-NUTR-PLAN-021` (setup, authoring, targets,
  validation, publication, and the immutability check)
- `TC-NUTR-PLAN-022` → `TC-NUTR-PLAN-027` (revision: new draft, supersession)
- `TC-NUTR-PLAN-030` (withdrawal — note this leaves the plan with no published
  version, so run it last of the lifecycle cases)
- `TC-NUTR-PLAN-032` → `TC-NUTR-PLAN-035` (authorisation boundaries)

`TC-NUTR-PLAN-028`, `-029` and `-031` need IDs the flow does not capture
automatically (a draft/submitted version, a meal on a fresh draft) — see
section 5.

The two cases worth running deliberately rather than skimming:

- **`TC-NUTR-PLAN-016`** proves publication is refused before validation
  (409 `NUTRITION_PLAN_NOT_VALIDATED`). Then add an item after a successful
  validation and retry the publish — it must be refused again, because any
  structural edit resets `validationStatus` to `NOT_RUN`.
- **`TC-NUTR-PLAN-031`** is the allergen-conflict path. It needs a
  `FOOD_ALLERGY` fact of `PEANUT` on a **completed** assessment for the same
  engagement (via `nutrition-provider.http`) before the peanut item is added.
  Expect validation `FAILED` with an `ERROR` finding
  `PLAN_ITEM_ALLERGEN_CONFLICT`, and publication refused with 409
  `NUTRITION_PLAN_VALIDATION_FAILED`.

## 5. Execution-time corrections and manual substitutions

The following values in the collections must be handled during execution. They
remain unchanged in the `.http` files.

### Appointments

- `TC-APPT-SS-008` currently places the availability-rule ID in the provider
  path. Send the request using the provider ID returned by `/providers/me`.
- Replace every `PASTE_PATIENT_USER_ID_HERE`, provider ID, appointment ID,
  alternate slot ID, and available slot ID.
- Move availability and appointment dates into a future valid booking window.

### Onboarding

- `onboarding-applicant.http` contains a hard-coded
  `@applicationDocumentId` after the named-response variable.
- `onboarding-back-office.http` contains a hard-coded `@applicationId`.
- Use IDs produced by the current smoke run rather than the hard-coded values.
- One document upload is not enough for a complete application. Repeat the
  upload/confirm sequence for every requirement returned by
  `TC-ONB-AP-004`.

### Prescriptions

- `TC-RX-SS-005` contains an access-grant expiry of
  `2026-07-25T00:00:00Z`, which is already expired. Use a future expiry.
- Move prescription start, dispensation, and expiry dates into a valid window.
- Pharmacy tests require real Pharmacy module rows and active staff assignment.

### Orders

- Replace active OTC and prescription-only listing IDs.
- `TC-ORD-BO-007` must use the exact seller-order total and currency rather
  than assuming the example `100.00 MZN`.
- Copy OTC and prescription-order IDs carefully; the same file variables are
  reused for both flows.

### Consultations

- TOTP codes must be generated from the current enrolment secret.
- Internal presence tests need real `consultation_participants.id` values.
- Webhook tests need a real external session ID, fresh event IDs, and the
  configured internal-service token.
- Allow approximately two to three seconds for appointment-confirmation outbox
  delivery before resolving a newly created consultation.

### Screening

- Use fresh event IDs and response snapshot IDs when rerunning Evaluation
  collections.
- Definitions, Runtime, and Evaluation currently use independently seeded
  definitions or stand-ins. Treat them as separate smoke tracks unless their
  integration has been explicitly rewired.

### Authentication

- Registration is one-shot. Use fresh emails and mobile numbers.
- Copy mock email tokens and SMS OTPs from the API console.
- Social authentication cases need genuine provider credentials and should not
  gate a local smoke run.

## 6. Optional, destructive, and mutually exclusive branches

Run these only after the green path passes and only against disposable records.

| Area | File | Cases | Notes |
|---|---|---|---|
| Auth cleanup | `auth.http` | `TC-AUTH-005–006`, `018`, `020` | Logout, remove MFA, and revoke sessions can invalidate later tests. |
| Password | `auth.http` | `TC-AUTH-011–013` | Use a disposable account or update every downstream credential. |
| Social auth | `auth.http` | `TC-AUTH-021–023` | Requires real provider tokens and configuration. |
| User cleanup | `users.http` | `TC-USER-009`, `014` | Deactivates the user or removes all sessions. |
| Applicant alternatives | `onboarding-applicant.http` | `TC-ONB-AP-013–014`, `016–019` | Replace/delete/withdraw and information-request response need dedicated applications. |
| Review alternatives | `onboarding-back-office.http` | `TC-ONB-BO-006`, `008–009`, `020`, `022–024` | Assignment variants, information request, conditional approval, rejection, and suspension are alternate states. |
| Provider cleanup | `providers-tests.http` | `TC-PROV-E2E-062` | Optional qualification deletion after the required E2E run. |
| Screening retirement | `screening-definitions.http` | `TC-SCR-DEF-024` | Retires the published version. |
| Review alternatives | `screening-evaluation-self-service.http` | `TC-SCR-EVAL-SS-016–017` | Use separate fresh reviews; neither follows a completed review. |
| Appointment branches | `appointments-self-service.http` | `TC-APPT-SS-014–019` | Use separate appointments for reschedule, cancellation, and time-sensitive check-in. |
| Appointment operations | `appointments-back-office.http` | `TC-APPT-BO-004–009`, `011–013` | Manual confirmation/booking, correction, cancellation, failure, and lifecycle simulations need dedicated appointments. |
| Forced termination | `consultations-back-office.http` | `TC-CONS-BO-008–009` | Requires MFA-verified approver and a disposable active consultation. |
| Prescription mutation | `prescriptions-provider.http` | `TC-RX-PR-011–013` | Amendment and cancellation must not destroy RX-A or RX-B before downstream tests. |
| Prescription void | `prescriptions-back-office.http` | `TC-RX-BO-007–008` | Exceptional destructive action; use a separate prescription. |
| Customer cancellation | `orders-customer.http` | `TC-ORD-CU-011–013` | Use a separate order. |
| Seller alternatives | `orders-seller.http` | `TC-ORD-SE-005`, `009`, `012` | Rejection and cancellation conflict with successful fulfilment. |
| Back-office order alternatives | `orders-back-office.http` | `TC-ORD-BO-008–011` | Failed payment, cancellation, and permission denial need separate orders. |
| Recipe rejection | `nutrition-recipes.http` | `TC-NUTR-RCP-021` | Cannot reject the same version after it has been approved. |

## 7. Results record

Use one row per executed test case.

| Sequence | File | Test case | Expected | Actual | Result | Created ID / notes |
|---:|---|---|---|---|---|---|
| 1 | `system.http` | `TC-SYS-001` | `200`, live |  |  |  |
| 2 | `system.http` | `TC-SYS-002` | `200`, ready |  |  |  |

For failures, record:

- HTTP status and application error code
- Response body
- Relevant request IDs and entity IDs
- API and background-worker log excerpt
- Whether the failure is reproducible from a fresh database
