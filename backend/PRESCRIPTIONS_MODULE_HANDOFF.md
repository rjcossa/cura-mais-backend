# Prescriptions Module — Handoff

**Date:** 2026-07-24 (session 1), updated 2026-07-25 (session 2), updated 2026-07-26 (session 3, from the Pharmacies side)
**Spec source:** `/Users/rjcossa/Downloads/health-platform-prescriptions-backend-specification.md` (6,104 lines)
**Status:** Full module built end-to-end (all 8 spec iterations) and wired into the app. Session 2 closed out three of session 1's four top-priority follow-ups (Consultations integration, pharmacy-directory HTTP registration, medication-recall handling) and widened test coverage. Session 3 closed the pharmacy-mock gap for real — see §0a. **Full-suite regression: 577 passed, 0 failed** (see §12). Test coverage is wider than session 1 but still not exhaustive against spec §27's ~150 scenarios — see §7.13.

---

## 0b. Session 4 update (2026-08-02) — fulfilment reads, and a real status bug

A cross-module session working the four handoffs' outstanding lists (see
`OUTSTANDING_WORK_REPORT_2026-08-02.md`). Three things changed here. **No
migration, no new permission code, no new setting** — the two permissions
this needed (`PRESCRIPTION_FULFILMENT_READ_SELF`,
`PRESCRIPTION_FULFILMENT_READ`) were declared and seeded in session 1 and
had been unreachable ever since.

1. **A real bug: unblocking erased dispensing history.**
   `BackOfficeService.unblock_dispensing` set `fulfilment_status` to
   `NOT_DISPENSED` unconditionally — literally `new_status =
   "NOT_DISPENSED" if items else "NOT_DISPENSED"` — and
   `RecallService.lift_recall` copied it (§7.8 flagged the copy but not
   its severity). Unblocking a *partially dispensed* prescription therefore
   announced that nothing had been dispensed, while its balances still
   said otherwise. Every existing test blocked a prescription that had
   never been dispensed, where the wrong answer and the right one coincide.

   Fixed by extracting the rule `DispensingService` already had into
   `application/fulfilment_status.py::derive_fulfilment_status` — a pure
   function over the balance counters, following
   `app.modules.orders.application.parent_status`'s precedent — and calling
   it from all three sites. `BackOfficeService` and `RecallService` each
   gained an `ItemBalanceRepository` constructor argument (wired in
   `api/deps.py`).

2. **Patient fulfilment history (§7.10) and dispensation reads (§7.11) —
   both closed.** New `application/fulfilment_query_service.py` +
   `api/dto.py`, and one shape served to three audiences:
   - `GET /patients/me/prescriptions/{id}/fulfilments` — spec 12.8, the
     documented scope cut from session 1.
   - `GET /pharmacy/prescriptions/{id}/fulfilments?pharmacyId=...` — spec
     13.10, dispensations filtered to that pharmacy.
   - `GET /back-office/prescriptions/{id}/fulfilments` — unscoped, for
     dispute investigation.

   Remaining quantity comes from the balance counters, never from
   re-summing dispensation items: the balance is the row the concurrency
   control protects, and re-summing would be a second, unlocked opinion of
   the same number.

3. **The pharmacy-facing read takes two gates, not one**, and the second
   one was added *because writing the test exposed the hole*: `pharmacyId`
   is caller-supplied, so `require_pharmacy_access` checks both that the
   caller is an active PHARMACIST at that pharmacy (via `PharmaciesAdapter`)
   **and** that the pharmacy holds a live access grant on the prescription.
   Checking only the grant would have let anyone holding
   `PRESCRIPTION_FULFILMENT_READ` name a competitor's pharmacy id and read
   its dispensing activity. Both failures return
   `PRESCRIPTION_NOT_FOUND`, never 403.

**Tests:** new `tests/test_prescriptions_fulfilment.py`, 10 tests (1 pure
unit test of the derivation, 3 on status restoration, 6 on the endpoints
including both BOLA paths). `_create_issued_prescription` gained an
`authorised_fills` keyword (default 1, unchanged behaviour) so a two-
pharmacy scenario is expressible.

§7.8's "worth fixing in the same pass" note and §7.10/§7.11 are all closed;
§11's priority list is renumbered at the bottom of this document.

---

## 0a. Session 3 update (2026-07-26) — read this first if anything below mentions the pharmacy mock

This session was actually a **Pharmacies-module handoff continuation** (see `backend/PHARMACIES_MODULE_HANDOFF.md`) that also closed Pharmacies' own last open integration gap: Prescriptions' pharmacy checks used to run against `app.shared.pharmacy.port.MockPharmacyAdapter`, an in-memory stand-in. **That mock, the HTTP directory-registration router built around it in session 2 (§0.2 below), and the `app/shared/pharmacy/` package itself are all now deleted** — everything in this document that references any of them describes removed code, kept here only as historical context for *why* things were built that way, not as a description of current state.

What replaced it: `app/modules/prescriptions/infrastructure/pharmacies_adapter.py::PharmaciesAdapter` — a real, session-scoped adapter calling directly into the real Pharmacies module's repositories (`app.modules.pharmacies.infrastructure.repositories`), same "real module-to-real module call, no shared port" precedent `ConsultationsAdapter` already set for Consultations. Wired into `api/deps.py`'s `get_pharmacy_review_service`/`get_dispensing_service` (via a new `_pharmacies_adapter(db)` helper) and `application/scheduled_tasks.py`'s dispense-claim-expiry job — the only two places `get_pharmacy_adapter()` was ever called.

One **behavioral change**, not just a plumbing swap: `is_pharmacist_authorised` now checks that the staff assignment's `assignment_role == "PHARMACIST"` specifically, not "any active staff assignment at that pharmacy/branch" (all the mock could ever express, having no role model at all). A `CUSTOMER_SUPPORT`/`INVENTORY_MANAGER`/etc. staff member can no longer pass as a pharmacist for `create_review`/dispensing-claim purposes — this is the correct behavior per spec 30.4's own test list ("warehouse staff cannot review a prescription"), not a regression, but flag it if anything downstream assumed the looser mock behavior.

Consequences for anything below that still mentions the old mock/router:
- §0.2, §2.1.6's `app.shared.pharmacy.port` bullet, §2.2's "Pharmacy" row, §4/§4a's `pharmacy_directory_routes.py`/`app/shared/pharmacy/port.py` entries, §5a's related bullets, §7 item 2, and the `.http` file notes in §5a all describe **removed** code/gaps now.
- `tests/test_prescriptions_lifecycle.py::_register_pharmacy` no longer calls the mock — it inserts real `Pharmacy`/`PharmacyBranch`/`PharmacyStaffAssignment` rows directly (same "build fixtures directly, skip onboarding" shortcut `tests/test_pharmacies_module.py`'s own `_bootstrap_pharmacy` uses) and now takes `session_factory` as its first argument.
- `tests/test_prescriptions_lifecycle_extra.py::test_pharmacy_directory_registration_endpoint` was replaced with `test_pharmacies_adapter_reflects_real_pharmacy_branch_and_staff_state`, which exercises `PharmaciesAdapter` directly against real rows, including the two cases the old mock could never express: a non-active branch, and an active-but-non-pharmacist staff member.
- `PRESCRIPTION_PHARMACY_DIRECTORY_MANAGE` (the permission code gating the removed router) was **left in place** in `identity/domain/enums.py`/`seed_roles_permissions.py` rather than removed — it's dormant, not wrong, and removing a seeded permission code from those two heavily-shared, concurrently-edited files carried more cross-session risk than leaving one unused code behind.

See `PHARMACIES_MODULE_HANDOFF.md` for everything else this session did on the Pharmacies side (unrelated to this module).

---

## 0. Session 2 update (2026-07-25) — read this first

Session 1 left four outstanding priorities (old §11). This session resolved three of them and made real progress that changed some session-1 design assumptions — **read this section before trusting anything below it that talks about "not yet built."**

1. **Consultations↔Prescriptions integration (old §2.1.11) — resolved.** `app.modules.prescriptions.infrastructure.consultation_prescription_adapter.ConsultationPrescriptionAdapter` is a real `PrescriptionPort` implementation, wired into `consultations/api/deps.py` in place of `MockPrescriptionAdapter`. It creates a **real** `prescriptions` DRAFT row from a consultation's free-text medication lines — no catalogue-matching is attempted (a real risk, not a convenience); the free text is preserved verbatim in `internal_prescriber_notes` and the draft has **zero items** until a prescriber opens it in the Prescriptions module and adds real structured items themselves. See §2.1.11 below (rewritten) for the full rationale and the one behavioral consequence: **encounter-eligibility validation is now real**, so a consultation must be `IN_PROGRESS`/`PAUSED`/`COMPLETED` (not `SCHEDULED`) before a prescription can be requested from it — this previously always succeeded against the mock. `tests/test_consultations_orchestration.py` was updated to advance the consultation status accordingly; if you find other Consultations call sites relying on the old always-succeeds mock behavior, they'll need the same treatment.
2. **Pharmacy-directory HTTP registration (old §7.2) — resolved.** New `api/pharmacy_directory_routes.py` (register pharmacy/branch/pharmacist, read directory details), gated by new permission `PRESCRIPTION_PHARMACY_DIRECTORY_MANAGE` (approver-only). The Python-shell workaround in `prescriptions-pharmacy.http`'s header is gone. Still process-local/in-memory (the mock itself wasn't changed) — reset on every restart, same as before.
3. **Medication-recall handling (old §7.8) — partially resolved.** New `application/recall_service.py` + `api/recall_routes.py` (`POST .../medication-recalls/{catalogueItemId}/apply|lift`), gated by new permission `PRESCRIPTION_MEDICATION_RECALL_MANAGE` (approver-only). Applying a recall marks the catalogue item recalled **and** auto-blocks dispensing (`fulfilment_status = DISPENSING_BLOCKED`) on every `ISSUED` prescription with an `ACTIVE` item referencing it; lifting does the reverse, but **only** for prescriptions this recall itself blocked (distinguished by checking the latest `FULFILMENT_STATUS` status-history row's `reason_code` — a prescription blocked manually by back-office for an unrelated reason is never touched). **Still not automatic**: there is no real Medication Catalogue module publishing `MedicationRecalled` events (spec 16.2), so this is triggered by a back-office HTTP call, not event consumption. See §7 below — this is a **narrowing**, not a full close, of the original gap.
4. **Wider test coverage (old §11.2) — partially resolved.** New `tests/test_prescriptions_lifecycle_extra.py` (11 tests): amendment after partial dispensing (verifies `priorDispensedItems` and that the original stays `ISSUED` until the replacement is actually issued, then becomes `SUPERSEDED`), renewal + lineage, the expiry scheduled job with a fixed/forced clock, substitution proposal + patient rejection, dispensation-reversal-exceeds-original (`PRESCRIPTION_DISPENSATION_REVERSAL_EXCEEDS_ORIGINAL`, HTTP 409 — not 422, note that for next time), back-office block/unblock/void, a patient-IDOR check (cross-patient read → 404 `PRESCRIPTION_NOT_FOUND`, not 403 — deliberately not leaking existence), a pharmacy-invalid-token check, plus dedicated tests for all three features above. Still not exhaustive against spec §27 — see updated §7.13 and §11.
5. **A real, previously-undiscovered gap was found and fixed: there was no valid way to discard a draft that never reached `ISSUED`.** `DraftService.discard_draft()` (added this session, backing `PrescriptionPort.cancel_prescription_draft`) originally reused `CANCELLED`, which **violates** the `prescription_issue_fields_check` constraint (it requires `prescription_number`/`issued_at`/`canonical_payload_hash` for every status except `DRAFT`/`PENDING_SIGNATURE`/`SIGNATURE_FAILED`). Fixed by adding a new `DISCARDED` terminal `ClinicalStatus` (migration `f4c9c4edb6b0`), exempted in that same constraint. See §2.1.9-in-spirit-but-new item below and §10.
6. **New setting**: `Settings.prescription_default_jurisdiction_country_code` (default `"MZ"`, matches `screening_default_country_code`'s precedent) — used by `ConsultationPrescriptionAdapter` since `PrescriptionRequestIn` has no jurisdiction field to forward.
7. **Docker dev-container note applies with extra force this time**: this session added a schema migration (`f4c9c4edb6b0`) *and* two new permissions. Per longstanding convention, the running `docker compose` app container will not pick up either until it's restarted (or `alembic upgrade head && python -m scripts.seed_roles_permissions` are run inside it manually) — **this was deliberately not done automatically** (running migrations against the shared dev database wasn't authorized this session); flag it to the user before they rely on the new endpoints against that container.
8. **Not touched this session**: item 1 from session 1's priority list (Consultations integration) is resolved; items in old §7.3-7.7, 7.9-7.13 remain as documented, except where narrowed above. New priority order is in §11.

---

## 1. Project summary

`cura-mais-backend` is a FastAPI + SQLAlchemy(async) + Alembic **modular monolith** (Postgres). Existing modules before this session: Identity, Onboarding, Providers, Appointments, Screening, Screening Runtime, Screening Definitions, Consultations. This session added **Prescriptions** (`backend/app/modules/prescriptions/`) — prescription drafting, structural and clinical-safety validation, safety-finding acknowledgement/override, canonicalisation and signing, issuance, amendment/renewal/cancellation/expiry, patient access and pharmacy access grants, pharmacy verification/review/clarification/substitution, dispense claims, dispensation and reversal (with concurrency-safe quantity/fill balances), and back-office operational controls.

The spec is written generically (Java/Spring example) but this repo is Python; the work here is a faithful adaptation into this codebase's established conventions — same approach every prior module's spec adaptation took (see `app.modules.consultations.domain.models`'s own docstring for the precedent this module followed most closely, since Consultations is architecturally the closest sibling: real signing via HMAC, its own outbox table, optimistic locking via `version_id_col`, a scheduled-task loop).

**Given the size of this spec (6,104 lines, larger than Consultations' own 5,022-line spec that took two sessions), this module was built in one long session covering genuine breadth (every endpoint group has a working implementation) but not exhaustive depth against spec section 27's ~150 listed test scenarios** — see §7 for what's tested vs. what's merely implemented-but-unverified.

---

## 2. Architectural decisions

### 2.1 Deviations from the literal spec (all deliberate, all documented in-code)

1. **Idempotency**: spec 15.21 proposes a module-local `prescription_idempotency_records` table, conditional on "if the platform does not provide a shared idempotency capability." This platform already has one (`app.core.idempotency` + `app.core.models.IdempotencyKey`) — reused instead, exactly as spec 15.21 itself anticipates. Every `Idempotency-Key`-bearing endpoint in the spec uses it at the HTTP layer (same pattern as `appointments/api/booking_routes.py::create_appointment`), **except** the pharmacy dispense-claim/dispensation/reversal endpoints, which *also* have their own DB-level idempotency columns (`idempotency_key`/`request_hash` on `prescription_dispense_claims`/`prescription_dispensations`/`prescription_dispensation_reversals`, per spec's own DDL) checked inside the service layer itself (`DispensingService`) — kept from the spec's DDL because the "claim a specific quantity exactly once" guarantee needs to survive even a client that never sends the same `Idempotency-Key` header twice but does replay the exact same claim/dispense/reversal request body.
2. **Outbox**: spec 15.22 allows a shared `event_outbox` table. This module has its own (`prescription_event_outbox`), dispatched by the shared `app.core.outbox.OutboxDispatcher` — the same "module-owned table, shared dispatcher class" pattern every other module (Identity, Onboarding, Providers, Appointments, Screening×3, Consultations) already uses. There is no literal cross-module shared table anywhere in this codebase; adopting the spec's optional shared-table framing here would have made Prescriptions the only exception.
3. **Signing**: spec 17.4 describes a three-phase prepare→sign(network call)→finalise workflow specifically so a database transaction is never held open across a real external KMS call. No module in this codebase has a real KMS/HSM — every "signature" here (Consultations' clinical-note signatures, and now this module's prescription signatures) is a local, synchronous, deterministic HMAC-SHA256 computation (`app.shared.signing.port.HmacSigningAdapter`, keyed by the existing `settings.token_hash_pepper`). Since there is no real network call to protect a transaction from, the three phases are collapsed into one transaction inside `IssuanceService.issue()` — consistent with, not a new deviation from, `consultations/application/note_service.py`'s own signature precedent. **A real KMS integration later must be a drop-in replacement of `HmacSigningAdapter` behind the same `SigningPort` protocol; no application-layer call site should need to change.**
4. **Documents**: spec wants a "Documents port" with `requestPrescriptionDocumentGeneration`/`getDocumentStatus`/`createPrivateDownloadUrl`/`invalidateGeneratedDocument`. This codebase's actual `app.shared.documents.port.DocumentPort` (already built for Onboarding/Consultations attachments) is shaped differently (upload-request/confirm/status/metadata/deletion — for *user-uploaded* files, not module-generated PDFs) and **has no download-URL method at all**. `DocumentAccessService.request_generation()` pragmatically reuses the existing upload-request/confirm-upload calls to synthesize a "generated" document (the mock instantly transitions PENDING_UPLOAD→AVAILABLE, same as it does for every other module). `get_document_status()` returns metadata only, **never a fabricated download URL** — same honest-gap posture Consultations' own attachments already established (see that module's handoff §2, "No download-URL is ever returned from AttachmentOut").
5. **Patient safety context** (spec 14.7's "Medical Records safety-context port" — `getAllergiesAndIntolerances` etc.): not promoted to a shared `app.shared.*` port since nothing outside this module needs it yet. Lives module-locally as `app.modules.prescriptions.infrastructure.safety_context_adapter.MockPatientSafetyContextAdapter` — defaults every patient to an available, empty context (no known allergies), with `register_allergies`/`mark_context_unavailable` test hooks. Distinct from `app.shared.medical_records.port`, which is Consultations' unrelated *artifact-handoff* port.
6. **New shared ports created this session** (all mock-first, same pattern as `app.shared.prescriptions.port`/`app.shared.documents.port` before their real modules existed):
   - `app.shared.medication_catalogue.port` — pre-seeded with 3 real medicines (Amoxicillin/Paracetamol/Ibuprofen; UUIDs `...0001`/`...0002`/`...0003`), `register_medication()` for tests.
   - `app.shared.clinical_safety.port` — two always-on deterministic checks (allergy hard-stop, duplicate active-ingredient) plus `register_interaction()` for simulating a configured drug-drug interaction finding.
   - `app.shared.signing.port` — `HmacSigningAdapter`, see §2.3 above.
   - `app.shared.pharmacy.port` — in-memory pharmacy/branch/pharmacist registry, `register_pharmacy`/`register_branch`/`register_pharmacist()`. **No HTTP endpoint exists to populate this — see §7's testability gap.**
7. **Controlled medicines**: spec 8.9 says "MVP should default to prohibiting." Implemented as a hard block at **draft creation time** (`prescription_type == "CONTROLLED"` raises `PRESCRIPTION_CONTROLLED_MEDICATION_NOT_SUPPORTED` immediately) rather than letting a controlled draft exist and only blocking at validate/issue — simpler, and avoids building out the controlled-medicine validation path (MFA-at-issue, shorter validity, no-substitution, mandatory-indication, etc. from spec 8.9) only to leave it half-finished. **Not implemented at all — a real deployment enabling controlled prescribing needs all of spec 8.9's controls built first.**
8. **Prescriber authority**: Providers has no professional-registration/licence-expiry model (confirmed by reading `ProviderSummary` — only `profile_status`/`verification_status`/`provider_type`). "Prescriber authority" therefore collapses to: Identity account active + Providers profile ACTIVE + verification VERIFIED/CONDITIONALLY_VERIFIED + `provider_type` in the local `PRESCRIBING_PROVIDER_TYPES = frozenset({"DOCTOR"})` constant (`app.modules.prescriptions.domain.enums`) — same "local copy of a cross-module business rule, not a domain-layer import" boundary every module in this codebase keeps (see that constant's own docstring, which cites the Consultations precedent it mirrors). **Unlike Consultations** (which grants `CONSULTATION_PRESCRIPTION_REQUEST` to both DOCTOR and NUTRITIONIST and enforces the restriction deep in a service method), this module restricts the RBAC grant itself to DOCTOR only (`PRESCRIPTION_PROVIDER_PERMISSIONS` in `scripts/seed_roles_permissions.py` is DOCTOR-only) — a deliberate stricter choice since this is the real prescribing-authority module, not an orchestration pass-through.
9. **Version bump semantics — read this before touching `draft_service.py`/`validation_service.py` again.** `Prescription.version` (`version_id_col`) only bumps on a genuine UPDATE to the `prescriptions` row. Adding/editing/removing an item is a child-row write that wouldn't otherwise touch the parent row at all, so `DraftService` explicitly "touches" `prescription.updated_at`/`updated_by` on every item mutation to force the bump (mirrors `app.modules.screening_runtime.application.answer_service`'s `sync_visibility_and_progress` — no module in this codebase manually increments a `version_id_col` column by hand). **`ValidationService.validate()` also touches the row** (setting `last_validation_run_id`), which **also** bumps the version — so `PrescriptionValidationRun.prescription_version` is deliberately stored as `prescription.version + 1` at creation time (see the inline comment at that exact line), anticipating the bump its own transaction is about to cause. **`ValidationService.acknowledge_finding()` deliberately does NOT touch `updated_at`/`updated_by`** — acknowledging/overriding a finding doesn't change clinical content, and touching it would desynchronise `prescription.version` from the already-committed `run.prescription_version`, breaking every subsequent `require_issuable()` freshness check. This was a real bug caught by the new test suite (see §7) — **any future change to these two services must preserve this "acknowledge never bumps version" invariant** or `require_issuable()`'s `run.prescription_version != prescription.version` staleness check breaks silently.
10. **`available_quantity`/`available_fills` (spec 15.4's `GENERATED ALWAYS AS ... STORED` columns) are never read directly from a `PrescriptionItemBalance` object that this same transaction has already mutated.** SQLAlchemy marks a `Computed()` column "expired" the instant a dependent column changes on that Python object; reading it afterward without an intervening `await session.refresh(...)` triggers an implicit lazy-load *outside* any awaited call, which raises `sqlalchemy.exc.MissingGreenlet` under async SQLAlchemy+asyncpg. This was a second real bug the test suite caught (`DispensingService._recalculate_fulfilment_status`, `create_dispense_claim`, and `PharmacyReviewService.verify()` all originally read `.available_quantity` directly). **Fixed by computing the equivalent value in Python from the base counters** (`authorised_quantity - active_claimed_quantity - net_dispensed_quantity`) instead — those base columns are never subject to this expiry behaviour since they hold whatever the transaction itself just assigned or a fresh load returned. **Any new code that reads a balance's available quantity/fills must follow this same pattern — never read the generated column directly inside a service method that might run after a mutation on that same object earlier in the same transaction.**
11. **[Session 1] Real `PrescriptionAdapter` for `app.shared.prescriptions.port` was NOT built this session** — the mock (`MockPrescriptionAdapter`) is still what `Consultations`' `OutcomeOrchestrationService` calls. Investigated and deliberately deferred: Consultations' `PrescriptionRequestIn`/`medication_lines` schema (`consultations/application/schemas.py:409-419`) is **free-text** (`medicationName`/`dosage`/`frequency`/`duration`/`instructions` strings, no catalogue reference at all), while this module's `PrescriptionItem` is **structured and catalogue-backed** (`medicationCatalogueItemId`, `routeCode`, numeric `authorisedQuantity`+`quantityUnitCode`, etc.). Reconciling the two would mean either (a) inventing free-text→catalogue matching logic (unreliable, out of scope), or (b) redesigning Consultations' orchestration request shape to require a real catalogue item id (a cross-module API change to a different, already-shipped module, not something to do unreviewed under time pressure). **This is a real, explicit decision point for a future session** — not an oversight. Until resolved, Consultations' "prescription requested from a consultation" flow keeps using the in-memory mock and never actually creates a real `prescriptions` row.

    **[Session 2 — resolved]** Took path (a)'s pragmatic middle ground, not a full free-text→catalogue matcher and not a Consultations schema change: `app.modules.prescriptions.infrastructure.consultation_prescription_adapter.ConsultationPrescriptionAdapter` implements `PrescriptionPort` for real (wired into `consultations/api/deps.py::get_outcome_orchestration_service` in place of `get_prescription_adapter()`). `create_prescription_draft_from_consultation` calls the real `DraftService.create_draft(...)` — a genuine `prescriptions` row, real `PRESCRIPTION_PRESCRIBER_NOT_FOUND`/`PRESCRIPTION_PATIENT_NOT_FOUND`/`PRESCRIPTION_ENCOUNTER_NOT_ELIGIBLE` validation — but adds **no items**: the free-text medication lines are formatted into a clearly-labelled "UNSTRUCTURED LEGACY ORDER" block and stored verbatim in `internal_prescriber_notes`. The draft stays `DRAFT` (never auto-issued, never auto-populated with guessed structured items) until a prescriber opens it in the Prescriptions module and adds real catalogue-backed items themselves — matching the real clinical workflow ("start from what the consultation suggested, finish it as a real order") rather than fabricating structured data from free text. `get_prescription_status` and `cancel_prescription_draft` (backed by the new `DraftService.discard_draft`, see item 12 below) now hit the real DB too — `MockPrescriptionAdapter` is unused dead code as of this session (kept in place, not deleted, since nothing else references it and deleting working code nobody asked to remove isn't this session's call to make).

    **One real behavioral consequence**: because `create_draft` runs its normal `consultation_id is not None` branch, `ConsultationsAdapter.get_encounter(...)`'s `eligible_for_prescribing` check (statuses `IN_PROGRESS`/`PAUSED`/`COMPLETED`) is now genuinely enforced — the old mock never checked this at all, so a prescription request against a merely-`SCHEDULED` consultation used to always succeed and now correctly fails with `PRESCRIPTION_ENCOUNTER_NOT_ELIGIBLE`. `tests/test_consultations_orchestration.py`'s prescription-request tests were updated (`_mark_in_progress` helper) to advance the consultation status first. **If any other Consultations test or real call site depends on requesting a prescription against a `SCHEDULED` consultation, it will now fail** — this is correct behavior, not a regression to work around.
12. **[Session 2] No valid way existed to discard a draft that never reached `ISSUED`.** Needed for item 11's `cancel_prescription_draft` to have a real implementation (`DraftService.discard_draft`, new this session). The obvious choice — reuse `CANCELLED` — was tried first and **rejected**: `prescription_issue_fields_check` requires `prescription_number`/`issued_at`/`canonical_payload_hash` to be non-null for every `clinical_status` except `DRAFT`/`PENDING_SIGNATURE`/`SIGNATURE_FAILED`, and a never-issued draft has none of those — the DB rejects the UPDATE outright (`CheckViolationError`, caught by the new test suite on first run, same "the test suite did its job" pattern as session 1's four bugs in §10). Fixed by adding a new terminal `ClinicalStatus.DISCARDED` (migration `f4c9c4edb6b0`), added to both `prescription_clinical_status_check`'s allowed-value list and `prescription_issue_fields_check`'s exemption list alongside the three pre-issue statuses. A new `PrescriptionEvent.DRAFT_DISCARDED` event is enqueued (not `CANCELLED` — that event should stay reserved for genuine post-issuance cancellation, not an unissued draft going away). **This status has no HTTP endpoint of its own yet** — it's only reachable via the `PrescriptionPort.cancel_prescription_draft` path today, not from a prescriber-facing "delete my draft" route (spec has no such endpoint either).

### 2.2 What's real vs. mocked, at a glance

| Dependency | Status |
|---|---|
| Identity (account active) | Real (`IdentityAdapter` → `IdentityQueryService`) |
| Providers (authority/scope) | Real (`ProvidersAdapter` → `ProviderQueryService`) |
| Consultations (encounter validation) | Real (`ConsultationsAdapter` → `SqlAlchemyConsultationRepository`, direct in-process call) |
| Medication Catalogue | Mock, pre-seeded, module doesn't exist yet |
| Clinical Safety | Mock, deterministic allergy/duplicate/interaction checks, module doesn't exist yet |
| Patient safety context (allergies) | Mock, module-local, always-available-empty by default |
| Signing/KMS | Real HMAC (not real PKI/KMS — see §2.1.3) |
| Documents | Reuses existing mock `DocumentPort` (see §2.1.4) |
| Pharmacy | **Real** (session 3) — `PharmaciesAdapter` → real Pharmacies module repositories, direct in-process call |
| Consultations→Prescriptions draft creation | Real (`ConsultationPrescriptionAdapter`, session 2) — creates a real DRAFT row, but with zero structured items; see §2.1.11 |
| Medication recall | Manually-triggered-but-real (`RecallService`, session 2) — no event stream exists to consume automatically, see §7 |
| Notifications | Reuses `app.core.notifications` mock adapters (inert — no enqueue call site sets `notificationCommand` yet, same as every other module) |

---

## 3. Current implementation status

| Iteration (spec §33) | Status | Notes |
|---|---|---|
| 1 — Domain foundation (draft, items, structural validation) | ✅ Built | `draft_service.py` |
| 2 — Clinical validation (patient/encounter/authority/catalogue/safety, findings, ack/override) | ✅ Built | `validation_service.py` |
| 3 — Signing and issuance | ✅ Built | `issuance_service.py`, `infrastructure/canonical.py` |
| 4 — Patient access, documents, pharmacy access grants | ✅ Built | `document_access_service.py` |
| 5 — Pharmacy review (verify/review/clarification/substitution) | ✅ Built | `pharmacy_service.py` |
| 6 — Claims and dispensing | ✅ Built | `dispensing_service.py` |
| 7 — Lifecycle completion (amend/renew/cancel/expiry) + back-office | ✅ Built | `lifecycle_service.py`, `backoffice_service.py` |
| 8 — Production hardening (metrics, dashboards, pen-testing, retention) | ❌ Not started | Out of scope for a single dev session, same as every prior module |

**All 41 API endpoint groups from spec §11-13, 24 have a working route.** Outbox dispatcher and scheduled-task loop are wired into `app/main.py`'s lifespan.

---

## 4. Files created this session

All paths relative to `backend/`.

**New shared ports:**
- `app/shared/medication_catalogue/port.py`
- `app/shared/clinical_safety/port.py`
- `app/shared/signing/port.py`
- `app/shared/pharmacy/port.py`

**New module — `app/modules/prescriptions/`:**
- `domain/enums.py`, `domain/models.py` (19 owned tables + `prescription_event_outbox`), `domain/exceptions.py`, `domain/events.py`, `domain/repositories.py`
- `infrastructure/repositories.py` (SQLAlchemy implementations), `infrastructure/identity_adapter.py`, `infrastructure/providers_adapter.py`, `infrastructure/consultations_adapter.py`, `infrastructure/canonical.py`, `infrastructure/safety_context_adapter.py`
- `application/schemas.py`, `draft_service.py`, `validation_service.py`, `issuance_service.py`, `lifecycle_service.py`, `document_access_service.py`, `pharmacy_service.py`, `dispensing_service.py`, `backoffice_service.py`, `query_service.py`, `outbox_dispatcher.py`, `scheduled_tasks.py`
- `api/deps.py`, `api/router.py`, `api/prescriber_routes.py`, `api/patient_routes.py`, `api/pharmacy_routes.py`, `api/backoffice_routes.py`

**New migration:**
- `alembic/versions/a0184b107b8f_prescriptions_module_schema.py` — chains off `a61cd5272288` (Consultations, previous head). Autogenerated then hand-patched for the same `use_alter=True` circular-FK gap Consultations' own migration already had to work around (`prescriptions.last_validation_run_id` → `prescription_validation_runs.id`, added via an explicit `op.create_foreign_key`/`op.drop_constraint` pair, not the inline `create_table` FK autogenerate emits but never actually executes for `use_alter` constraints).

**New tests:**
- `tests/test_prescriptions_lifecycle.py` — 7 tests, all passing: draft→item→validate→issue happy path; allergy hard-stop blocks issue; interaction requires acknowledgement then succeeds after it; patient can view an issued prescription; full pharmacy verify→review→claim→dispense→reverse flow; concurrent dispense claims cannot over-reserve the same quantity; cancel releases active claims.

**New `.http` collections** (`backend/api-tests/`):
- `prescriptions-provider.http`, `prescriptions-self-service.http`, `prescriptions-pharmacy.http` (documents the pharmacy-mock registration gap in its own header), `prescriptions-back-office.http`

### 4a. Files created in session 2 (2026-07-25)

All paths relative to `backend/`.

- `app/modules/prescriptions/api/pharmacy_directory_routes.py` — pharmacy/branch/pharmacist HTTP registration (§0.2).
- `app/modules/prescriptions/api/recall_routes.py` — medication-recall apply/lift endpoints (§0.3).
- `app/modules/prescriptions/application/recall_service.py` — recall business logic, including the "only unblock what this recall itself blocked" reason-code check.
- `app/modules/prescriptions/infrastructure/consultation_prescription_adapter.py` — the real `PrescriptionPort` implementation (§2.1.11).
- `alembic/versions/f4c9c4edb6b0_add_prescription_discarded_clinical_.py` — adds `DISCARDED` to `prescription_clinical_status_check` and `prescription_issue_fields_check` (§2.1.12). **Not yet applied to the running dev container** — see §0.7.
- `tests/test_prescriptions_lifecycle_extra.py` — 11 tests, all passing (§0.4).

---

## 5. Files modified this session

- **`alembic/env.py`** — added the `prescriptions.domain.models` import so autogenerate/upgrade sees its tables.
- **`app/core/config.py`** — added `prescription_validation_freshness_minutes`, `prescription_default_validity_days`, `prescription_access_grant_max_hours`, `prescription_dispense_claim_max_seconds`, `prescription_dispense_claim_default_seconds`, `prescription_verification_max_attempts`, `prescription_verification_lockout_minutes` (unused so far — no rate-limiting implemented, see §7), `prescription_scheduled_task_interval_seconds`.
- **`app/main.py`** — mounts `prescriptions_router`, starts `run_prescriptions_outbox_loop`/`run_prescriptions_scheduled_tasks` in `lifespan()`, adds OpenAPI tags, bumps `version` to `0.9.0`.
- **`app/modules/identity/domain/enums.py`** — added 33 new `PermissionCode` entries under a new "Prescriptions" block (prescriber self-service, patient self-service, pharmacy, back office — matching spec §19 exactly).
- **`scripts/seed_roles_permissions.py`** — added `PERMISSION_DESCRIPTIONS` entries for all 33 codes; added `PRESCRIPTION_READ_SELF`/`PRESCRIPTION_DOCUMENT_READ_SELF`/`PRESCRIPTION_ACCESS_GRANT_SELF`/`PRESCRIPTION_ACCESS_REVOKE_SELF`/`PRESCRIPTION_SUBSTITUTION_DECIDE_SELF`/`PRESCRIPTION_FULFILMENT_READ_SELF` to `BASE_PERMISSIONS` (spec reuses these same codes for both the prescriber's and the patient's own-prescription actions, so every role needs them); new `PRESCRIPTION_PROVIDER_PERMISSIONS` (DOCTOR-only), `PRESCRIPTION_PHARMACY_PERMISSIONS` (PHARMACY_ADMIN), `PRESCRIPTION_BACKOFFICE_PERMISSIONS`/`PRESCRIPTION_BACKOFFICE_APPROVER_PERMISSIONS` (reviewer/approver split, void/block/unblock/reversal-approve/security-investigate are approver-only) wired into `ROLE_PERMISSIONS`.
- **`backend/api-tests/README.md`** — added the 4 new files to the file table.
- **`backend/openapi/api.json`/`.yaml`** — regenerated via `python -m scripts.export_openapi` (276 paths total, up from 240 before this session).

**[Session 1] Not modified:** `app.shared.prescriptions.port` (still the mock — see §2.1.11).

### 5a. Files modified in session 2 (2026-07-25)

- **`app/modules/prescriptions/domain/enums.py`** — added `ClinicalStatus.DISCARDED` (§2.1.12).
- **`app/modules/prescriptions/domain/events.py`** — added `PrescriptionEvent.DRAFT_DISCARDED`.
- **`app/modules/prescriptions/domain/models.py`** — `prescription_clinical_status_check`/`prescription_issue_fields_check` now include `DISCARDED` (kept in sync with the migration so `alembic check` stays clean).
- **`app/modules/prescriptions/application/draft_service.py`** — added `discard_draft()` (§2.1.12).
- **`app/modules/prescriptions/api/deps.py`** — added `get_recall_service`.
- **`app/modules/prescriptions/api/router.py`** — mounts the two new routers.
- **`app/modules/prescriptions/application/schemas.py`** — added `RegisterPharmacyRequest`/`RegisterPharmacyBranchRequest`/`RegisterPharmacistRequest`/`PharmacyDirectoryOut`/`ApplyRecallRequest`/`LiftRecallRequest`/`RecallResultOut`.
- **`app/core/config.py`** — added `prescription_default_jurisdiction_country_code` (§0.6).
- **`app/modules/identity/domain/enums.py`** — added `PRESCRIPTION_PHARMACY_DIRECTORY_MANAGE`/`PRESCRIPTION_MEDICATION_RECALL_MANAGE`.
- **`scripts/seed_roles_permissions.py`** — described the two new codes and added them to `PRESCRIPTION_BACKOFFICE_APPROVER_PERMISSIONS` (approver-only, same split as void/block/unblock).
- **`app/modules/consultations/api/deps.py`** — `get_outcome_orchestration_service` now builds `ConsultationPrescriptionAdapter(db, settings)` instead of calling `get_prescription_adapter()` (§2.1.11).
- **`tests/test_consultations_orchestration.py`** — added `_mark_in_progress` helper; two prescription-request tests now call it before requesting a prescription (§2.1.11's behavioral consequence).
- **`api-tests/prescriptions-pharmacy.http`** — header rewritten to point at the new HTTP registration endpoints instead of the Python-shell workaround.
- **`api-tests/prescriptions-back-office.http`** — added "Pharmacy directory" and "Medication recall" sections.
- **`backend/openapi/api.json`/`.yaml`** — regenerated (282 paths, up from 276).

---

## 6. Database schema decisions

19 tables per spec §15.2-15.20 (`prescriptions` through `prescription_processed_events`), transcribed as closely to the given DDL as the SQLAlchemy ORM allows — same fidelity level as every other module's `domain/models.py`. Plus this module's own `prescription_event_outbox` (see §2.1.2). **Not created:** `prescription_idempotency_records` (see §2.1.1).

Notable ORM-mapping details:
- `prescription_item_balances.available_quantity`/`available_fills` use SQLAlchemy's `Computed(..., persisted=True)` — see §2.1.10 for the async-read gotcha this causes.
- `prescriptions.root_prescription_id` is a **self-referential** FK (`prescriptions.id`), declared `deferrable=True, initially="DEFERRED"` per spec's own instruction — this works fine in a single-row INSERT where `id` and `root_prescription_id` are set to the same freshly-generated UUID (Postgres checks the FK after the row exists, even within the same statement).
- `prescriptions.last_validation_run_id` → `prescription_validation_runs.id` is the one genuinely circular FK (each table references the other), handled with `use_alter=True` + the explicit `op.create_foreign_key` migration patch described in §4.

**[Session 1]** `alembic upgrade head` and `alembic check` both pass clean against the dev database as of session 1.

**[Session 2]** Migration `f4c9c4edb6b0` (adds `DISCARDED`, §2.1.12/§5a) was verified against the disposable per-test-run database (`tests/conftest.py` runs real `alembic upgrade head` before the suite, and the full 571-test regression passed against it — see §12). It was **not** applied to the shared dev/docker database this session (running migrations against that shared resource wasn't authorized) — `alembic check` against it will report "Target database is not up to date" until someone runs `alembic upgrade head` there. See §0.7.

---

## 7. Known gaps and deferrals (deliberate scope boundaries, not bugs)

Documented here so a future session doesn't waste time rediscovering these:

1. ~~Real `PrescriptionAdapter` swap for Consultations~~ — **resolved session 2**, see §2.1.11.
2. ~~Pharmacy mock has no HTTP registration path~~ — **fully resolved session 3**: there's no mock left to register into. `PharmaciesAdapter` checks the real Pharmacies module directly; see §0a. (Session 2's "resolved" here only meant the mock got an HTTP registration path — that path and the mock behind it are both gone now.)
3. **No rate limiting anywhere in this module** — spec 19.7/13.1 wants aggressive rate limiting on verification attempts (`prescription_verification_max_attempts`/`prescription_verification_lockout_minutes` settings exist but are **unused** — no code reads them yet). Same "no rate-limiting infra anywhere in this codebase yet" gap every prior module's handoff has already flagged (`app.core.rate_limit` exists for auth login lockout specifically, not a generic per-endpoint limiter).
4. **Controlled medicines are hard-blocked at draft creation**, not partially supported — see §2.1.7. Spec 8.9's full controlled-medicine control set (MFA-at-issue, shorter validity, no-repeat, no-substitution, mandatory-indication-code, restricted-speciality, single-pharmacy designation, enhanced audit) is entirely unbuilt.
5. **Substitution approval policy is a fixed MVP default** (`patient_approval_required=True`, `prescriber_approval_required=False`, always) rather than the "server determines required approvals" policy engine spec 13.7/35 envisions. No configuration surface exists to vary this per medication class/jurisdiction.
6. **Clarification-case secure messaging is not wired to anything** — `secure_message_thread_id` exists on the row but nothing populates it (no secure-messaging capability exists anywhere in this codebase yet, same gap Consultations' own clarification-adjacent messaging already has).
7. **Scheduled jobs implement 3 of spec 23's 13 listed jobs**: prescription expiry, dispense-claim expiry, access-grant expiry. **Not implemented**: expiry reminders, pharmacy-review expiry, substitution-request expiry, signature-attempt recovery, document-generation retry, medication-recall evaluation, outbox publishing (handled generically by the shared dispatcher instead), failed-event retries, audit export retention, abandoned-draft archival. Same "implement the highest-priority subset, document the rest" precedent Consultations' own scheduled-tasks handoff entry already set.
8. **[Narrowed session 2] Medication-recall handling exists but is manually-triggered, not event-driven** — `RecallService.apply_recall`/`lift_recall` (§0.3) do the actual blocking/unblocking work spec 9.3 asks for, callable via `POST /back-office/prescriptions/medication-recalls/{catalogueItemId}/apply|lift`. What's still missing: there is no real Medication Catalogue module publishing `MedicationRecalled`/`MedicationRecallLifted` events (spec 16.2) for this to consume automatically — a back-office operator (or an eventual real event consumer calling the same service methods) has to trigger it. Also note: `lift_recall` restores `fulfilment_status` to `NOT_DISPENSED` unconditionally rather than recomputing `PARTIALLY_DISPENSED`/`FULLY_DISPENSED` from balances — a pre-existing simplification `BackOfficeService.unblock_dispensing` already had, not introduced by `RecallService`, but worth fixing in the same pass if someone addresses it.
9. **No metrics, tracing, or alerting** — structured logging only, same as every other module.
10. ~~**Patient fulfilment-history endpoint (spec 12.8) was not built**~~ — **closed session 4**, see §0b. `GET /patients/me/prescriptions/{id}/fulfilments` exists.
11. ~~**No `prescription_dispensations`/`prescription_dispensation_items` read endpoint**~~ — **closed session 4**, see §0b: pharmacy-scoped and back-office fulfilment reads both exist now. (`test_full_pharmacy_verify_review_claim_dispense_flow` still fetches a dispensation-item id through the DB session — reversal takes an *item* id, which the new read does expose, so that test could be simplified next time it is touched.)
12. **Event consumption (spec 16.2's "events consumed" list) is entirely unbuilt** — `ConsultationCompleted`, `ProviderSuspended`, `PharmacySuspended`, `MedicationRecalled`, etc. `prescription_processed_events`/`SqlAlchemyProcessedEventRepository` exist (idempotency infrastructure is ready) but nothing calls `mark_processed`/`has_processed` yet — no consumer was built. (Medication recall specifically is now narrowed per item 8 above, but the general event-consumption infrastructure gap remains for all the others.)
13. **[Updated session 2] Test coverage is wider but still not exhaustive.** 18 tests total now (`test_prescriptions_lifecycle.py`'s original 7 + `test_prescriptions_lifecycle_extra.py`'s 11) cover the critical end-to-end path, the four real bugs from session 1, amendment-after-partial-dispensing, renewal, expiry (fixed clock), substitution rejection, reversal-exceeds-original, back-office void/block/unblock, two security/IDOR checks, and the three session-2 features. Spec §27 still lists ~150 individual test scenarios — **most are still uncovered**: every finding-severity combination, clarification-case flow, substitution *approval* (only rejection is tested), controlled-medicine rejection, document-access-grant edge cases, and more. Treat every service method as "implemented and spot-checked," not "verified against spec."
14. **[New, session 2] `ClinicalStatus.DISCARDED` has no dedicated HTTP endpoint.** It's only reachable via `PrescriptionPort.cancel_prescription_draft` (i.e., only when a consultation-originated draft is cancelled from the Consultations side). There is no prescriber-facing "delete/discard my own draft" route, and spec doesn't define one either — worth deciding whether one should exist, or whether this status should stay a pure integration-plumbing detail.
15. **[New, session 2] No real Medication Catalogue module still means `RecallService` mutates the same process-local mock `MockMedicationCatalogueAdapter` every other test mutates.** `is_medication_recalled`/`recalled` is a shared, unreset, per-process flag — a test that applies a recall and fails before lifting it will leave that medication permanently unprescribable for the rest of the pytest session (see the `try/finally` in `test_medication_recall_blocks_and_lift_unblocks_only_recalled` for the mitigation pattern; any future recall test must follow it too).

---

## 8. Coding conventions followed (nothing new — confirming they still hold)

Everything documented in the Consultations module's own handoff §11 still applies verbatim to this module too: `CamelModel`, explicit `Query(alias=...)` for query params, `<Module>Error.for_code(...)`, the `api/deps.py` `_repos(db)`/factory-function pattern, repository `.add()`/`.get_by_id_for_update()` conventions, `mode="json"` on every `model_dump`, real-Postgres tests, **never `@pytest.mark.anyio`** (caught and fixed once in this session's own test file — see the memory note this repo already has on that), `alembic check` after autogenerate.

New conventions this module adds (document these for whoever builds the next big module):
- **Explicitly touching a parent row to force a `version_id_col` bump when only a child row changed** — see §2.1.9's full explanation. Not a new pattern (Screening Runtime already does the equivalent via genuine side-effect column changes), but this is the first module to do it *deliberately and explicitly* purely to satisfy an optimistic-lock contract, so future readers should look at `draft_service.py::_touch()` as the canonical example.
- **Never read a `Computed()` SQLAlchemy column on an object your own transaction already mutated** — compute the equivalent value from base columns instead. See §2.1.10.
- **Cross-module ports for modules that don't exist yet live under `app/shared/<name>/port.py`, mock-first, exactly one `get_<name>_adapter()` singleton factory** — this session added four (`medication_catalogue`, `clinical_safety`, `signing`, `pharmacy`) following the exact shape `app.shared.documents.port`/`app.shared.prescriptions.port` already established. **A capability only one module needs (patient safety context, in this case) stays module-local instead** — don't over-promote to `app/shared` speculatively.

---

## 9. Coding conventions to keep following (permissions specifically)

- `PermissionCode` entries go in `app/modules/identity/domain/enums.py`, described in `scripts/seed_roles_permissions.py::PERMISSION_DESCRIPTIONS`, and wired into `ROLE_PERMISSIONS`. This module's own-prescription codes (`PRESCRIPTION_READ_SELF` etc.) are shared between prescriber and patient roles by literal spec design (§19.2/19.3 list identical code names for both) — they live in `BASE_PERMISSIONS` rather than a role-specific bundle, same treatment Consultations' `CONSULTATION_READ_SELF` etc. already got.
- Back-office reviewer/approver split: void/block/unblock/reversal-approve/security-investigate are **approver-only**, matching Consultations' `CONSULTATION_FORCE_TERMINATE`/`CONSULTATION_INCIDENT_MANAGE` precedent (spec 14.5-style "requires elevated permission" framing).

---

## 10. Real bugs found and fixed

**Session 1:**

1. **`ValidationService.validate()`'s `run.prescription_version` was set before its own touch-driven version bump, causing every `issue()` call to see a false `PRESCRIPTION_VALIDATION_STALE`.** Fixed by storing `prescription.version + 1` at run-creation time. See §2.1.9.
2. **`ValidationService.acknowledge_finding()` was also bumping `prescription.version` via the same touch pattern, desynchronising it from the validation run's stored version a second time.** Fixed by removing the touch from that method entirely — acknowledgement doesn't change clinical content and shouldn't participate in the optimistic-lock version at all. See §2.1.9.
3. **`require_issuable()` checked `run.result` before checking for open HARD_STOP findings, making `PRESCRIPTION_HARD_STOP_FINDING` unreachable dead code** (a HARD_STOP finding always produces `result == "FAILED"`, so the generic `PRESCRIPTION_VALIDATION_FAILED` branch always fired first). Fixed by checking blocking findings first.
4. **Reading `PrescriptionItemBalance.available_quantity`/`available_fills` (generated columns) on an object already mutated earlier in the same transaction raised `sqlalchemy.exc.MissingGreenlet`** — three separate call sites (`DispensingService._recalculate_fulfilment_status`, `DispensingService.create_dispense_claim`, `PharmacyReviewService.verify`). Fixed by computing the equivalent value from base counters in Python instead of reading the generated column. See §2.1.10.

All four were caught by `tests/test_prescriptions_lifecycle.py` on first run.

**Session 2:**

5. **`DraftService.discard_draft()`'s first implementation set `clinical_status = "CANCELLED"` on a never-issued draft, which violates `prescription_issue_fields_check`** (`CheckViolationError` on commit — the constraint requires `prescription_number`/`issued_at`/`canonical_payload_hash` for every status except the three pre-issue ones). Fixed by adding a new `DISCARDED` terminal status instead of reusing `CANCELLED`. See §2.1.12.
6. **`test_renew_creates_linked_draft` and `test_expiry_job_expires_past_due_issued_prescription` both initially failed on response-shape/constraint assumptions, not real application bugs**: the lineage endpoint returns `{"rootPrescriptionId", "versions": [...]}`, not a bare list; and directly setting `expires_at` into the past without also moving `valid_from` earlier violates `prescription_validity_check` (`expires_at > valid_from`). Both are test-writing lessons, not product bugs — noted here so the next session doesn't re-derive them from a failing assertion.
7. **The dispensation-reversal-exceeds-original error maps to HTTP 409, not 422** — worth knowing before writing more tests against it (a natural but wrong assumption, since most validation failures in this module are 422).

Both sessions' bugs were caught by the test suite on first run — it keeps doing its job. **Most service methods still haven't been exercised against every edge case** (see updated §7.13), so further bugs of a similar nature remain plausible in untested paths.

---

## 11. Outstanding tasks for a future session, in priority order

**Updated after session 4 (2026-08-02):** items 3 and 4 below are unchanged;
the fulfilment-history and dispensation-read gaps that used to sit under
item 5 are closed (§0b), as is §7.8's fulfilment-status recompute note.
Item 2 (applying migrations to the dev container) is stale only in that
session 4 added no migration of its own — `f4c9c4edb6b0` still needs
applying if it hasn't been.

Session 1's four priorities are now three-quarters resolved (see §0). Updated priority order for session 3:

1. **Medication-recall event consumption** (§7.8, narrowed not resolved) — build a real consumer once there's a real Medication Catalogue module (or a stand-in event stream) to call `RecallService.apply_recall`/`lift_recall` automatically instead of via back-office HTTP trigger. This remains the highest-clinical-risk unbuilt piece since spec 9.3 calls it out explicitly as an automatic safety mechanism.
2. **Apply migration `f4c9c4edb6b0` and re-run `python -m scripts.seed_roles_permissions` against the dev docker container** (§0.7) — not done this session since it wasn't authorized; needed before the pharmacy-directory/recall endpoints or draft-discard path will work against that container.
3. **Continue widening test coverage** toward spec §27 — session 2 covered the priority list session 1 named; still open: every finding-severity combination together (not just allergy/interaction individually), clarification-case flow end-to-end, substitution *approval* (only rejection is tested so far), controlled-medicine draft-creation rejection, document-access-grant edge cases (expiry, revocation, max-uses).
4. **Decide whether `ClinicalStatus.DISCARDED` needs a prescriber-facing HTTP endpoint** (§7.14) or should stay integration-only plumbing reachable solely via `PrescriptionPort.cancel_prescription_draft`.
5. Everything else in §7, roughly in the order listed there (rate limiting, controlled-medicine full control set, substitution policy engine, secure messaging, remaining scheduled jobs, metrics/tracing, patient fulfilment-history endpoint, dispensation read endpoint, general event consumption).

---

## 12. Verification status

**Session 1:** Full-suite regression 549 passed, 0 failed.

**Session 2:** **Full-suite regression: 571 passed, 0 failed** (`pytest -q`, all modules). Note the jump from 549 isn't solely session 2's +18 new tests (7→18 in the Prescriptions suite itself) — other modules' test files were also present on disk at session start (this repo has multiple parallel Claude Code sessions working different modules concurrently, per this project's own working-tree state at session start), so the 549 baseline from the session-1 handoff was already stale before this session began. Confirmed clean at the end of this session regardless — no regressions from the schema/enum changes, the Consultations wiring change, or the two new routers.

`ruff check` on all session-2-touched files: only genuinely mechanical `I001`/`F401` findings were auto-fixed (`ruff check --select F401,I001 --fix`), re-verified afterward — `app.main` imports cleanly, and all 24 Prescriptions-related tests (`test_prescriptions_lifecycle.py` + `test_prescriptions_lifecycle_extra.py` + `test_consultations_orchestration.py`) still pass. Remaining findings are the same pre-existing, codebase-wide `E501`/`UP042` conventions every prior handoff already documents (not touched, per that established precedent).

OpenAPI regenerated via `python -m scripts.export_openapi` — 282 paths (up from 276 before this session).

**Docker dev environment note** (same standing note every prior module's handoff carries, with extra emphasis this session — see §0.7): the running `docker compose` app container only applies migrations/permission-seeding once, at container start. **This session's new migration (`f4c9c4edb6b0`) and two new permission codes have deliberately not been applied to that container** — running migrations against the shared dev database wasn't authorized this session. Flag this to the user before they rely on medication-recall endpoints or draft-discarding against that running container (pharmacy-directory registration no longer exists at all, see §0a); `alembic upgrade head && python -m scripts.seed_roles_permissions` (or a restart) resolves it.

**Session 3 (2026-07-26):** Swapped `app.shared.pharmacy.port.MockPharmacyAdapter` for the real `PharmaciesAdapter` (see §0a) — no schema migration involved, so no new docker-container caveat. `tests/test_prescriptions_lifecycle.py` (7 tests) and `tests/test_prescriptions_lifecycle_extra.py` (11 tests, including the new `test_pharmacies_adapter_reflects_real_pharmacy_branch_and_staff_state` in place of the removed pharmacy-directory-registration test) both pass — 18 total, same count as before (one test replaced, none added or removed net). Full-suite regression: **577 passed, 0 failed**.
