# Outstanding-work session — 2026-08-02

Worked the outstanding lists in all four module handoff documents
(`ORDERS_MODULE_HANDOFF.md`, `NUTRITION_MODULE_HANDOFF.md`,
`PHARMACIES_MODULE_HANDOFF.md`, `PRESCRIPTIONS_MODULE_HANDOFF.md`). Each of
those documents now carries its own dated section describing its side of
this work; this file is the cross-cutting summary.

## What was decided before any code was written

The four lists together hold roughly forty open items, and they are not the
same size. Some are whole iterations with their own tables, services and
route groups (Orders' requote/substitution, Orders' `DELIVERY` fulfilment,
Nutrition's Iteration 5 assignments, Pharmacies' section 14). Others are
bounded — a missing filter, a missing read endpoint, a documented bug, a
capability declared but never wired up.

**The bounded items were taken, the iterations were not.** Six items across
four modules were closed completely — each with tests, each verified —
rather than one iteration left half-built. The reasoning: a half-built
iteration is worse than an unstarted one, because the next session has to
work out which half exists; a closed bounded item is simply gone from the
list. Every headline iteration is untouched and still described exactly as
its handoff described it.

Two constraints shaped the selection, both from the repo's own history:

- **No schema migration.** This repo runs concurrent Claude Code sessions
  (`[[project-parallel-agent-sessions]]`), and a migration is the change
  most likely to collide. Every item below was chosen partly because it
  needed no DDL. `alembic check` reports no drift.
- **No new permission code.** Adding one means editing
  `identity/domain/enums.py` and `scripts/seed_roles_permissions.py` — two
  heavily shared files — and re-seeding every environment. Three of the
  endpoints below consume permission codes that were **already declared and
  seeded but unreachable**, which is the cleanest possible evidence they
  were the right endpoints to build.

## What was closed

### 1. Prescriptions — unblocking a prescription erased its dispensing history *(real bug)*

`BackOfficeService.unblock_dispensing` set `fulfilment_status` to
`NOT_DISPENSED` unconditionally. The line was literally:

```python
new_status = "NOT_DISPENSED" if items else "NOT_DISPENSED"
```

`RecallService.lift_recall` copied the same behaviour — the handoff flagged
the copy as "worth fixing in the same pass", but not what it costs.

**The consequence:** block (or recall-block) a prescription that has been
partially dispensed, then unblock it, and it reports `NOT_DISPENSED` while
its `prescription_item_balances` still record the dispensed quantity. The
headline status and the balances disagree, and the status is the one a
patient and a pharmacist read first. No existing test could see it: every
one of them blocked a prescription that had never been dispensed, where the
wrong answer and the right answer are the same string.

**Fixed** by extracting the rule `DispensingService` already implemented
into `application/fulfilment_status.py::derive_fulfilment_status` — a pure
function over the balance counters, following
`orders/application/parent_status.py`'s precedent — and calling it from all
three sites. `BackOfficeService` and `RecallService` each gained an
`ItemBalanceRepository`.

A note preserved in that module's docstring: it reads the base counters,
never the `available_quantity`/`available_fills` generated columns, because
a balance mutated earlier in the same transaction has those columns expired
and touching one raises `MissingGreenlet` under async SQLAlchemy. That is
the bug this codebase already learned once (Prescriptions handoff §2.1.10).

### 2. Prescriptions — fulfilment history, for three audiences

Handoff §7.10 (patient fulfilment history, spec 12.8, "a documented scope
cut made under time pressure") and §7.11 (no dispensation read endpoint at
all — the test suite fetched a dispensation id through the DB session as a
stand-in). Both closed by one read service,
`application/fulfilment_query_service.py`, and one DTO converter,
`api/dto.py`:

| Endpoint | Audience | Scope |
|---|---|---|
| `GET /patients/me/prescriptions/{id}/fulfilments` | patient | own prescription only; another patient's 404s |
| `GET /pharmacy/prescriptions/{id}/fulfilments?pharmacyId=` | pharmacy | dispensations filtered to that pharmacy |
| `GET /back-office/prescriptions/{id}/fulfilments` | back office | unscoped — dispute investigation needs every pharmacy in one place |

Each item reports authorised / dispensed / claimed / remaining quantity and
fills; each dispensation reports its lines with reversals netted out.
Remaining comes from the balance counters, **not** from re-summing
dispensation items: the balance is the row the concurrency control locks,
and re-summing would be a second, unlocked opinion of the same number.

Permissions: `PRESCRIPTION_FULFILMENT_READ_SELF` and
`PRESCRIPTION_FULFILMENT_READ`, both declared and seeded since session 1,
both unreachable until now.

**One access-control hole was found and closed during this work, in code
written earlier in the same session.** The pharmacy endpoint takes
`pharmacyId` as a query parameter, and the first implementation checked
only that *that pharmacy* held an access grant — so any caller holding
`PRESCRIPTION_FULFILMENT_READ` could name a competitor's pharmacy id and
read its dispensing activity on any prescription that pharmacy had touched.
Writing the test for "a stranger pharmacy is refused" is what surfaced it.
`require_pharmacy_access` now checks **both** that the caller is an active
PHARMACIST at the named pharmacy (via `PharmaciesAdapter`) and that the
pharmacy holds a live grant. Both failures return `PRESCRIPTION_NOT_FOUND`,
never 403 — otherwise the endpoint becomes an enumeration oracle.

### 3. Pharmacies — the two missing back-office listing-search filters

Handoff gap 6 and next-session item 1. `search_back_office` now accepts
`classification` and `recalled`. `recalled` keys off `recalled_at` (the
recall record) rather than `status = 'RECALLED'` (the operational
consequence, which can be lifted independently) — the timestamp is the
truthful answer to "has this been recalled".

### 4. Pharmacies — the missing `.http` collection

Handoff gap 7; every other module had one. Two files, both indexed in
`api-tests/README.md`:

- `api-tests/pharmacies-self-service.http` — 30 requests: profile,
  branches, operating hours, staff, listings, effective-dated prices,
  inventory receipt/adjustment/movements/quarantine, the catalogue-import
  state machine, and the public marketplace reads.
- `api-tests/pharmacies-back-office.http` — 14 requests, including the two
  new filters.

The self-service file's header explains why there is no "create pharmacy"
request to send (Onboarding owns that, and the first staff assignment
cannot come from an endpoint that requires an existing one), and points at
the two ways to bootstrap.

The new fulfilment and review-queue endpoints were also added to
`prescriptions-self-service.http`, `prescriptions-pharmacy.http`,
`prescriptions-back-office.http` and `nutrition-back-office.http`, and
`orders-customer.http`'s header no longer says `ALL_OR_NOTHING` is
rejected.

### 5. Nutrition — the plan-version review queue

Nutrition's next-session item 1 named this explicitly:
"`SqlAlchemyNutritionPlanVersionRepository.list_pending_review` exists and
is currently unused — it is the query a back-office queue endpoint needs".
Submitting a plan version for review moved it to `PENDING_REVIEW` where
nobody outside its own engagement could see it, so the whole
`submit_for_review` path had no consumer.

`GET /back-office/nutrition/plan-versions/pending-review` is that consumer.
`NutritionPlanService.list_pending_review` pairs each version with its plan
(a queue row naming no plan, engagement or submitter is not actionable) and
is the one deliberately **non**-engagement-scoped read on that service —
which is the point: a queue filtered to the caller's own engagements shows
a back-office reviewer nothing.

Gated on `NUTRITION_ENGAGEMENT_SEARCH`, the existing "read across
engagements" back-office code. Deciding still runs through `review()`,
which keeps its engagement-membership check — surfacing the queue grants no
authority over its contents, and a test asserts exactly that.

**Iteration 5 proper (assignments) was deliberately not started.** It is
two tables, a migration, a service, a route group and the patient
active-plan reads; starting it here would have produced the half-built
state this session set out to avoid. It remains item 1 on that module's
list, described as session 5 left it.

### 6. Orders — `ALL_OR_NOTHING` checkout mode

The one bounded item on Orders' "Explicitly NOT built" list; everything
else there is an iteration. Previously rejected at checkout creation with
`ORDER_CHECKOUT_MODE_NOT_SUPPORTED`.

`ALL_OR_NOTHING` now places the whole basket or none of it, failing with a
new 409 `ORDER_CHECKOUT_ALL_OR_NOTHING_UNAVAILABLE` that says which reason
applies: `CHECKOUT_ITEM_NOT_PLACEABLE` (a non-`VALID` line would otherwise
be silently dropped — BEST_EFFORT's whole point, and exactly what this mode
forbids) or `SELLER_GROUP_NOT_PLACEABLE` (a branch group failed offer
re-validation or stock reservation).

**The one structural change is worth understanding before touching
placement again.** Stock reservation now runs for every branch group
*before* the first `Order` row is written (`_reserve_groups`), instead of
inline in the per-group build loop. The reason is `get_db`: it **commits**
rather than rolls back when an expected `AppError` is raised, because
services throughout this codebase stage legitimate side effects alongside a
business rejection. An aborting placement therefore cannot rely on a
rollback to undo reservations it already took — it must release them
explicitly, and must have nothing else half-written when it does. Reserve
first, decide, then build.

Per-group semantics are unchanged in both modes: one unreservable line
still rejects its whole branch group.

## Verification

| Check | Result |
|---|---|
| Full suite before this session | **700 passed**, 0 failed (10m 07s) |
| Full suite after | **717 passed**, 0 failed (10m 04s) |
| `make lint` (`ruff check` + `ruff format --check`) | clean (608 files) |
| Affected module suites re-run after formatting | 136 passed (Prescriptions ×2, Orders, Nutrition, Pharmacies) |
| `alembic check` | no new upgrade operations (no migration added) |
| `python -m scripts.export_openapi` | 399 paths (395 before — the four new endpoints) |

17 new tests, and the 700 that existed before all still pass:

- `tests/test_prescriptions_fulfilment.py` — **10, new file.** One pure
  unit test of `derive_fulfilment_status` across every outcome (including
  "an open claim is not a dispensation"), three on status restoration after
  block/unblock and recall/lift, six on the three endpoints — including
  both BOLA paths (cross-patient, and the stranger-pharmacy hole described
  above).
- `tests/test_orders_module.py` — **4**: ALL_OR_NOTHING placing every
  seller order; a failure leaving no order and zero reserved stock with the
  checkout still usable; an unattached prescription line refusing
  placement; an unknown mode still 422ing.
- `tests/test_nutrition_module.py` — **2**: queue contents before
  submission / after submission / after decision, plus permission gating
  and the "the queue grants no authority" assertion.
- `tests/test_pharmacies_module.py` — **1**: both filters, their
  combination, and the unfiltered baseline (6 → 7 tests in that file).

One shared test helper changed: `_create_issued_prescription` in
`tests/test_prescriptions_lifecycle.py` gained an `authorised_fills`
keyword, default 1, so a two-pharmacy dispensing scenario is expressible.
Behaviour for every existing caller is unchanged.

### Not done, and deliberately so

**Nothing was committed.** The working tree held ~398 modified files from
the 2026-08-01 production-readiness pass before this session started, and
committing would have mixed that pass with this work. `git status` will
show both.

**The dev container was not migrated or re-seeded.** No migration and no
new permission were added, so nothing here needs it — but
`PRESCRIPTIONS_MODULE_HANDOFF.md` §0.7's standing note about
`f4c9c4edb6b0` is still outstanding from an earlier session.

## What is still outstanding, by module

Unchanged from the handoffs except where marked. These are the items this
session judged too large to take without leaving something half-built.

**Orders** — requote / `proposeChange` / substitution (item 1, needs the
`financial_version` column and a re-pricing path); `DELIVERY` fulfilment
(item 2); returns and disputes (item 3); sagas (item 4); the rest of spec
24.1's job list (item 5); standalone refunds (item 6); deleting Pharmacies'
dormant tables (item 7); partial prescription fulfilment (item 8).

**Nutrition** — Iteration 5 assignments (item 1, minus the review queue
built here); Iterations 6-7 patient execution and progress reviews (item
2); a real Consent module (item 3); Identity's missing date-of-birth/sex
(item 4); the scheduled-task loop (item 5, best built with Iteration 5's
assignment expiry); a real Food Catalogue (item 6); the external safety
adapters (item 7).

**Pharmacies** — inventory correction and recall response (gap 1; note that
sections 14-15 themselves are effectively superseded by the Orders module,
which built checkout/placement/payment/cancellation/collection on its own
tables); bulk-import row parsing (gap 2); the Medication Catalogue proxy
(gap 3); classification vocabulary translation (gap 4); moderation policy
(gap 5); test breadth (gap 8 — staff-role edge cases, branch capability
gating, price effective-dating, quarantine, reconciliation, and the spec
23.5 isolation rules).

**Prescriptions** — medication-recall event consumption (§11.1, still the
highest-clinical-risk unbuilt piece); applying `f4c9c4edb6b0` to the dev
container (§11.2); widening coverage toward spec §27's ~150 scenarios
(§11.3); whether `DISCARDED` needs a prescriber-facing endpoint (§11.4);
then §7's rate limiting, controlled-medicine control set, substitution
policy engine, secure messaging, remaining scheduled jobs, and general
event consumption.

**Repo-wide** — `PRODUCTION_READINESS.md`'s P0 list is untouched by this
session and dominates all of the above for shipping purposes: no CI/CD, every
external integration still a mock, single-instance runtime, dev-only
compose file, no observability, no secrets management, and HMAC standing in
for prescription digital signatures.
