# Production Readiness Assessment

> **Remediation pass, 2026-08-01 (later the same day).** Seven items below are
> now **CLOSED** — P0-3, P0-4, P1-3, P1-4, P1-5, P1-6, and the unbounded-
> pagination P2 item. Each is marked inline. The reproduction commands, the
> verdict paragraph, and the "suggested sequence" section have been updated to
> match; everything not marked CLOSED is still open and still accurate.
>
> Verified after the pass: `ruff check` clean, `ruff format --check` clean,
> `alembic check` clean, **684 tests passing** (26 added by this pass).

**Audit date:** 2026-08-01
**Scope:** the whole `cura-mais-backend` repository — `backend/app`, `backend/scripts`,
`backend/tests`, Alembic migrations, packaging, Docker, and repo-level tooling.
**Audience:** the next session picking up production-hardening work.

This document supersedes `to-do-fix.md` (audit date 2026-07-22) for the items it
re-covers; see "Status of the previous audit" below for what changed.

---

## Verdict in one paragraph

The **application layer is in good shape**: 13 modules, ~84,500 lines of app code,
~18,800 lines of tests, 684 tests passing against real PostgreSQL, consistent
architecture (modular monolith, per-module domain/application/infrastructure/api
layering, transactional outbox, optimistic locking, append-only audit trails with
DB-trigger immutability, BOLA-resistant object-level authorization). **What is not
production-grade is everything around it**: every external integration is an
in-memory mock, there is no CI/CD, the runtime is architecturally single-instance,
and there is no observability, secrets management, or backup/restore story. None
of this is hidden — the codebase documents its own mocks honestly — but it means
the current state is a **feature-complete-ish prototype**, not a deployable
system.

*Updated after the 2026-08-01 remediation pass: the two automated quality gates
(`alembic check`, `ruff check`) now **pass**, joined by `ruff format --check`.
They are green but still unenforced — P0-1 (CI) is what stops them rotting
again, and remains the highest-leverage open item.*

**The single biggest gap is not code volume — it is that no real money moves, no
real message is sent, and no real file is stored.** Payments, SMS, and Documents
are all mocks.

---

## How to reproduce the current state

```bash
cd backend
export PATH="/opt/homebrew/opt/libpq/bin:$PATH"   # required for pytest on this machine
.venv/bin/alembic upgrade head              # ✓ applies clean
.venv/bin/alembic check                     # ✓ clean (was: 2 drift items — P0-3)
.venv/bin/ruff check app scripts tests      # ✓ clean (was: 3,317 violations — P0-4)
.venv/bin/ruff format --check app scripts tests  # ✓ clean (formatter now the gate)
.venv/bin/python -m pytest tests/ -q        # ✓ 684 passed (~9 min)
```

`make check` runs the three fast gates (lint + format + migration drift) in one
command; `make fmt` applies the formatter.

Running the app or the migrations locally now requires two Fernet keys in
`.env` — `CONSULTATION_CONTENT_ENCRYPTION_KEY` and
`NUTRITION_CONTENT_ENCRYPTION_KEY`. See `.env.example`; the `CHANGE_ME`
placeholders are deliberately *not* valid Fernet input.

---

## Status of the previous audit (`to-do-fix.md`, 2026-07-22)

| Item | Then | Now |
|---|---|---|
| TODO-01 — `fk_screening_current_published_version` drift | Open | **Resolved.** No longer reported by `alembic check`. |
| TODO-02 — Ruff lint gate | 1,941 violations | **Worse: 3,317 violations.** The gate has never been enforced, so it degrades with every session. |
| Test bootstrap portability | Open | Unverified this audit. |

The lesson from TODO-02 is the argument for P0-1 (CI): a quality gate nobody runs
automatically is a gate that silently rots.

---

## P0 — Blockers (must be closed before any production deployment)

### P0-1 · No CI/CD pipeline exists at all

There is no `.github/`, no pipeline definition, no automated gate anywhere in the
repo. Every check is manual and, in practice, skipped — which is exactly how
Ruff got from 1,941 to 3,317 violations.

**Do:** add a pipeline that runs, on every PR, against a real PostgreSQL service
container: `alembic upgrade head` → `alembic check` → `ruff check` → `pytest`
(with coverage threshold) → dependency vulnerability scan → image build. Make it
required to merge. This is the highest-leverage single item in this document
because it is what keeps every other item from regressing.

### P0-2 · Every external integration is an in-memory mock

13 shared ports under `app/shared/*/port.py`, almost all mock-only:

| Port | Consumers | Production impact of it being a mock |
|---|---|---|
| `payments` | Appointments, Orders | **No real money moves.** Orders reaches `CONFIRMED` and Appointments confirms bookings off a fake payment. |
| `documents` | Onboarding, Pharmacies, Prescriptions, Screening Runtime, Providers | **No real file storage, no malware scanning, no EXIF stripping.** Uploads instantly self-report `AVAILABLE`. |
| SMS (`core/notifications.py`) | Identity, Onboarding, Appointments, Consultations, Prescriptions, Screening | **No OTP or reminder ever reaches a phone.** Prints to stdout. |
| `medical_records` | Consultations | Signed clinical notes are handed to a mock; nothing reaches a real health record. |
| `medication_catalogue` | Prescriptions, Pharmacies | 3 hard-coded fixture medicines back the entire prescribing/dispensing surface. |
| `food_catalogue` | Nutrition | Fixture foods back recipe nutrient/allergen aggregation. |
| `clinical_safety` | Prescriptions | **Drug-interaction / allergy checking is fake.** Highest clinical risk on this list. |
| `institution`, `referrals`, `provider`, `prescriptions`, `screening`, `screening_definitions` | various | Cross-module stand-ins, several now superseded by real modules (see P1-4). |

Email is the sole exception: `SmtpEmailAdapter` is real (set `EMAIL_PROVIDER=smtp`).

**Do:** decide per port whether it becomes a real module in this monolith, a real
external SaaS adapter, or stays mocked for launch scope. At minimum, Payments,
Documents, SMS, and Clinical Safety must be real before handling patients or
money. The ports are narrow by design, so each swap is localized — that part of
the architecture is sound.

### P0-3 · ~~`alembic check` fails~~ — **CLOSED 2026-08-01**
**Resolved.** Both drift items are gone and `alembic check` is clean:

1. `alembic/env.py` now passes an `include_object` hook to both
   `context.configure()` calls, excluding `HAND_MAINTAINED_INDEXES` from
   autogenerate comparison. `ux_nutrition_open_engagement_scope` is the sole
   entry; add to that set only for objects declarative SQLAlchemy genuinely
   cannot express.
2. `alembic/versions/c4b1e07a92f3_pharmacy_order_inventory_reservation_fk.py`
   creates `fk_pharmacy_order_inventory_reservation` for real. The FK was
   chosen over deleting the dormant models: it is non-destructive, reversible,
   and restores the guarantee the model always claimed. Both tables are empty,
   so nothing could violate it. The dormant models remain — explicitly
   documented as such in `pharmacies/domain/models.py` — so *deleting* them is
   still an open (optional) cleanup.

The recurring hand-strip tax on every future migration is paid off.

*The original finding, kept for context:*

Two items reported:

1. **`ux_nutrition_open_engagement_scope` — "removed index" on `nutrition_engagements`.**
   Self-inflicted and recent: this index is created by raw SQL in
   `alembic/versions/10a93276c24b_nutrition_module_schema.py` (its `COALESCE(...)`
   expression can't be expressed via SQLAlchemy's declarative `Index()`), so it
   exists in the database with no model counterpart and autogenerate proposes
   dropping it. **A future `--autogenerate` run would silently generate a
   migration that deletes a live uniqueness constraint.**
   **Fix:** add an `include_object`/`include_name` hook in `alembic/env.py` that
   excludes this index name from autogenerate comparison (standard Alembic
   pattern for hand-maintained expression indexes).

2. **`fk_pharmacy_order_inventory_reservation` on `pharmacy_orders` — "added foreign key".**
   Long-standing pre-existing drift on Pharmacies' dormant cart/order schema: the
   model declares the FK with `use_alter=True` but the original Pharmacies
   migration never created it. Three separate migrations (Orders ×2, Nutrition ×1)
   have now each hand-stripped this artifact from their autogenerate output — a
   recurring tax that should be paid off once.
   **Fix:** either add the FK in a dedicated migration, or delete the dormant
   `MarketplaceCart`/`PharmacyOrder`/`PharmacyInventoryReservation*` models
   entirely (they have no repository or service and are superseded by the Orders
   module — see P1-4).

Until both are closed, `alembic check` cannot be a CI gate, and autogenerate
output cannot be trusted without manual review.

### P0-4 · ~~Ruff lint gate fails — 3,317 violations~~ — **CLOSED 2026-08-01**
**Resolved.** `ruff check app scripts tests` reports **0 violations**, and
`ruff format --check` is clean.

How, and the one judgement call worth knowing about: `line-length` was raised
110 → **120** and **`ruff format` was adopted as the formatter**. 110 was
fighting the house style — the median over-length line was 121 characters, and
E501 alone accounted for 3,050 of the 3,317. Reflowing that many lines by hand
would have been a large, risky, and above all *unrepeatable* diff. A formatter
is repeatable, which is the actual fix: the gate degraded from 1,941 to 3,317
precisely because it needed human effort to hold.

The mechanical steps were: `--fix` (imports, unused), `--unsafe-fixes` for
UP042 (`(str, Enum)` → `StrEnum`, verified safe first — no `str()`/f-string
interpolation of an enum member exists anywhere in the codebase, so the one
behavioural difference could not bite), `ruff format`, then 33 hand-fixed lines
the formatter cannot split (long string literals, converted to implicit
concatenation). 330 files reformatted; no semantic change.

`make lint` now runs check + format-check; `make fmt` applies. Wire both into
CI with P0-1.

*The original finding, kept for context:*

```
E501 (line too long) dominates; also I001, UP042, UP037, F401, UP007, B011, F841.
20 auto-fixable; 247 more with --unsafe-fixes.
```

Mostly cosmetic, but `F401`/`F841`/`B011` are correctness-adjacent, and the
volume makes the gate unusable — which is why it was never enforced.

**Do:** one mechanical cleanup commit (`ruff check --fix`, then `--unsafe-fixes`
reviewed, then bulk-format long lines), then wire into CI as a required check.
Consider raising `line-length` if 110 is fighting the house style.

### P0-5 · The runtime is architecturally single-instance

Three separate mechanisms assume exactly one process:

- **Rate limiting** (`app/core/rate_limit.py`) is in-memory per process. With N
  replicas the effective limit is N× the intended one — login brute-force and OTP
  throttling are proportionally weakened. Already flagged in that file's own
  docstring.
- **Scheduled tasks** — 7 modules run background `asyncio` loops
  (`app/modules/*/application/scheduled_tasks.py`). **Only Orders uses row-level
  locking**; the rest have no `skip_locked`, advisory lock, or leader election. With
  N replicas, every reminder/expiry/no-show sweep fires N times → duplicate
  notifications, duplicated fee charges, racing state transitions.
- **Outbox dispatchers** — 13 loops, one per module. These *do* use
  `with_for_update(skip_locked=True)` (`app/core/outbox.py`) and are safe to run
  concurrently. This is the pattern the scheduled tasks should follow.

**Do:** Redis-backed rate limiter; leader election or advisory locks for scheduled
tasks (or extract them to a separate singleton worker deployment); keep outbox
dispatchers as-is.

### P0-6 · `docker-compose.yml` is development-only and cannot ship

```yaml
volumes: [".:/app"]                       # bind-mounts source into the container
command: "... uvicorn --reload"           # dev autoreload
command: "alembic upgrade head && seed && uvicorn ..."  # migrations in app start
POSTGRES_PASSWORD: health_platform_dev    # hard-coded weak credential
adminer: ports ["8080:8080"]              # DB admin UI exposed
```

Running migrations inside the app's start command breaks the moment there is more
than one replica (concurrent `alembic upgrade` on the same database).

**Do:** production compose/Kubernetes manifests with migrations as a separate
init job/step, no source mount, no `--reload`, no Adminer, secrets injected, plus
resource limits, restart policy, and readiness/liveness probes wired to the
existing `/health` and `/health/ready`.

### P0-7 · No observability: no metrics, no tracing, no error tracking

`grep` for prometheus/opentelemetry/sentry/statsd across `app/` and
`requirements.txt` returns **nothing**. What exists is structured logging
(`app/core/logging_config.py`, with a genuinely good secret-redaction filter) and
an `X-Request-ID` header. There is:

- no metrics endpoint or collection,
- no distributed tracing,
- no error aggregation,
- no alerting,
- no dashboards,
- no SLO definitions.

Every module spec in this repo mandates these (e.g. Nutrition spec §29). There is
even a comment marking the intended hook point:
`app/core/middleware.py:56` — `_ = time.perf_counter() - start  # hook point for latency metrics/logging`.

**Do:** OpenTelemetry instrumentation (FastAPI + SQLAlchemy + asyncpg
auto-instrumentation gets most of it), a `/metrics` endpoint, error tracking, and
alerts on: outbox backlog depth and `FAILED`/`DEAD_LETTER` rows, scheduled-task
failures, auth failure rate, 5xx rate, DB pool saturation, migration drift.

### P0-8 · No secrets management

`validate_for_production()` (`app/core/config.py:265`) is a good guard — it refuses
to boot in production while `token_hash_pepper`, `mfa_encryption_key`,
`consultation_content_encryption_key`, or `internal_service_token` still carry
their `CHANGE_ME` defaults. But:

- it does **not** cover the database password, JWT signing keys, or SMTP credentials;
- JWT keys are loose files on disk (`backend/keys/*.pem`), with no rotation path;
- there is no KMS/Vault/Secrets-Manager integration — everything is env vars;
- there is no key-rotation procedure for the Fernet keys, and re-keying encrypted
  clinical content has no migration path at all.

Hygiene that *is* correct and verified: `backend/keys/` and `.env` are gitignored
and **not** tracked by git; no secret is committed.

### P0-9 · Prescription signing is HMAC, not a digital signature

`app/shared/signing/port.py` provides `HmacSigningAdapter` keyed off
`token_hash_pepper`. That proves integrity against outsiders but provides **no
non-repudiation** — anyone with the server pepper can mint a "signed" prescription,
and a prescriber cannot be cryptographically bound to their own issuance. For a
regulated e-prescribing artifact this is very likely a legal blocker in any
jurisdiction that recognises electronic prescriptions.

**Do:** confirm the regulatory requirement for Mozambique (and any other launch
market), then implement per-prescriber asymmetric signing (PKI/HSM-backed) behind
the existing port.

---

## P1 — High priority

### P1-1 · Test coverage below the specs' own bar; whole test categories missing

Last recorded coverage: **67.8%** (from the checked-in `.coverage`; stale, treat as
indicative). Specs across modules ask for 85–90% branch coverage plus 100%
decision-path coverage on authorization/consent/safety/state-transition branches.

Entirely absent test categories that the specs explicitly require:

- **Security tests** — BOLA/cross-tenant sweeps exist ad hoc per module but there
  is no systematic suite; no privilege-escalation, input-fuzzing, or
  sensitive-data-leakage tests.
- **Concurrency/race tests** — only `test_idempotency_race.py` exists.
- **Load/performance tests** — none. No baseline for any spec's latency targets.
- **Chaos/dependency-failure tests** — none.
- **Restore/replay tests** — none.
- **Contract tests** for API/event schemas — none.

### P1-2 · No backup, restore, or disaster-recovery procedure

No documented backup schedule, no tested restore, no RPO/RTO targets, no
point-in-time-recovery configuration, no runbooks. For a system holding clinical
records and prescriptions this is as important as any feature. The specs list
operational runbooks (provider suspension, consent withdrawal, food recall,
critical allergy, safety-service outage, outbox backlog, restore/replay) as
deliverables; none exist.

### P1-3 · ~~Nutrition and Orders outbox dispatchers are silent no-ops~~ — **CLOSED 2026-08-01**
**Resolved.** Both `_deliver` implementations are real, following
Appointments' dispatcher as the template.

- **Orders** maps 19 customer-facing event types to a template code and
  channel. Recipient resolution walks `customerUserId` → `orderId` →
  `sellerOrderId`→`orders.customer_user_id`, so services need not denormalise
  the recipient into every payload.
- **Nutrition** has two audiences: patient-facing events resolve
  `engagementId` → `engagement.patient_id`; recipe moderation outcomes resolve
  `recipeId` → `template.owner_user_id`.

Audit/projection rows still deliver nothing — but now by an explicit table
lookup that misses, not by a function that ignores its argument. Six tests
cover delivery, cross-payload recipient resolution, and the deliberate silence.

Still true: seller-facing notifications are not delivered (a seller is an
institution, not a `users` row — needs its own design decision), and
`get_sms_adapter()` remains a stdout mock (P0-2).

*The original finding, kept for context:*

`app/modules/nutrition/application/outbox_dispatcher.py` and
`app/modules/orders/application/outbox_dispatcher.py` both have
`async def _deliver(...): return None`. Rows are written and marked `PROCESSED`
without anything happening. Same for `pharmacies` and `screening_definitions`
(documented as intentional — those modules emit only audit/projection rows).

For Orders and Nutrition this means **no customer or patient is ever notified** of
order placement, payment, confirmation, plan assignment, or a safety concern. The
other 9 modules have real delivery wired to the notification adapters.

### P1-4 · ~~Stale mocks now shadowed by real modules~~ — **CLOSED 2026-08-01**
**Resolved — this was the security-relevant one.**

- **Appointments' screening gate.** `MockScreeningAdapter` is *deleted*, not
  merely unwired, so it cannot be reintroduced by accident.
  `appointments/infrastructure/screening_adapter.py` answers from real
  `screening_evaluations` rows: `completed` from `status == 'COMPLETED'`,
  `eligible` from `booking_eligibility == 'ALLOWED'`. Evaluations belonging to
  another patient, or scoped to another service, report `exists=False` so the
  caller cannot enumerate screenings it may not see. Seven tests cover the
  gate; every one of them passes trivially against the old mock, which is
  exactly the point.
- **Screening Evaluation's response snapshots.** `api/deps.py` now wires
  `CompositeResponseSnapshotAdapter`: real `screening_runtime` snapshots first,
  the in-memory registry only as a fallback for ids Screening Runtime has never
  seen. Real data always wins, so a simulated snapshot can no longer shadow a
  real patient's answers. The registry survives only for the back-office
  `simulate-response-submitted` stand-in and for `create_follow_up_assignment`,
  which still has no real implementation (documented in the adapter).
- **Pharmacies' dormant schema** is documented rather than deleted; the FK
  drift it caused is fixed (P0-3). Deleting it remains optional cleanup.

*The original finding, kept for context:*

Several ports are still wired to mocks even though the real module now exists —
these are wiring tasks, not build tasks:

- **Screening**: `app/shared/screening/port.py`'s `MockScreeningAdapter` still
  backs Appointments' eligibility check, even though `screening`,
  `screening_runtime`, and `screening_definitions` are all real modules now. The
  mock defaults every response to "complete and eligible" — i.e. **screening
  gating is currently a no-op in booking.**
- **Screening Evaluation** consumes its own mock response-snapshot adapter
  (`screening/infrastructure/responses_adapter.py`) rather than
  `screening_runtime`'s real snapshots; its docstring still claims Agent 2
  "doesn't exist," which is now false.
- **Pharmacies' dormant schema** — `MarketplaceCart`, `PharmacyOrder`,
  `PharmacyInventoryReservation*` are migrated but have no repository or service
  and are superseded by the Orders module. Dead schema that has already misled
  multiple sessions (and causes P0-3 item 2). Delete or explicitly document.

### P1-5 · ~~Encrypted-at-rest columns holding plaintext~~ — **CLOSED 2026-08-01**
**Resolved for the three Nutrition columns — they are now genuinely
encrypted, not renamed.**

`nutrition/infrastructure/crypto.py` adds `NutritionContentCipher` (Fernet,
keyed by the new `nutrition_content_encryption_key` setting, which is in
`_PRODUCTION_REQUIRED_SECRETS` so `validate_for_production()` guards it). The
three columns became `BYTEA`; migration `e5f28c1b60a7` converts them and
encrypts existing rows in place rather than discarding clinical free-text, and
`downgrade()` decrypts back. Tests assert the stored bytes are a Fernet token,
that the plaintext does not appear in them, and that an absent value stays SQL
`NULL` rather than becoming the ciphertext of an empty string.

`order_parties.contact_snapshot_encrypted` is left as-is: it is `LargeBinary`
and has never been written, so there is no plaintext to protect. It stays
documented as unpopulated — encrypt it when the writer is built.

**Caveat carried forward:** this is a single static key from config, not
KMS/envelope encryption, and re-keying existing rows still has no migration
path — the same limitation Consultations documents (P0-8).

*The original finding, kept for context:*

Columns named `*_encrypted` that store unencrypted text because no key is
provisioned for that module:

- `nutrition_engagements.closure_comments_encrypted`
- `nutrition_assessments.interpreted_summary_encrypted`
- `nutrition_goals.description_encrypted`
- `order_parties.contact_snapshot_encrypted` (always NULL today)

Consultations does this correctly (`consultation_content_encryption_key`). The
naming is actively dangerous: a reader reasonably assumes protection that isn't
there. Either encrypt them or rename the columns.

### P1-6 · ~~`/docs`, `/redoc`, and `/openapi.json` are publicly exposed~~ — **CLOSED 2026-08-01**
**Resolved.** `create_app()` sets all three to `None` when
`settings.is_production`, and keeps them otherwise (they are how the `.http`
collection is driven). `scripts/export_openapi.py` calls `app.openapi()`
directly, so schema export still works with the route disabled — covered by a
test.

*The original finding, kept for context:*

`create_app()` never sets `docs_url`/`redoc_url`/`openapi_url`, so the complete
API surface — every back-office and internal endpoint — is anonymously browsable.

**Do:** disable in production or put behind authentication/IP allow-list.

---

## P2 — Medium priority

- **No CSP.** `RequestContextMiddleware` sets `X-Content-Type-Options`,
  `X-Frame-Options`, `Referrer-Policy` and (since 2026-08-01)
  `Strict-Transport-Security` — but no Content-Security-Policy. Partly a gateway
  concern; for a JSON API the payoff is smaller than HSTS's, but it is still
  missing.
- ~~**Unbounded pagination on 6 endpoints**~~ — **CLOSED 2026-08-01.** All six
  now carry `Query(ge=..., le=...)` bounds (100 for the five list endpoints, 200
  for consultation messages, matching the caps the other ~14 paginated endpoints
  already used). `?size=1000000` returns 422 instead of attempting the read.
- ~~**No HSTS**~~ — **CLOSED 2026-08-01.** `RequestContextMiddleware` now sends
  `Strict-Transport-Security: max-age=63072000; includeSubDomains; preload` in
  production only (sending it over plain-HTTP local dev would pin `localhost` to
  HTTPS in the developer's browser). **CSP is still absent** — see below.
- **No request body size limit** in the app (gateway-dependent).
- **No dependency vulnerability scanning, no SBOM, no lock file.**
  `requirements.txt` pins exact versions (good) but without hashes, and nothing
  scans them.
- **`Dockerfile` installs with `--break-system-packages`** into the system Python
  rather than a venv, and keeps `build-essential` in the final image (no
  multi-stage build) — larger image, larger attack surface.
- **`.git 2/`** — an empty stray directory at the repo root from iCloud sync
  conflict. Harmless but should be removed; the repo living in iCloud Drive at all
  is a risk for a git working tree.
- **`X-Forwarded-For` is trusted unconditionally** (`app/core/middleware.py:68`).
  Correct behind a trusted gateway, spoofable if ever directly exposed — and
  client IP feeds audit records and rate-limit identity.
- **13 outbox polling loops + 7 scheduled-task loops in one process**, each with
  its own DB session, all polling every 2–60s. Wasteful; worth consolidating.
- **No API versioning strategy** beyond the `/api/v1` prefix — no deprecation
  policy or version negotiation.
- **Coverage config** — `pytest-cov` is installed but no threshold is enforced.

---

## Functional completeness by module

Each module has its own detailed handoff doc; this is the summary. "Complete"
means against that module's own spec, not against production readiness.

| Module | State | Largest remaining gap |
|---|---|---|
| Identity | Broadly complete | Password breach check is a small embedded blocklist, not HIBP; Apple/Facebook login unverified against live providers |
| Onboarding | Broadly complete | Registry verification adapters are mocks |
| Providers | Broadly complete | Institution affiliation confirm/reject is a back-office stand-in |
| Appointments | Broadly complete | Screening eligibility gate is a no-op mock (P1-4); external calendar sync mocked |
| Screening ×3 | Built, **not wired to each other** | Cross-agent wiring; evaluation runs on its own mocks |
| Consultations | Broadly complete | Real-time provider is mocked |
| Prescriptions | Broadly complete | Signing is HMAC (P0-9); clinical safety checking is mocked |
| Pharmacies | Sections 11-13, 16 built | Cart/checkout/order/fulfilment (14-15, 16.7-16.10) never built — superseded by Orders |
| Orders | Iterations 1-4 of 7 | No returns/disputes/sagas, no `DELIVERY` mode, no substitution/requote, no standalone refunds, no chargebacks |
| Nutrition | Iterations 1-3 of 8 | **No plan authoring at all** (Iteration 4) — and plans are the module's entire point; then publication/assignment, meal logging, adherence, progress reviews, safety flags, referrals |

**Nutrition is the least complete relative to its purpose**: it can run engagements,
assessments, goals, measurements, calculations, and recipes, but cannot yet produce
the nutrition *plan* those all exist to feed.

Cross-cutting functional gaps: no Consent module or port (Nutrition stores a
consent reference it never validates); no Patients module (no date of birth, no
dependants/guardians anywhere — every module degrades around this); no
Notifications module; no Medical Records module.

---

## Suggested sequence for the next session

Ordered to make each step protect the next.

1. ~~Stand up CI, fix `alembic check`, Ruff cleanup, wire the stale mocks~~ —
   **steps 1-4 of the original sequence are done except CI itself.** All three
   gates are green (`make check` runs them), and the mocks are wired. What
   remains from this group is **P0-1: put the gates in CI.** That is now a
   small job — the gates already pass, so the pipeline starts green rather than
   needing a cleanup campaign first — and it is still the highest-leverage
   single item in this document, because it is what stops the rot recurring.
2. **Make the runtime multi-instance-safe** (P0-5): Redis rate limiter + advisory
   locks on scheduled tasks. Do this before any horizontal scaling.
3. **Production deployment manifests** (P0-6) with migrations as a separate step.
4. **Observability baseline** (P0-7): OpenTelemetry + `/metrics` + error tracking
   + the alert list above.
5. **Then the big external integrations** (P0-2), in commercial priority order —
   most likely Payments → Documents → SMS → Clinical Safety.
6. **Secrets management and key rotation** (P0-8), and resolve the prescription
   signing question with legal/regulatory input (P0-9) — start that conversation
   early, since it may gate launch independently of engineering.
7. **Backup/restore/DR + runbooks** (P1-2), and raise coverage toward the specs'
    bar with the missing security/concurrency/load suites (P1-1).

Feature work (Nutrition Iteration 4+, Orders returns/disputes, Pharmacies
fulfilment) is **not** on this list. It is genuinely valuable and well-documented in
each module's handoff, but none of it moves the system closer to being safely
operable — and shipping more features onto an unmonitored, unbacked-up,
single-instance runtime with mocked payments increases risk rather than value.

---

## What is genuinely good (don't regress it)

Worth stating, both to calibrate the list above and to protect these properties:

- **Consistent, disciplined architecture** across 13 modules — the layering rule
  and the per-module port/adapter boundary are followed everywhere.
- **Transactional outbox** with correct `skip_locked` concurrency and retry/
  dead-letter handling.
- **Optimistic locking** (`version_id_col`) on every mutable aggregate, with
  `If-Match` plumbed through the API.
- **Append-only audit and status history** protected by DB triggers, not just
  application code.
- **Object-level authorization** (BOLA resistance) implemented per module, with
  404-not-403 for inaccessible resources to prevent enumeration.
- **Secret hygiene in logging** — `RedactSensitiveFieldsFilter`, and mock
  notification adapters deliberately bypass `logging` so raw OTPs never enter the
  log stream.
- **Real-PostgreSQL integration testing** throughout — no mocked database layer.
- **Genuinely excellent inline documentation.** Every deviation from spec is
  recorded at the point of deviation with its rationale. This audit was possible
  in one session almost entirely because of those docstrings and handoff docs.
