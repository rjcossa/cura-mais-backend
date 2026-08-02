# Health Platform Backend

A working implementation of the Identity, Onboarding, Providers, Appointments, and Screening (three-part: Definitions, Runtime, Evaluation) module specifications for the Health Platform & Digital Medicine Marketplace, built as a **modular monolith**: one deployable app and one shared database, with each module owning its own tables and a narrow, explicit contract for anything it needs from another module.

- **Identity** — registration, authentication, sessions, MFA, social login, role/permission management.
- **Onboarding** — applicant onboarding (doctors, nutritionists, hospitals, clinics, pharmacies), document review, verification checks, and maker-checker approval.
- **Providers** — doctor/nutritionist professional profiles: registrations, qualifications, specialities, languages, service offerings, locations, institution affiliations, media, publication, and back-office administration.
- **Appointments** — provider availability and the full appointment lifecycle: availability rules/exceptions, slot generation, public search, holds, booking, payment/rescheduling/cancellation, check-in, no-shows, reminders, waitlists, and back-office administration.
- **Screening Definitions** (Agent 1) — authoring, versioning, validation, maker-checker approval and publication of reusable screening questionnaire templates: sections, questions, conditional visibility rules, scoring dimensions, and declarative evaluation/emergency rules.
- **Screening Runtime** (Agent 2) — assignment of a published screening version to a patient, runtime questionnaire sessions with conditional visibility, answer capture, file answers, progress tracking, and immutable response submission.
- **Screening Evaluation** (Agent 3) — clinical evaluation, triage, scoring, emergency detection/acknowledgement, and provider review of submitted screening responses.

- **Language / framework:** Python 3.14, [FastAPI](https://fastapi.tiangolo.com/)
- **Database:** PostgreSQL 18
- **API docs:** auto-generated OpenAPI/Swagger UI at `/docs`, plus a checked-in static spec at [`openapi/api.yaml`](openapi/api.yaml)

See [Project layout](#project-layout) for how these modules are structured and where the next one (Institution, Payments, Consultation, ...) would plug in. The three Screening modules were each built independently against the same spec family and are not yet wired to one another — see each module's own "What's implemented" section below.

---

## Quick start (Docker — recommended)

Requires only Docker and Docker Compose.

```bash
cd backend
cp .env.example .env

# Generate JWT signing keys + secrets (writes to ./keys, prints values for .env)
python3 -m venv .venv && .venv/bin/pip install -e ".[dev]"   # needed once, just for this script
.venv/bin/python scripts/generate_jwt_keys.py
# Paste the printed MFA_ENCRYPTION_KEY and TOKEN_HASH_PEPPER into .env

docker compose up --build
```

Then:

- API: <http://localhost:8000>
- Swagger UI: <http://localhost:8000/docs>
- ReDoc: <http://localhost:8000/redoc>
- Adminer (DB browser): <http://localhost:8080> — system: PostgreSQL, server: `db`, user/pass: `health_platform` / `health_platform_dev`, database: `health_platform`

The `app` container runs migrations and permission seeding automatically on every start (both idempotent, so this is safe on every restart) before starting the API. Two further reference-data seeds — onboarding document requirements and medical specialities (used by Providers) — are **not** wired into the container's startup command; run them by hand once against a fresh database (they're idempotent too, so re-running is harmless):

```bash
docker compose exec app alembic upgrade head
docker compose exec app python -m scripts.seed_roles_permissions
docker compose exec app python -m scripts.seed_document_requirements
docker compose exec app python -m scripts.seed_medical_specialities
```

You now have a fully running backend. Try it:

```bash
curl -X POST http://localhost:8000/api/v1/auth/register/patient \
  -H "Content-Type: application/json" \
  -d '{
    "email": "ana@example.com", "password": "SecurePassword@123",
    "mobileNumber": "+258841234567", "firstName": "Ana", "lastName": "Mabote",
    "dateOfBirth": "1992-08-15", "termsAccepted": true,
    "privacyPolicyAccepted": true, "healthDataConsentAccepted": true
  }'
```

Since SMS/email are mocked by default, the verification link/OTP are printed to the `app` container's logs (`docker compose logs -f app`) instead of actually being sent — look for `[MOCK EMAIL ...]` / `[MOCK SMS ...]` lines.

---

## Quick start (without Docker)

Requires Python 3.14 (or 3.12+ — see [Python version note](#python-version-note)) and a local PostgreSQL 18 server.

```bash
cd backend

# 1. Create the database and a role for it (adjust to your local Postgres setup)
createdb health_platform
psql health_platform -c "CREATE USER health_platform WITH PASSWORD 'health_platform_dev' CREATEDB;"
psql health_platform -c "GRANT ALL ON DATABASE health_platform TO health_platform;"

# 2. Set up the virtual environment
python3 -m venv .venv
.venv/bin/pip install --upgrade pip
.venv/bin/pip install -e ".[dev]"

# 3. Configure environment
cp .env.example .env
.venv/bin/python scripts/generate_jwt_keys.py
# Paste the printed MFA_ENCRYPTION_KEY and TOKEN_HASH_PEPPER into .env

# 4. Migrate and seed
.venv/bin/alembic upgrade head
.venv/bin/python -m scripts.seed_roles_permissions
.venv/bin/python -m scripts.seed_document_requirements
.venv/bin/python -m scripts.seed_medical_specialities

# 5. Run
.venv/bin/uvicorn app.main:app --reload
```

A `Makefile` wraps all of the above — see `make help`.

### Managing accounts from the CLI

Four scripts cover the account operations that have no self-serve path —
bootstrapping the first admin, and getting a locked-out user back in.
Prefer the API for everything else: these bypass its permission checks by
construction, since they talk to the database directly.

```bash
# Create an account (pre-verified and ACTIVE, so it can log in at once)
.venv/bin/python -m scripts.create_user --email admin@example.com --role PLATFORM_ADMIN

# Grant a role
.venv/bin/python -m scripts.assign_role --email admin@example.com --role BACK_OFFICE_APPROVER

# Inspect an account
.venv/bin/python -m scripts.manage_user --email user@example.com

# Set a password with neither the old one nor a reset token — the only
# way back in for someone who has lost both their password and their email
.venv/bin/python -m scripts.manage_user --email user@example.com --generate-password

# Suspend, reactivate, clear a lockout, drop MFA, change identifiers
.venv/bin/python -m scripts.manage_user --email user@example.com --status SUSPENDED --reason "Fraud review"
.venv/bin/python -m scripts.manage_user --email user@example.com --unlock --reset-mfa

# Delete: soft by default (row kept so clinical/financial references still
# resolve, every credential destroyed, email freed for re-registration)
.venv/bin/python -m scripts.delete_user --email user@example.com --dry-run
.venv/bin/python -m scripts.delete_user --email user@example.com --yes

# Really remove the row — refuses if anything still references the user
.venv/bin/python -m scripts.delete_user --email throwaway@example.com --hard --yes
```

`manage_user` applies every flag in one transaction, and both scripts
reuse the same application services the API does, so accounts land in the
state a real admin action would leave them in — `token_version` bumped,
sessions revoked, security events and outbox rows written. Each script's
`--help` (and its module docstring) explains the trade-offs, particularly
soft vs. hard delete.

### Python version note

The project targets **Python 3.14** (the latest stable line as of writing) — that's what the `Dockerfile` uses and what's recommended for running this yourself. The code itself only uses syntax available since 3.12, so a 3.12 or 3.13 interpreter also works if that's what you have installed locally; only the Docker image is pinned to 3.14.

---

## Running the tests

Tests run against a **real PostgreSQL database** (a separate `health_platform_test` database, created and migrated automatically), not mocks — this was deliberate: every flow across all four modules (registration, login, MFA, token rotation, application submission, concurrent claim, maker-checker approval, provider profile completeness, publish/unpublish, back-office moderation, slot generation, concurrent holds, booking, payment confirmation, rescheduling, cancellation fees, check-in, no-shows, etc.) was validated end-to-end against Postgres during development, and the test suite preserves that.

```bash
# Postgres must be running and reachable the same way it is for the app
# (DATABASE_URL's host/port/credentials, just a different db name)
.venv/bin/pytest -v
```

253 tests: 69 for Identity (registration, login/lockout, token rotation & reuse detection, email/mobile verification, password change/reset, MFA, sessions, admin role/permission enforcement), 43 for Onboarding (application lifecycle, section/completeness validation, document upload/replace/validation, concurrency-safe claiming, review + checklist, maker-checker-enforced approval/rejection, suspension, verification checks, information requests), 64 for Providers (creation triggered from Identity signup, profile/completeness, registrations/qualifications, specialities/languages, services/locations, institution affiliations/publication, back-office search/moderation, public profile visibility), and 77 for Appointments (availability rules/exceptions, idempotent slot generation with DST-safe time-zone conversion, public search, concurrent-safe holds, free/paid booking, payment events, provider accept/decline, rescheduling, cancellation-fee calculation, check-in, no-shows, consultation events, reminders, waitlist matching, back-office operations).

```bash
.venv/bin/pytest --cov=app --cov-report=term-missing   # with coverage
```

---

## API documentation

- **Interactive:** run the app and open `/docs` (Swagger UI) or `/redoc`.
- **Static file:** [`openapi/api.yaml`](openapi/api.yaml) (also available as `.json`) — generated from the live app, so it's always an exact match for the implementation. Regenerate after changing any route/schema:

  ```bash
  .venv/bin/python -m scripts.export_openapi
  ```

Every endpoint uses the `{"success": true, "data": ...}` / `{"success": false, "error": {"code", "message"}}` envelope from the spec. Try it against Swagger UI's "Authorize" button using the `accessToken` from `/auth/login`.

---

## Project layout

```
backend/
├── app/
│   ├── core/                    # cross-cutting: config, db, errors, rate limiting, idempotency,
│   │   │                          notifications, generic outbox dispatcher
│   ├── shared/                  # port interfaces for cross-module dependencies. Documents,
│   │   │                          Institution, Payments, and Consultation are still mock-only;
│   │   │                          Screening is mock-only for eligibility (but real for "is
│   │   │                          screening required", sourced from Providers); Provider has a
│   │   │                          real implementation (app/modules/providers) alongside its mock
│   │   ├── documents/
│   │   ├── provider/
│   │   ├── institution/
│   │   ├── payments/
│   │   ├── screening/
│   │   ├── screening_definitions/  # Agent 1 stand-in consumed by Screening Runtime/Evaluation —
│   │   │                             not yet pointed at the real app/modules/screening_definitions
│   │   │                             built alongside it (see that module's own README section)
│   │   └── consultation/
│   ├── modules/
│   │   ├── identity/              # registration, auth, sessions, MFA, social login, roles
│   │   │   ├── domain/              # enums, ORM models, events, exceptions, repository protocols
│   │   │   ├── infrastructure/      # SQLAlchemy repos, social provider adapters
│   │   │   ├── application/         # services, Pydantic schemas, security primitives
│   │   │   └── api/                  # FastAPI routes + dependency wiring
│   │   ├── onboarding/             # applicant onboarding, review, verification, decisions
│   │   │   ├── domain/               # enums, 19 ORM models, workflow state machine, events
│   │   │   ├── infrastructure/       # SQLAlchemy repos, Identity adapter, registry adapters
│   │   │   ├── application/          # 9 services (one per spec section), schemas
│   │   │   └── api/                   # applicant + back-office routes
│   │   ├── providers/              # provider profiles: registrations, specialities, services, ...
│   │   │   ├── domain/               # enums, 16 ORM models (incl. providers_event_outbox), events
│   │   │   ├── infrastructure/       # SQLAlchemy repos, Identity adapter, ProviderPortAdapter
│   │   │   ├── application/          # 11 services (one per profile area), schemas, outbox dispatcher,
│   │   │   │                           provider_ports.py (query service for other modules)
│   │   │   └── api/                   # self-service (`/me/...`), public, and back-office routes
│   │   ├── appointments/           # availability, slots, holds, booking, lifecycle, waitlist, ...
│   │   │   ├── domain/               # enums, 14 ORM models (incl. appointments_event_outbox), events, rules
│   │   │   ├── infrastructure/       # SQLAlchemy repos, Providers/Identity adapters, timezone_utils,
│   │   │   │                           mock external-calendar adapter
│   │   │   ├── application/          # 16 services (one per lifecycle concern), schemas, outbox dispatcher
│   │   │   └── api/                   # holds/booking/reschedule/cancel/check-in, provider, public,
│   │   │                                back-office routes
│   │   ├── screening_runtime/      # screening assignment/session/answer/submission (Agent 2)
│   │   │   ├── domain/               # enums, 9 ORM models (incl. screening_runtime_event_outbox),
│   │   │   │                           events, navigation.py (visibility engine), rules.py (progress)
│   │   │   ├── infrastructure/       # SQLAlchemy repos, Definition/Patients/Providers adapters,
│   │   │   │                           sample_definitions.py (dev seed)
│   │   │   ├── application/          # 6 services, answer_validator.py, schemas, outbox dispatcher,
│   │   │   │                           scheduled_tasks, screening_runtime_ports.py (query/command
│   │   │   │                           service for a future Appointments integration)
│   │   │   └── api/                   # assignment/session/answer/upload/progress/submission routes
│   │   └── screening_definitions/  # template/version authoring, validation, publication (Agent 1)
│   │       ├── domain/               # enums, 15 ORM models (incl. screening_definitions_event_outbox),
│   │       │                           events, rule.py (condition-tree + cycle-detection engine)
│   │       ├── infrastructure/       # SQLAlchemy repos, Providers adapter
│   │       ├── application/          # 8 services, definition_assembly.py, definition_ports.py
│   │       │                           (query service for Screening Runtime/Evaluation), outbox
│   │       │                           dispatcher, guards.py (shared editability check)
│   │       └── api/                   # template/version/section/question/rule/approval routes
│   └── main.py                    # app factory, middleware, exception handlers, background tasks
├── alembic/                      # migrations
├── scripts/                      # generate_jwt_keys, seed_roles_permissions,
│                                    seed_document_requirements, seed_medical_specialities,
│                                    export_openapi, create_user, assign_role,
│                                    manage_user, delete_user
├── tests/
├── openapi/                      # exported static spec
├── docker-compose.yml / Dockerfile
└── pyproject.toml / requirements.txt
```

**Providers was added following this exact pattern**: `app/modules/providers/` uses the same `domain/infrastructure/application/api` shape as the other two, its router is mounted alongside theirs in `app/main.py`, and its models are imported in `alembic/env.py` so migrations pick them up. It's also the first module to **graduate** an `app/shared/` port from mock-only to a real implementation — `app.shared.provider.port.ProviderPort` now has both the original `MockProviderAdapter` (kept for tests and any not-yet-wired call site) and a real `ProviderPortAdapter` (`app/modules/providers/infrastructure/provider_port_adapter.py`). The real adapter is constructed fresh at each call site rather than through a shared singleton — see Identity's `registration_service.py`/`outbox_dispatcher.py` (provider creation on doctor/nutritionist signup) and Onboarding's `outbox_dispatcher.py` (activation/suspension/reinstatement on approval decisions) — precisely so a global instance can't leak into tests that expect the mock.

**Appointments followed the same pattern, and additionally graduated a *second* real cross-module query path**: `app.modules.providers.application.provider_ports.ProviderQueryService` is a new, small, additive file on the Providers side (mirroring `identity_ports.py` exactly) that Appointments calls into — via its own `infrastructure/providers_adapter.py`, constructed fresh per call site as usual — to check provider/service bookability without touching Providers' tables directly. Payments, Screening (eligibility only), and Consultation don't exist as real modules yet, so Appointments depends on three new `app/shared/` mock ports for them, following the exact `documents/institution` precedent. The two "reverse direction" integrations this implies — Payments confirming a payment, Consultation reporting a session started/completed — have no real caller yet either; rather than block those flows entirely, `payment_event_service.py`/`consultation_event_service.py` expose the handling logic directly (unit-tested, and reachable via two clearly-labelled back-office "simulate the missing module's webhook" endpoints), the same stand-in approach Providers already used for its own missing Institution integration.

**Screening Definitions (Agent 1) followed the same pattern too, extending `ProviderQueryService` a second time**: `get_speciality`/`list_specialities` were added to `app.modules.providers.application.provider_ports.ProviderQueryService` as an optional constructor parameter (default `None`) so every existing call site — Appointments', Screening Runtime's, and Screening Evaluation's own `providers_adapter.py` files — keeps working unmodified. Its own `application/definition_ports.py::DefinitionQueryService` is a new query surface built the same way `ProviderQueryService` was before Appointments existed: no real caller yet, ready for Screening Runtime/Evaluation to wrap in their own adapter once wired.

**Adding the next module** (Institution, Payments, Screening, Consultation, or a real Documents implementation): follow the same shape. Cross-module calls into Identity go through `app.modules.identity.application.identity_ports.IdentityQueryService` / `IdentityCommandService`; calls into Onboarding go through the equivalent `app.modules.onboarding.application.onboarding_ports`; calls into Providers go through `app.modules.providers.application.provider_ports.ProviderQueryService` — never directly at another module's repositories or ORM models. `app/shared/documents`, `app/shared/institution`, `app/shared/payments`, and `app/shared/consultation` are still mock-only, so the same Protocol-plus-mock pattern applies until those modules exist for real.

---

## What's implemented

### Identity

Patient/doctor registration, local + social (Google/Apple/Facebook) login, JWT access tokens (RS256) with refresh-token rotation and reuse detection, session management, email verification, mobile OTP verification, password change/forgot/reset with history checks, MFA (authenticator/TOTP with recovery codes, plus SMS/email as login-time second factors), role/permission administration, account lockout, idempotency keys on registration, and a transactional outbox for domain events.

### Onboarding

The full application lifecycle from the spec: creation with auto-generated application numbers, dynamic section/document requirement resolution (including the speciality-conditional rule for `SPECIALISATION_CERTIFICATE`), completeness calculation, submission with full precondition validation, withdrawal, document upload/confirm/replace/delete, back-office search and detail views, assignment/claim/reassign/release (claim uses real `SELECT ... FOR UPDATE` row locking — see `test_concurrent_claims_only_one_succeeds`), review lifecycle with configurable checklist templates (falling back to a sensible default), document review, server-side maker-checker-enforced approve/conditionally-approve/reject, suspension, verification checks (manual and automatic-provider paths), information requests with SLA pause/resume, risk flags that block approval, and scheduled overdue/credential-expiry processing.

Identity integration is **real, not mocked** — approval triggers a role transition (`DOCTOR_APPLICANT` → `DOCTOR`, etc.) via Identity's own `IdentityCommandService`, asynchronously through the outbox per spec section 16.2 (`application/outbox_dispatcher.py`), exactly the cross-module contract `IdentityQueryService`/`IdentityCommandService` were built for.

### Providers

Doctor/nutritionist professional profiles, built from a 42-section specification: profile management with per-provider-type completeness scoring (a `DOCTOR` needs ≥1 professional registration and a *primary* speciality; a `NUTRITIONIST` needs ≥1 qualification and just *any* speciality), professional registrations and qualifications with expiry tracking, specialities and consultation languages, service offerings (with delivery modes) and physical/virtual locations (with a single enforced "primary" per provider), institution affiliations, profile photo upload, and publish/unpublish with a slug-based public profile page. Back-office endpoints cover search, correction, suspend/reinstate/hide, status/publication history, and affiliation confirm/reject.

Both cross-module wiring points are real, not mocked, and asynchronous through the outbox — matching Onboarding's own pattern rather than a new one: Identity's registration flow enqueues provider creation for doctor/nutritionist signups (`identity/application/registration_service.py`), and Onboarding's approval flow enqueues provider activation/suspension/reinstatement (`onboarding/application/outbox_dispatcher.py`), both delivered by constructing a real `ProviderPortAdapter` at the point of delivery.

### Appointments

Provider availability and the complete appointment lifecycle, built from a 42-section specification: recurring availability rules and one-off exceptions (leave, holidays, administrative blocks, additional availability), idempotent slot generation with DST-safe local-to-UTC conversion (`infrastructure/timezone_utils.py` rejects ambiguous/nonexistent local times outright rather than silently guessing), public availability search, hashed one-time slot holds with concurrency-safe capacity reservation, free/paid appointment booking (a paid booking's `PENDING_PAYMENT` slot occupancy is enforced by a real Postgres `EXCLUDE USING gist` constraint against provider double-booking, not just application logic), rescheduling with price-difference handling, cancellation with a policy-driven fee/refund calculation, check-in, no-show processing, reminder scheduling, waitlist matching, and back-office search/manual-booking/corrections/provider-time-blocking.

Real cross-module reads, mocked cross-module writes: availability/booking validation calls the real Providers module (`infrastructure/providers_adapter.py`, via a new `ProviderQueryService` added to Providers for this) for provider/service bookability, and Identity for account status — but Payments, Screening (eligibility only), and Consultation don't exist as real modules yet, so requesting payment, validating a screening response, and provisioning a consultation session all go through new `app/shared/` mock ports, the same `documents`/`institution` precedent. The two directions where a real module *would* call back into Appointments (a payment completing, a consultation starting/finishing) have no real caller yet either — `payment_event_service.py`/`consultation_event_service.py` implement the handling logic for real (unit-tested directly) and expose it via two back-office "simulate the missing module's webhook" endpoints, the same stand-in pattern Providers already used for its own missing Institution integration.

### Screening Definitions

Authoring, versioning, validation, maker-checker approval and publication of reusable screening questionnaire templates — Agent 1 of the three-part Screening backend module (`agent-specs/agent-1-screening-definition-authoring.md`). Template creation (platform- or provider-owned, with owner authorisation enforced server-side rather than trusted from the request body) auto-creates version 1 as an editable `DRAFT`; sections, questions (21 supported types), choice options, conditional visibility rules, scoring dimensions/rules and declarative evaluation/emergency rules are all authored against that draft, then locked once the version reaches `PUBLISHED`. A hand-rolled, framework-free validation engine (`domain/rule.py`) backs both incremental per-rule checks and the full-graph pass run at submit/publish time: condition-tree shape and comparison-type whitelisting (never `eval`/`exec` — an unrecognised operator or type mismatch just fails validation), a "source question must precede its target" ordering check, and a genuine DFS cycle detector over the whole version's visibility-rule dependency graph, independent of the ordering check. `submit-review` → `approve`/`reject` → `publish` → `retire` follows the spec's status machine exactly, with maker-checker enforced at the service layer (an author's own user id can never approve their own version, regardless of what the UI allows) in addition to the permission split (`BACK_OFFICE_REVIEWER` never receives `SCREENING_TEMPLATE_APPROVE`/`PUBLISH`/`RETIRE`, only `BACK_OFFICE_APPROVER`). Cloning a published/approved/retired/rejected version issues fresh row ids throughout but preserves question codes verbatim — every rule type references a question or scoring dimension by its stable code, not its row id, so only a cloned visibility rule's `targetId` (the one genuine UUID cross-reference in the model) ever needs remapping.

The internal `DefinitionQueryService` (`application/definition_ports.py`) is this module's public contract for Screening Runtime/Screening Evaluation to consume once wired — built now with no real caller, the same "build the query surface before the consumer exists" approach `ProviderQueryService` followed before Appointments did. It includes a `get_definition_checksum` method not literally in Agent 1's own spec but confirmed necessary by reading both sibling modules' own mock ports (`app.shared.screening_definitions.port`, `screening/infrastructure/definitions_adapter.py`) — computed on demand (SHA-256 over a canonical JSON serialisation of the published content) rather than stored, since a published version's content never changes.

**Not yet wired**: like Screening Runtime and Screening Evaluation, this module was built independently in its own session against the same spec family — swapping Screening Runtime's/Screening Evaluation's existing mocks (`app.shared.screening_definitions`, `screening/infrastructure/definitions_adapter.py`) for real calls into this module's `DefinitionQueryService` remains a deliberate follow-up once all three are stable, not something this session did.

### Screening Runtime

Assignment of a published screening version to a patient, runtime session management, and immutable response capture — Agent 2 of the three-part Screening backend module (`agent-specs/agent-2-screening-runtime-responses.md`). Assignment creation/cancellation/replacement with source-based idempotency (`sourceType`+`sourceReferenceId`+`patient`+`templateVersion`), attempt-limited session start/resume, a locale-aware runtime questionnaire endpoint that renders only currently-visible sections/questions, single/batch answer capture with per-question-type validation (choice, numeric range with soft "confirm this value" warnings, measurement, blood pressure, medication/condition/allergy lists), conditional visibility re-evaluated after every answer change (`domain/navigation.py`), file/image answers via the Documents mock, progress/completion-validation endpoints, and submission into an immutable `screening_response_snapshots` row — never exposing rule actions, thresholds, or scores to the patient, since none of that data model exists on this side of the boundary at all. A 60s scheduled loop handles assignment/session expiry and due-soon/overdue reminders.

Agent 1 (template/rule authoring) doesn't exist as a real module in this repo yet at the time this was built, so the "published definition" it would supply is a small in-memory mock (`app.shared.screening_definitions`) — the same Protocol-plus-mock pattern as `documents`/`payments`/`consultation`. Unlike those, the mock here holds structured fixture data (sections/questions/options/visibility rules) rather than just behaviour, since Agent 2's own visibility-evaluation and answer-validation engines need real structure to run against. `infrastructure/sample_definitions.py` registers one ready-to-use definition at app startup for the `.http` collection; automated tests build their own via `tests/conftest.py`'s `register_test_screening_definition`. Agent 3 (evaluation/triage) is *not* wired to consume this module's real `getResponseSnapshot` yet either — it currently runs against its own separate mock — so that integration, along with a real Agent 1, remains a follow-up wiring step once both exist for real.

### Screening Evaluation

Clinical evaluation, triage, and provider review — Agent 3 of the three-part Screening backend module (`agent-specs/agent-3-screening-evaluation-triage.md`), consuming Agent 2's submitted response snapshots and Agent 1's published rule definitions to produce explainable, policy-controlled outcomes. Owns a declarative rule engine (`domain/engine.py`, pure/framework-free: AND/OR/NOT condition groups, typed comparisons that never silently coerce, deterministic priority-ordered evaluation with stop-on-match, and most-restrictive-wins outcome resolution across `EMERGENCY → URGENT → PRIORITY → STANDARD → LOW → UNDETERMINED` and `BLOCKED → REVIEW_REQUIRED → ALLOWED → UNDETERMINED`), per-dimension scoring (SUM/MAX aggregation, configurable defaults, min/max clamping, full contribution-level explainability), emergency detection with a hard-coded safety floor (reaching `EMERGENCY` always forces `BLOCKED` booking and a required acknowledgement, regardless of what an individual rule's actions say), emergency acknowledgement with the exact guidance version stored, provider review queues/start/complete/request-more-information (automated outcomes are immutable — a completed review adds new outcome rows rather than overwriting anything, and downgrading an `EMERGENCY` priority requires the elevated `SCREENING_PRIORITY_OVERRIDE` permission plus mandatory comments), back-office search/retry/administrative-escalation (retry always supersedes into a new evaluation record, never rewrites one in place), and the read-only `getScreeningDecisionForAppointment`/`isBookingAllowed`/`isProviderReviewComplete`/`getScreeningPriority` internal query surface Appointments (or any future caller) would use — Agent 3 never writes to another module's tables. Every structural failure (missing snapshot, definition-checksum mismatch, an unsupported rule action/operator) fails safe: `UNDETERMINED` priority, a configurably restrictive booking eligibility, never a low-risk default.

Agent 1 and Agent 2 don't exist as real modules in this repo yet either, so both of Agent 3's own dependencies on them are small in-memory mocks (`infrastructure/definitions_adapter.py`, `infrastructure/responses_adapter.py`) — the same Protocol-plus-mock pattern as everywhere else in this codebase. Since there's no real `ScreeningResponseSubmitted` publisher yet, a back-office `POST .../simulate-response-submitted` endpoint stands in for it (registers a mock snapshot, then evaluates), the same role Appointments' own "simulate payment/consultation event" endpoints play for its missing dependencies; `POST .../definitions` is the equivalent stand-in for Agent 1 publishing a definition. This module is **not yet wired** to the real Screening Runtime/Screening Definitions modules built alongside it in this same session — all three exist independently today, each against its own mocks, with cross-agent wiring a deliberate follow-up once all three are stable.

**Deliberately mocked / simplified for this stage:**

| Area | What's here now | Production follow-up |
|---|---|---|
| SMS delivery | Mocked (prints to console, in-memory) — per explicit instruction, no real provider chosen yet | Wire a real adapter (Twilio, Vonage, ...) behind `core/notifications.py`'s `NotificationPort` |
| Email delivery | Mocked by default; a working SMTP adapter is included (`EMAIL_PROVIDER=smtp`) | Point `SMTP_*` at a real relay, or add a provider-API adapter (SendGrid, SES, ...) |
| Documents module | In-memory mock (`app/shared/documents`) simulating presigned uploads and instant "availability" — no real file storage/malware scanning | Implement a real Documents module behind the same `DocumentPort`; Onboarding's services don't change |
| Provider profile media | Reuses the Documents mock for upload/confirm; moderation defaults straight to `NOT_REQUIRED` since there's no real moderation pipeline to ever resolve a `PENDING` row | Implement real malware scanning / EXIF stripping / image transforms once Documents is real |
| Institution module | In-memory mock (`app/shared/institution`) recording activation calls; also stands in for confirming/rejecting Providers' institution affiliations via back-office endpoints | Implement a real Institution module behind the same port; affiliation confirm/reject would move from a back-office stand-in to Institution calling in for real |
| Payments module | In-memory mock (`app/shared/payments`); the payment *reference* shown to the patient is generated deterministically (`PAY-{appointmentNumber}`), never from the mock, so booking never needs to call out while holding a DB lock | Implement a real Payments module behind `PaymentPort`; wire its own outbox dispatcher to call Appointments' payment-completed handling the way Onboarding calls Provider/Institution today |
| Screening module | Real for "does this service require screening" (reads `provider_services.requires_pre_screening` from Providers); mocked for "is this specific response eligible" (`app/shared/screening`, defaults to eligible) | Implement a real Screening module behind `ScreeningPort` |
| Consultation module | In-memory mock (`app/shared/consultation`) for session provisioning; session start/completion have no real caller (see above) | Implement a real Consultation module; wire its own outbox dispatcher to call Appointments' consultation-event handling |
| Screening Definitions module (Agent 1, consumed by Screening Runtime) | In-memory mock (`app/shared/screening_definitions`) holding structured published-definition fixtures (sections/questions/visibility rules), not just behaviour | Point `DefinitionAdapter` at a real Agent 1 module's query service once it exists |
| Agent 1 / Agent 2 dependencies (consumed by Screening Evaluation) | In-memory mocks (`screening/infrastructure/definitions_adapter.py`, `responses_adapter.py`); a back-office `simulate-response-submitted` endpoint stands in for the missing `ScreeningResponseSubmitted` event publisher | Point both adapters at Agent 1's/Agent 2's real query services once they exist; retire the simulate endpoint in favour of the real event |
| External calendar sync (Google/Microsoft/Apple/hospital systems) | In-memory mock (`appointments/infrastructure/calendar_adapter.py`) — third-party SaaS, not another backend module, so it isn't an `app/shared/` port | Implement real OAuth account linking and provider API calls per `CalendarProviderPort` |
| Cancellation policy | One platform-wide default (free-cancellation window, late/no-show fee percentages — all in `Settings`), snapshotted onto each appointment at booking time | Providers doesn't model a per-service policy yet (no such DDL exists anywhere in its own spec); add one there and read it in `booking_service.py` instead of the default |
| Patient date of birth / dependants | Identity's `User` model has no date-of-birth column and no dependant concept, so age-restricted services are accepted rather than enforced, and only self-booking is authorised (`infrastructure/identity_adapter.py`) | Point `get_patient_date_of_birth`/`can_user_manage_patient` at a real Patients module once one exists |
| External registry verification | Mock automatic adapter + a real `MANUAL` path (matches the spec's own example) | Implement real registry adapters behind `RegistryAdapter` (`onboarding/infrastructure/registry_adapters.py`) |
| Scheduled tasks (SLA overdue, credential expiry, registration expiry reminders, slot/hold expiry, reminder dispatch, no-show evaluation, ...) | A background asyncio loop (hourly for Onboarding/Providers, 60s for Appointments given its tighter time windows), same pattern as the outbox dispatcher | Move to a real scheduler (cron, Celery beat, ...) in production |
| Rate limiting | In-process, in-memory (correct for one instance) | Swap `InMemoryRateLimiter` (`core/rate_limit.py`) for a Redis-backed one before running >1 instance |
| Outbox dispatch | Background polling task inside the same process | Swap for the real message broker once the architecture's event queue exists |
| Password breach check | Small embedded common-password blocklist | Add Have I Been Pwned k-anonymity lookup |
| Apple/Facebook login | Real signature/JWKS verification implemented, untested against live providers (no network access to test with in this environment) | Verify against real credentials in a real environment before enabling |

Everything in that table is structured behind a narrow interface specifically so the swap is localized — see each file's docstring.

---

## Configuration

All configuration is environment-driven — see [`.env.example`](.env.example) for the full list with descriptions. A few worth calling out:

- `TOKEN_HASH_PEPPER` / `MFA_ENCRYPTION_KEY` — **must** be changed from the placeholder values before running anywhere but a throwaway sandbox. `scripts/generate_jwt_keys.py` prints ready-to-use values.
- `REQUIRE_EMAIL_VERIFICATION_TO_LOGIN` — defaults to `false`. Per spec section 5.1, unverified accounts may "log in with limited access"; this codebase reflects `email_verified`/`mobile_verified` in the JWT claims for downstream endpoints to gate on, rather than blocking login outright. Flip this to `true` for a stricter policy.
- `GOOGLE_CLIENT_ID` / `APPLE_CLIENT_ID` / `FACEBOOK_APP_ID` + `FACEBOOK_APP_SECRET` — leave unset to disable that social provider (attempts return `SOCIAL_TOKEN_INVALID` with a clear message rather than a crash).

---

## Design notes

A few decisions worth knowing about if you're extending this:

- **Refresh token rotation** creates a new `user_sessions` row on every rotation (linked via `parent_session_id`/`replaced_by_session_id`, sharing a `token_family_id`), matching the schema in the spec exactly. Presenting an already-rotated token is treated as theft: the whole family is revoked and the user's `token_version` is bumped, invalidating every outstanding access token immediately.
- **Password hashing is Argon2id; everything else (refresh tokens, OTPs, recovery codes) is HMAC-SHA256** with a server-side pepper. Argon2's deliberate slowness defends low-entropy, human-chosen secrets; it adds cost with no benefit for already-high-entropy random tokens. See `application/security.py`'s module docstring.
- **The DB session commits even when a request is rejected** (`core/database.py::get_db`), as long as the rejection is an expected `AppError`. This matters: a rejected login still needs to persist the incremented failed-attempt counter and, on the 5th failure, the lockout itself — a blanket rollback-on-any-exception would silently discard that. Only genuinely unexpected exceptions roll back.
- **The transactional outbox** (`event_outbox` table) is written in the same transaction as the business change, then delivered by a background poller — never inline in the request. This guarantees "the notification must not be sent inside the database transaction" from spec section 6.2 while still never losing an event to a crash between the two. The poller starts as soon as the app process does, which can be before migrations have run (e.g. the first couple of seconds of `docker compose up`); it detects that specifically (via the Postgres `42P01`/`undefined_table` error code) and waits quietly rather than logging a stack trace on every tick.
- **The outbox dispatcher is now generic** (`app/core/outbox.py`), shared by all four modules' own `event_outbox` tables (Identity's `event_outbox`, Onboarding's `onboarding_event_outbox`, Providers' `providers_event_outbox`, Appointments' `appointments_event_outbox` — different physical tables, matching each spec's "owned tables" list, but identical polling/locking/retry logic). Each module supplies its own model and a `deliver(row, session)` callback; Onboarding's callback also handles **post-approval activation** — see below.
- **Post-approval Identity/Provider activation happens asynchronously through the outbox, not inline in the approval request** (spec 16.2 explicitly calls for this). `DecisionService.approve()` never calls Identity or Provider directly; it enqueues an event with `postApprovalAction: "ACTIVATE"`, and the outbox dispatcher (`onboarding/application/outbox_dispatcher.py`) performs the actual role transition and provider/institution activation once the approval transaction has safely committed. This is genuinely real, not mocked, for the Identity half — it calls Identity's own `IdentityCommandService.replace_role`/`assign_role`, the exact cross-module contract that service was built for.
- **Maker-checker is enforced server-side, not just via permissions** (spec 16.1). A `BACK_OFFICE_REVIEWER` role doesn't have `ONBOARDING_APPLICATION_APPROVE` at all (blocked at the permission layer), but a `BACK_OFFICE_APPROVER` *does* have both review and approval permissions — so `DecisionService._assert_maker_checker` separately checks that the approver isn't the applicant, wasn't a reviewer, and didn't review any document on this specific application, regardless of what their role permits in general.
- **Claiming an application is race-safe**, not just permission-checked. `AssignmentService.claim` uses `SELECT ... FOR UPDATE` (spec section 28's own example) so two reviewers racing to claim the same application can't both succeed — verified with a real concurrent-request test (`test_concurrent_claims_only_one_succeeds`), not just sequential calls.
- **Three of Onboarding's owned tables aren't given explicit DDL in the spec** (`onboarding_review_checklists`, `onboarding_reverification_cases`, `onboarding_application_notes` — only listed as owned in section 2.2). Each is designed to fit the surrounding spec text and flagged in `domain/models.py`'s docstrings; a fourth deviation (`onboarding_application_sections.data`) stores section field values locally since the spec permits delegating that to a Provider module that doesn't exist yet (section 8.4) — see that column's comment for the reasoning.
- **Cross-module adapters (`ProviderPortAdapter`, `IdentityAdapter`, ...) are always constructed fresh at the call site, bound to the current session — never behind a lazy global singleton.** `app/main.py` imports every module unconditionally and all tests share one FastAPI app instance, so a process-wide registered adapter would silently redirect *every* test's flow through the real implementation, not just the ones that opted in. Providers follows Identity/Onboarding's existing `_role_service(session)`-style helper pattern for this rather than introducing a new one.
- **Providers reuses Onboarding's per-applicant-type completeness pattern for provider types.** `PROVIDER_TYPE_REQUIREMENTS` (`providers/domain/rules.py`) encodes that a `DOCTOR` needs ≥1 professional registration and a *primary* speciality specifically, while a `NUTRITIONIST` needs ≥1 qualification and just *any* speciality; a provider type with no entry falls back to the stricter `DOCTOR`-style profile.
- **Two SQLAlchemy pitfalls only surfaced by testing against real Postgres, not mocks:** mutating a persistent row and serializing it in the same response needs an explicit `flush()` + `session.refresh()` first, since `onupdate`-driven columns (like `version`) are left *expired* rather than repopulated after an `UPDATE` + `flush()` — unlike `server_default` columns, which SQLAlchemy does repopulate via `RETURNING` after an `INSERT` + `flush()` (see `flush_and_refresh` in `providers/api/deps.py`). Separately, "clear the old primary, set the new one" flows against a partial unique index need an explicit repository `flush()` between the two updates, since SQLAlchemy doesn't guarantee their order within one `flush()`.
- **Query parameters don't get `CamelModel`'s automatic snake_case→camelCase treatment** — that conversion only applies to request/response bodies. Filterable query params (`?providerType=`, `?verificationStatus=`) need an explicit `Query(alias="providerType")` or they're silently ignored.
- **`ProviderPortAdapter` raises rather than silently no-ops** when Onboarding tries to activate/suspend/reinstate a user with no `providers` row. This is a defensive stance against a known, unrelated gap in Onboarding — `application_service.py::create_application` doesn't check that the caller's current role matches the requested `applicant_type` — so a bad activation attempt surfaces as a clear failed outbox row instead of silently vanishing.
- **Provider double-booking is enforced at the database level, not just in application code.** `appointments` has a Postgres `EXCLUDE USING gist (provider_id WITH =, tstzrange(start_at, end_at, '[)') WITH &&)` constraint (needs the `btree_gist` extension for the UUID equality operator class) against every "active" status — the same guarantee an application-level conflict check gives, but one that also holds under a bug or a race the application layer never checked for. `appointment_slots` gets the equivalent idempotency guarantee from a plain unique index instead (`ux_appointment_slot_identity`, using `COALESCE(location_id, '00000000...'::uuid)` since a nullable column can't participate in a unique constraint the normal way).
- **Local-to-UTC time conversion explicitly rejects ambiguous and nonexistent local times** rather than silently picking one interpretation (`infrastructure/timezone_utils.py`). An ambiguous time (the "fall back" hour, which occurs twice) is detected by comparing a datetime's UTC offset under both `fold=0` and `fold=1`; a nonexistent time (the "spring forward" hour, which never occurs) is detected by round-tripping local→UTC→local and checking the result still matches — `zoneinfo` silently normalises a nonexistent time by shifting it rather than raising, so this is the only reliable way to catch it. Verified directly against a real DST transition (`Europe/Lisbon`, 2026-03-29), not just asserted.
- **Payment/consultation "the other module calls back into us" integrations have no real caller yet, so they're exposed as back-office endpoints instead of dead code.** `PaymentEventService.handle_payment_completed`/`handle_payment_failed` and `ConsultationEventService.handle_consultation_started`/`handle_consultation_completed` are the real handling logic a future module's outbox dispatcher would call directly (mirroring how Onboarding's dispatcher already calls into Providers) — until then, `POST .../simulate-payment` and `POST .../simulate-consultation-event` under back-office let both a human and the automated test suite drive the same code path end-to-end.
- **Route-level `Idempotency-Key` handling (`app.core.idempotency`) is what actually makes slot-hold and booking creation idempotent**, not the `idempotency_key` column on `appointment_slot_holds` alone. That column still exists and is checked (spec 28.4's own DDL, and `slot_hold_service.py`'s domain-level dedup), but a hold's one-time token is only ever returned once — only its hash is persisted — so a *domain-level* replay can't hand back a token the client can actually use. The route-level cache replays the entire original HTTP response, token included, which is the only mechanism that makes a genuine retry actually succeed.
- **A repeat check-in must report "already checked in," not "check-in isn't open."** `CheckInService.check_in_patient` checks `patient_checked_in_at is not None` *before* validating the check-in window — a real bug caught by `test_duplicate_check_in_rejected`: after a successful check-in the appointment's status has already moved to `CHECKED_IN`, which isn't itself in the check-in-eligible status set, so checking the window first raised the wrong, more confusing error on the second attempt.

---

## Troubleshooting

- **`docker compose up` fails with "in 18+, these Docker images are configured to store database data in a format which is compatible with pg_ctlcluster..."**: this was a real bug in an earlier version of this repo's `docker-compose.yml` — PostgreSQL's official image changed its data directory to a version-specific path starting at major version 18, so the volume must be mounted at the parent `/var/lib/postgresql`, not `/var/lib/postgresql/data`. Already fixed here; if you still hit it, run `docker compose down -v` once (removes the volume created under the old, broken mount point) and `docker compose up --build` again.
- **`citext` / `gen_random_uuid` errors on migrate:** the migration creates the `citext` extension itself; if you're running against a Postgres without the `postgresql-contrib` package (only relevant for bare-metal installs, not Docker), install that package first.
- **`ImportError` / key errors on startup:** you likely skipped `scripts/generate_jwt_keys.py`, or `keys/jwt_private.pem` isn't where `JWT_PRIVATE_KEY_PATH` in `.env` points.
- **Tests fail with "attached to a different loop":** two known causes. First, a async-SQLAlchemy + pytest-asyncio interaction that `pyproject.toml`'s `asyncio_default_fixture_loop_scope = "session"` pin already avoids — if you've changed that, revert it. Second, and more likely if only *some* new tests fail this way: a stray `@pytest.mark.anyio` (or any `anyio`-plugin marker) on a test function. This repo uses `pytest-asyncio` with `asyncio_mode = "auto"` — async test functions need **no decorator at all** — and the `anyio` plugin (pulled in transitively) will happily also try to run a `@pytest.mark.anyio`-marked test under its own event loop, racing pytest-asyncio's for the same coroutine. Remove the marker.
