# Pharmacies Module — Handoff Document

**Written:** 2026-07-26, first pass. **Updated:** 2026-07-26, same day —
a follow-up session continued this work (see "What changed in this
update" below). Stopping again near the context limit of that session.

**Spec source:** `/Users/rjcossa/Downloads/health-platform-pharmacies-backend-specification.md` (7393 lines total).

## ⚠️ Read this first: spec coverage

The entire spec has now been read, lines 1–7393 (sections 1 through 39,
including error codes, scheduled jobs, observability, non-functional
requirements, unit/integration/contract/security/performance test
requirements, acceptance criteria, implementation sequence, and business/
regulatory decisions). No further spec-reading is required before
continuing this module.

## What changed in this update (second session)

Starting point was the first session's handoff (sections 11-13 built;
sections 14-16 not built; two integration gaps flagged). This session:

1. **Read the previously-unread spec tail** (lines 5800-7393) — see above.
2. **Built spec section 16 back-office routes** — new
   `app/modules/pharmacies/api/back_office_routes.py`, two routers:
   - `/back-office/pharmacies` — search (16.1), detail (16.2), suspend,
     reinstate, hide (16.3), publish, and `/branches/{id}/suspend` (16.4).
   - `/back-office/pharmacy-listings` — search (16.5), detail, approve/
     reject moderation (16.6).
   - 16.7-16.10 (order search, operational cancellation, inventory
     correction via reconciliation, recall response) are **still not
     built** — they need the order/fulfilment tables from sections 14-15,
     which still don't exist (see below).
   - No new permission codes were needed — reused the already-seeded
     `PHARMACY_SEARCH`/`PHARMACY_READ`/`PHARMACY_SUSPEND`/`PHARMACY_REINSTATE`/
     `PHARMACY_LISTING_MODERATE` (suspend/reinstate cover the marketplace
     hide/publish actions too — see the file's own docstring for why).
   - Fixed a real gap found while wiring this up: `ListingService.moderate()`
     accepted a `comments` parameter but never used it or enqueued an
     outbox event — approve/reject moderation was silently unaudited.
     Added `PharmacyEvent.LISTING_MODERATION_APPROVED`/`_REJECTED` and now
     enqueues one. Also added optional `comments` params to
     `suspend_pharmacy`/`reinstate_pharmacy`/`suspend_branch` so the
     back-office suspend reason makes it into the outbox payload (spec
     16.4's example request body includes `comments`; it was silently
     dropped before).
3. **Wired Idempotency-Key** (`app.core.idempotency`) into branch creation,
   listing creation, inventory adjustment, and catalogue-import upload
   requests — the four of spec 10.4's list that have routes today. Cart
   checkout / order cancellation / payment events / stock reservation /
   fulfilment handoff remain N/A until sections 14-16 exist.
4. **Wired rate limiting** (`app.core.rate_limit`) into the public
   marketplace search endpoint — added a `pharmacy_marketplace_search`
   policy (60 req/min per client host) to `app.core.rate_limit.POLICIES`.
   Worth knowing: **no other business module in this codebase rate-limits
   its public endpoints** (only Identity's auth flows did before this) —
   there was no existing convention to copy, this establishes the first
   one for a business module's public surface.
5. **Closed integration gap #1 (Onboarding never creates a real pharmacy
   record) — fully wired and end-to-end tested.** New
   `app/modules/pharmacies/infrastructure/pharmacy_port_adapter.py`
   (`PharmacyPortAdapter`, mirroring `ProviderPortAdapter`) is now called
   from `app.modules.onboarding.application.outbox_dispatcher` for
   `applicant_type == "PHARMACY"` approve/suspend/reinstate actions,
   instead of the `app.shared.institution.port` mock (HOSPITAL/CLINIC
   still use that mock — only PHARMACY was carved out, and there was zero
   existing test coverage tying PHARMACY to the institution-adapter path,
   so this carried no regression risk). See that adapter's docstring for
   exactly which Onboarding section fields it reads
   (`INSTITUTION_INFORMATION.legalName/tradingName/countryCode/registrationNumber`,
   `REGULATORY_LICENCES.licenceNumber`) and why `countryCode` had to be
   documented as an additional expected field (Onboarding's schema has no
   dedicated country column, and the existing `address` field convention
   in this codebase is a free-text string, not a structured object, so a
   country can't be reliably parsed out of it).
6. **Gap #2 (Prescriptions still uses a mock pharmacy adapter) is
   unchanged** — still open, see below. It's now the more clearly the
   next real integration seam, since gap #1 is closed.
7. Test suite grew from 2 tests to 6 in `tests/test_pharmacies_module.py`:
   back-office administration, idempotency (replay + conflict), the full
   Onboarding→Pharmacies approval flow (real HTTP calls through
   application/review/approval, then outbox dispatch, then asserting on
   the real `Pharmacy` row and role assignment), and the rate-limit cap.
   All passing against real PostgreSQL.

## What "done" means here

Sections 11, 12, and 13 (pharmacy/branch/staff management, listings/
prices/inventory/bulk-import, public marketplace discovery) are **fully
built**, plus the section-16 back-office slice described above. All wired
into `app.main` and verified against real Postgres via
`tests/test_pharmacies_module.py` (6 tests, all passing). Sections 14
through 16's cart/checkout/order/fulfilment/prescription-coordination/
payment-coordination pieces (16.7-16.10 included) are **not built** — this
is unchanged from the first session and is the largest remaining piece of
work. See "Suggested order for the next session" below.

## Repo-wide context you need

This repo has **multiple concurrent Claude Code sessions** building
different modules. Run `git status` before assuming exclusive ownership
of any file. This session touched, beyond what's listed below, only files
already listed as pharmacies-owned by the first session
(`app/modules/pharmacies/**`, its migration, its test file) plus the two
shared-infrastructure edits and the Onboarding dispatcher edit called out
explicitly below — nothing else.

## Files this session created

```
backend/app/modules/pharmacies/api/back_office_routes.py       spec 16.1-16.6
backend/app/modules/pharmacies/infrastructure/pharmacy_port_adapter.py   Onboarding integration (gap #1, closed)
```

## Files this session modified (all additive, no renames/removals)

- `backend/app/modules/pharmacies/api/router.py` — registered the two new back-office routers.
- `backend/app/modules/pharmacies/api/pharmacy_routes.py` — Idempotency-Key on branch creation.
- `backend/app/modules/pharmacies/api/listing_routes.py` — Idempotency-Key on listing creation, inventory adjustment, import upload request.
- `backend/app/modules/pharmacies/api/public_marketplace_routes.py` — rate limiting on medicine search.
- `backend/app/modules/pharmacies/application/schemas.py` — back-office request DTOs (`SuspendPharmacyRequest`, `ReinstatePharmacyRequest`, `HidePharmacyRequest`, `SuspendBranchRequest`, `Approve`/`RejectListingRequest`).
- `backend/app/modules/pharmacies/application/pharmacy_profile_service.py` — optional `comments` param on suspend/reinstate, threaded into the outbox payload.
- `backend/app/modules/pharmacies/application/branch_service.py` — same, on `suspend_branch`.
- `backend/app/modules/pharmacies/application/listing_service.py` — `moderate()` now actually enqueues an outbox event (previously silent).
- `backend/app/modules/pharmacies/domain/events.py` — added `LISTING_MODERATION_APPROVED`/`_REJECTED`.
- `backend/app/modules/pharmacies/domain/exceptions.py` — added `PHARMACY_ONBOARDING_DATA_INCOMPLETE` (422).
- `backend/app/modules/pharmacies/infrastructure/onboarding_adapter.py` — docstring only, updated to reflect gap #1 being closed.
- `backend/app/core/rate_limit.py` — added the `pharmacy_marketplace_search` policy to the shared `POLICIES` table (used by every module, additive entry).
- `backend/app/modules/onboarding/application/outbox_dispatcher.py` — routes `applicant_type == "PHARMACY"` to the new `PharmacyPortAdapter` instead of `app.shared.institution.port`'s mock, for the `ACTIVATE`/`SUSPEND`/`REINSTATE` post-approval actions. `_INSTITUTIONAL_TYPES` narrowed from `{HOSPITAL, CLINIC, PHARMACY}` to `{HOSPITAL, CLINIC}` (PHARMACY is checked first, ahead of that set, so this is just making the now-dead membership explicit).
- `backend/tests/test_pharmacies_module.py` — 4 new tests (see above).

**Update (same day, third session on this module):** gap #2 below is now closed too — see the rewritten gap #2 section.

## Architecture — conventions this module follows

Unchanged from the first session's notes (layout, envelope/error
conventions, `version` field over `If-Match`, the `version_id_col` starts-
at-1 gotcha, `flush_and_refresh` for computed columns, shared
`idempotency_keys` table instead of a per-module one, `pharmacies_event_outbox`
naming). One addition:

- **Cross-module write integrations are constructed fresh per call site,
  from the caller's session** — `PharmacyPortAdapter(session)` is built
  inside `onboarding/application/outbox_dispatcher.py`'s
  `_pharmacy_adapter(session)` helper, exactly like the pre-existing
  `_provider_adapter(session)` helper it sits next to. This keeps the
  pharmacy-record write in the same transaction as the outbox row being
  marked delivered.

## Two integration gaps — both now closed

### 1. ~~Onboarding never creates a real pharmacy record~~ — CLOSED this session

`PharmacyPortAdapter.create_and_activate_pharmacy` now does both steps in
one call (there's no earlier creation point for institutional applicants
the way Identity creates a `Provider` row at doctor/nutritionist
registration time): it's idempotent on `onboarding_application_id`
(reuses `PharmacyProfileService.create_operational_pharmacy`'s existing
guard), reads `INSTITUTION_INFORMATION`/`REGULATORY_LICENCES` section data
for the fields, and activates immediately after. Suspend/reinstate look up
the existing `Pharmacy` by `onboarding_application_id` and delegate to the
existing service methods. Fully covered by
`test_onboarding_approval_creates_and_activates_pharmacy` (real HTTP
application → review → approval flow, real outbox dispatch, real DB
assertions).

One thing worth knowing for whoever builds a real application-submission
UI for PHARMACY: **`countryCode` must be submitted as a field inside the
`INSTITUTION_INFORMATION` section** even though it's not in that section's
required-fields list (`legalName`, `registrationNumber`, `address` only).
Without it, activation fails with `PHARMACY_ONBOARDING_DATA_INCOMPLETE`
(422) — a clear, retryable error (caught per-row by `OutboxDispatcher`,
not fatal to the poller), not a silent guess at a jurisdiction.

### 2. ~~Prescriptions module's pharmacy checks still use a mock~~ — CLOSED, same-day follow-up session

`app.shared.pharmacy.port.MockPharmacyAdapter` (the in-memory stand-in
`PharmacyReviewService`/`DispensingService` used to depend on) is
**deleted**, along with the `api/pharmacy_directory_routes.py` HTTP
registration router Prescriptions' own session 2 built around it (that
router had no real backing store to register into before this — now
there's a real one, so a manual-registration shim would just let mock
state and real state diverge under the same IDs).

Replacement: `app/modules/prescriptions/infrastructure/pharmacies_adapter.py::PharmaciesAdapter`
— a real, session-scoped adapter calling straight into the Pharmacies
module's own repositories (`SqlAlchemyPharmacyRepository`/
`SqlAlchemyPharmacyBranchRepository`/`SqlAlchemyPharmacyStaffAssignmentRepository`),
same "real module-to-real module call, no shared port" pattern
Prescriptions' own `ConsultationsAdapter` already established for calling
into Consultations — **no port/Protocol needed once both sides are real**,
so this isn't a `PharmacyPort`-implementing class, just a plain adapter
class referenced directly by type hint (matching how `ProvidersAdapter`/
`ConsultationsAdapter` are already referenced in Prescriptions'
application-layer constructors).

One deliberate **behavioral tightening**, not just a plumbing swap:
`is_pharmacist_authorised` now requires the active staff assignment's
`assignment_role == "PHARMACIST"` specifically — the mock had no role
model at all, so it treated *any* active staff assignment (a cashier, a
warehouse clerk) as an authorised pharmacist. Spec 30.4's own test list
calls this out by name ("warehouse staff cannot review a prescription"),
so this is a correctness fix that happens to ride along with the mock
removal, not scope creep.

See `PRESCRIPTIONS_MODULE_HANDOFF.md`'s new §0a for the full writeup,
including which of its own sections now describe removed code (kept for
historical context, not current state).

## 2026-08-02 update — gaps 6 and 7 closed

A cross-module session working all four handoffs' outstanding lists (see
`OUTSTANDING_WORK_REPORT_2026-08-02.md`) took this module's next-session
item 1 and gap 7. No migration, no new permission, no service-layer change.

- **Gap 6 — the two missing back-office listing-search filters — closed.**
  `PharmacyListingRepository.search_back_office` now accepts
  `classification` and `recalled`, and `back_office_routes.search_listings`
  exposes them. `recalled` keys off `recalled_at` (the recall record)
  rather than `status = 'RECALLED'` (the operational consequence, which
  can be lifted independently) — the timestamp is the truthful answer to
  "has this been recalled".
- **Gap 7 — no `.http` collection — closed.** `api-tests/
  pharmacies-self-service.http` (30 requests: profile, branches, operating
  hours, staff, listings, effective-dated prices, inventory
  receipt/adjustment/movements/quarantine, the import state machine, and
  the public marketplace reads) and `api-tests/pharmacies-back-office.http`
  (14 requests, including the two new filters), both indexed in
  `api-tests/README.md`. `TC-PHAR-SS-*` / `TC-PHAR-BO-*` are the new test-
  case prefixes. The self-service file's header spells out why there is no
  "create pharmacy" request to send.
- **Tests: 6 → 7.** `test_back_office_listing_search_filters_by_classification_and_recall`
  covers both filters, their combination, and the unfiltered baseline. It
  sets `recalled_at` directly through the session because 16.7-16.10 still
  have no route layer (gap 1) — the filter is what it tests, not how a
  listing comes to be recalled.

Gap 8's coverage list is otherwise unchanged: staff-role edge cases, branch
capability gating, price effective-dating, quarantine, reconciliation and
the 23.5 isolation rules are all still untested here.

## Other known gaps (roughly priority order)

1. **Section 16.7-16.10 (order search, operational cancellation, inventory
   correction, recall response) have no route layer** — blocked on
   sections 14-15 existing (there's no order/fulfilment table yet).
   **Note (2026-08-02):** sections 14-15 themselves are effectively
   superseded — the Orders module built cart/checkout/placement/payment/
   cancellation/collection on its own tables instead, and Pharmacies'
   dormant order tables are documented as Orders-superseded in
   `domain/models.py`. What remains genuinely Pharmacies-side here is
   inventory correction and recall response.
2. **Bulk catalogue import is a state machine only, not real parsing** —
   unchanged from the first session; `import_service.py`'s docstring
   still spells this out.
3. **Spec 12.1/12.2** (search Medication Catalogue proxy, request a
   missing catalogue item) still skipped — unchanged.
4. **Classification vocabulary translation is a stopgap** — unchanged
   (`listing_service._CLASSIFICATION_MAP`).
5. **Listing moderation policy is a documented guess** — unchanged
   (`_MODERATION_REQUIRED_CLASSIFICATIONS`).
6. ~~**Back-office listing search (16.5) doesn't support the spec's
   `classification`/`recalled` filters**~~ — **closed 2026-08-02**, see the
   update section above.
7. ~~**No `.http` REST Client collection**~~ — **closed 2026-08-02**:
   `pharmacies-self-service.http` and `pharmacies-back-office.http`.
8. **Test coverage is still light, not a full suite.** 6 tests now (up
   from 2), covering: the sections 11-13 happy path, negative-balance
   rejection, back-office administration (search/detail/suspend/
   reinstate/hide/publish/branch-suspend/listing search/approve/reject),
   idempotency replay+conflict, the real Onboarding→Pharmacies approval
   flow, and the marketplace rate limit. Still no coverage for: staff-role
   validation edge cases, branch capability checks (controlled-medicine-
   capable gating), price history/effective-dating, quarantine,
   reconciliation, or horizontal/vertical access isolation (spec 23.5 — a
   branch user cannot access another branch — `require_pharmacy_staff`/
   `get_branch_scoped` implement this but it's still untested).

## Verifying the current state

```bash
cd backend
export PATH="/opt/homebrew/opt/libpq/bin:$PATH"   # per project memory: needed for pytest
.venv/bin/alembic upgrade head                     # applies cleanly, verified this session
.venv/bin/python -m pytest tests/test_pharmacies_module.py -q   # 6 passed, verified this session
```

A full-suite regression run (`pytest tests/ -q`) was run in the background
near the end of this session to check the shared-file edits
(`app/core/rate_limit.py`, `app/modules/onboarding/application/outbox_dispatcher.py`)
for side effects on other modules' tests. **It finished clean: 577 passed
in 424s, zero failures.** One pre-existing, order-dependent flake was
noticed along the way in an earlier partial run
(`tests/test_registration.py::test_concurrent_duplicate_registration_is_rejected_cleanly` —
a timing race between two unique-constraint violations, email vs. mobile,
in an unrelated registration test) but did not reproduce in this full
run, and passed reliably (3/3) in isolation — confirmed unrelated to
anything touched this session.

## Suggested order for the next session

Both integration gaps are now closed (see above), so the next session can
go straight at the module's own remaining work:

1. ~~Add the two missing back-office listing-search filters~~ — **done
   2026-08-02**, see the update section above.
2. Start section 14 (cart/checkout) — still the biggest remaining piece
   (stock reservation with FEFO batch allocation under row-level locking,
   price/stock re-validation at checkout, OTC vs. prescription vs. mixed
   order branching) and depends on the Payments/Delivery/Promotions port
   contracts in spec section 25.9-25.15 (already read — see the top of
   this document; no further spec-reading needed before starting this).
3. Sections 15 (pharmacist/order operations — prescription review,
   substitution, picking/packing/dispatch/collection) and 16's remaining
   order-cancellation/recall endpoints depend on section 14 existing
   first. Real dispense-claim coordination with Prescriptions (now that
   the adapter is real, see above) should make this integration
   realistic to build and test end-to-end for the first time.
4. Bulk import row-level parsing (gap 2 in "Other known gaps") remains a
   reasonable side-track whenever section 14 work is blocked on design
   decisions — it doesn't depend on anything above.
