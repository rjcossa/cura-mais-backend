# API tests (VS Code REST Client)

`.http` request collections for every endpoint in this service, meant to be run
with the [REST Client](https://marketplace.visualstudio.com/items?itemName=humao.rest-client)
VS Code extension (`humao.rest-client`). Open any `.http` file and click
**Send Request** above a block, or use `Cmd+Alt+R` / `Ctrl+Alt+R`.

## Setup

1. Start the API (from `backend/`):
   ```
   make run          # or: .venv/bin/uvicorn app.main:app --reload
   ```
   It listens on `http://localhost:8000` by default.
2. `EMAIL_PROVIDER` and `SMS_PROVIDER` default to `mock` — verification
   tokens / OTP codes aren't actually emailed or texted, they're **printed to
   the uvicorn console** (see `app/core/notifications.py`). Watch that
   terminal and copy the code into the relevant request when a flow needs
   one (email verification, mobile OTP, password reset).
3. Each file starts with an `@baseUrl` variable — edit it if your server
   runs somewhere other than `localhost:8000`.

## Files

| File | Covers |
|---|---|
| [`system.http`](system.http) | Liveness / readiness checks — no auth |
| [`auth.http`](auth.http) | Registration, login/refresh/logout, email + mobile verification, password, MFA, sessions, social login |
| [`users.http`](users.http) | Current-user profile/email/mobile/deactivation + back-office user administration (roles, suspend/activate) |
| [`onboarding-applicant.http`](onboarding-applicant.http) | The applicant-facing onboarding flow: start application, fill sections, upload documents, submit, respond to info requests |
| [`onboarding-back-office.http`](onboarding-back-office.http) | The reviewer/approver flow: search applications, assign/claim, checklist, verification checks, risk flags, decisions |
| [`providers-self-service.http`](providers-self-service.http) | Provider profile, completeness, registrations, qualifications, specialities, languages, services, locations, affiliations, media, publication, and public profile lookup |
| [`providers-back-office.http`](providers-back-office.http) | Search, detail, corrections, suspend/reinstate/hide, and the institution affiliation confirm/reject stand-in |
| [`appointments-self-service.http`](appointments-self-service.http) | Provider availability rules/exceptions, public availability search, slot holds, booking, patient/provider retrieval, rescheduling, cancellation, check-in, waitlist |
| [`appointments-back-office.http`](appointments-back-office.http) | Search, detail, manual confirm/booking, provider time blocking, status correction, platform cancellation, no-show marking, and the payment/consultation webhook stand-ins |
| [`screening-runtime-self-service.http`](screening-runtime-self-service.http) | Patient screening flow: list/get assignments, start/resume a session, runtime form, answer capture (single/batch), progress, validation, submission |
| [`screening-runtime-back-office.http`](screening-runtime-back-office.http) | Internal assignment lifecycle: create (with idempotent replay), replace, cancel |
| [`screening-evaluation-self-service.http`](screening-evaluation-self-service.http) | Patient screening result + emergency acknowledgement, provider review queue/detail/start/complete/request-information, and the approved guidance-message reference lookup |
| [`screening-evaluation-back-office.http`](screening-evaluation-back-office.http) | Definition registration + response-submission simulation (Agent 1 / Agent 2 stand-ins), search, detail, retry, and administrative escalation |
| [`screening-definitions.http`](screening-definitions.http) | Agent 1 full lifecycle: create a template, author sections/questions/options, visibility rule, scoring, emergency evaluation rule, set the emergency disclaimer, submit → approve (different user) → publish → clone → retire |
| [`consultations-self-service.http`](consultations-self-service.http) | Booking-to-consultation setup, retrieval, consent, join-access/connection-check, secure messaging, attachments, and the patient-visible summary |
| [`consultations-provider.http`](consultations-provider.http) | MFA enrolment, encounter lifecycle (start/pause/resume/complete), clinical notes (draft/sign/amend), diagnoses/observations, provider-side attachments, prescription/referral/emergency-escalation orchestration, participant invitation, and recording |
| [`consultations-back-office.http`](consultations-back-office.http) | Search, operational detail, provisioning retry, forced termination, and the internal-service-token-gated presence/webhook endpoints |
| [`pharmacies-self-service.http`](pharmacies-self-service.http) | Pharmacy profile, branches, operating hours, staff assignments, listings and effective-dated prices, inventory receipt/adjustment/quarantine, the catalogue-import state machine, and the public marketplace reads |
| [`pharmacies-back-office.http`](pharmacies-back-office.http) | Pharmacy search/detail, suspend/reinstate, marketplace hide/publish, branch suspension, and listing search (including the `classification`/`recalled` filters) + moderation |
| [`prescriptions-provider.http`](prescriptions-provider.http) | Draft creation, items, validation, issuance, lineage, amendment, and cancellation |
| [`prescriptions-self-service.http`](prescriptions-self-service.http) | Patient list/get, document status, fulfilment history, pharmacy access-grant creation/list/revocation |
| [`prescriptions-pharmacy.http`](prescriptions-pharmacy.http) | Verify, review, dispense claim, dispensation, and pharmacy-scoped fulfilment history — requires a one-time Python-shell pharmacy registration, see the file's own header |
| [`prescriptions-back-office.http`](prescriptions-back-office.http) | Search, restricted detail, dispensing block/unblock, void, integrity verification, and cross-pharmacy fulfilment history |
| [`orders-customer.http`](orders-customer.http) | Checkout create/get/submit, prescription attachment, order list/detail, payment initiation, required actions, prescription allocations, seller-order and whole-order cancellation |
| [`orders-seller.http`](orders-seller.http) | Seller-order search/detail, prescription review (accept/reject), rejection, the collection fulfilment lifecycle (start → ready → collected), and seller-initiated cancellation |
| [`orders-back-office.http`](orders-back-office.http) | Search, operational detail, support timeline (required actions + cancellations + external references), the payment-webhook stand-in, and operational cancellation |
| [`nutrition-provider.http`](nutrition-provider.http) | Engagement creation/update/pause/resume, care-team membership, assessment/facts/completion, goal creation and status transitions, professional measurement recording, advisory-target calculations (BMI/BMR/TDEE/energy/macros/hydration) with review, override, and reproduction |
| [`nutrition-self-service.http`](nutrition-self-service.http) | Patient list/get own engagements, read-only goals, self-reported measurement submission/listing |
| [`nutrition-recipes.http`](nutrition-recipes.http) | Recipe authoring, ingredients and nutrient aggregation against the Food Catalogue mock, draft/publish versioning, and back-office moderation |
| [`nutrition-plans.http`](nutrition-plans.http) | Plan authoring (days, meals, items, alternatives), nutrient targets with calculation provenance, validation runs and findings, publication with supersession, withdrawal, and the allergen-conflict safety path |
| [`nutrition-back-office.http`](nutrition-back-office.http) | Search, restricted detail, and the plan-version review queue |

## Chaining requests

Requests use REST Client's named-request variables, e.g.:

```http
# @name login
POST {{apiPrefix}}/auth/login
...

###

@accessToken = {{login.response.body.$.data.accessToken}}
```

so once you send the `login` request in a file, `{{accessToken}}` is
available to every request below it **in that same file**. Run requests
top-to-bottom within a file the first time through.

## Two things you'll need to do manually

- **Registration is one-shot.** `POST /auth/register/*` requires a unique
  email/mobile number. The example values will 409 on a second run — either
  edit them or reset your local database before re-running the register
  requests. Every other flow (login, etc.) reuses whatever account already
  exists, so this only matters the first time.
- **Back-office / admin roles have no self-serve bootstrap.** There's no API
  to grant yourself `PLATFORM_ADMIN`, `BACK_OFFICE_REVIEWER`, or
  `BACK_OFFICE_APPROVER` — by design. From `backend/`, create a ready-to-use
  admin account with:
  ```
  python -m scripts.create_user --email admin@example.com --role PLATFORM_ADMIN
  ```
  (password is auto-generated and printed if you don't pass `--password`).
  Use that account's credentials in the `@reviewerEmail`/`@adminEmail`
  variables in [`users.http`](users.http) and
  [`onboarding-back-office.http`](onboarding-back-office.http). For an
  *existing* account, grant a role instead with
  `python -m scripts.assign_role --email you@example.com --role BACK_OFFICE_REVIEWER`.
  Once you have one admin account, you can also use
  [`users.http`](users.http)'s "Assign a role to a user" request to grant
  roles to other accounts through the API itself.
- **MFA codes.** `POST /auth/mfa/authenticator/enrol` returns a TOTP
  `secret`. Compute the 6-digit code from it yourself before calling
  `confirm`/`verify`, e.g.:
  ```
  python3 -c "import pyotp; print(pyotp.TOTP('PASTE_SECRET_HERE').now())"
  ```
