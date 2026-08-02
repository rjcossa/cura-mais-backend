# Orders Module — Handoff Document

**Written:** 2026-07-26, first pass. **Updated:** 2026-07-26 (session 2),
2026-07-30 (sessions 3 and 4, the latter building Iteration 4 — prescription
orders), then **2026-08-01 (production-readiness pass — no new iteration,
but the outbox dispatcher now actually delivers; see immediately below)**.

**Spec source:** `/Users/rjcossa/Downloads/health-platform-orders-backend-specification.md`
(6,926 lines, sections 1-37). **The entire spec has been read** — no
further spec-reading is required before continuing this module. It is
written for a Java/Spring Boot stack and assumes several modules
(Payments, Promotions, Delivery, Medication Catalogue, Marketplace Cart)
that don't exist in this codebase; see "Architecture decisions" below for
how it was adapted.

## 2026-08-02 — `ALL_OR_NOTHING` checkout mode (no new iteration)

A cross-module session working all four handoffs' outstanding lists (see
`OUTSTANDING_WORK_REPORT_2026-08-02.md`). It took the one bounded item on
this module's "Explicitly NOT built" list — `ALL_OR_NOTHING`, previously
rejected at creation with `ORDER_CHECKOUT_MODE_NOT_SUPPORTED` — and left
items 1-8 of "Suggested order" untouched. **No migration, no new
permission, no new setting**; `checkout_mode` and its CHECK constraint have
admitted both values since session 1.

**What it does.** `ALL_OR_NOTHING` places the whole basket or none of it,
failing with a new 409 `ORDER_CHECKOUT_ALL_OR_NOTHING_UNAVAILABLE` whose
`details` say which of the two reasons applies:

- `CHECKOUT_ITEM_NOT_PLACEABLE` — any checkout item is not `VALID` at
  submission. Placement otherwise silently drops non-`VALID` lines, which
  is BEST_EFFORT's whole point and exactly what this mode forbids (a
  prescription-required line with nothing attached is the common case).
- `SELLER_GROUP_NOT_PLACEABLE` — a branch group failed offer
  re-validation or stock reservation. BEST_EFFORT records it as a
  `REJECTED` seller order alongside its healthy siblings; here it aborts
  the placement.

**The one structural change, and the reason for it.** Stock reservation
now runs for **every** branch group *before* the first `Order` row is
written (`_reserve_groups` / `_GroupReservation`), rather than inline in
the per-group build loop. `get_db` **commits rather than rolls back on an
expected `AppError`** (services routinely stage side effects alongside a
business rejection — see its docstring), so an aborting placement cannot
rely on a rollback to undo reservations it already took: it releases them
explicitly, and it must have nothing else half-written. Hence reserve
first, decide, then build.

Per-group semantics are unchanged in both modes: one unreservable line
still rejects its whole branch group and releases what that group had
taken, because partial-group splitting needs the change-request machinery
item 1 owns.

**Tests:** four in `tests/test_orders_module.py` — a two-seller
ALL_OR_NOTHING placement succeeding, a failed one leaving *no* order and
*zero* reserved stock on the healthy branch (with the checkout still
usable), an unattached prescription line refusing placement, and an
unknown mode still 422ing. `test_multi_seller_checkout_creates_one_order_two_seller_orders`
and the BEST_EFFORT rejection tests all still pass, which is what the
reservation restructure needed to prove.

## 2026-08-01 — production-readiness pass (no new iteration)

A repo-wide remediation pass (see `PRODUCTION_READINESS.md`) touched this
module in one substantive way, plus one that removes a long-standing tax.

**The outbox dispatcher was a silent no-op, and now delivers.**
`application/outbox_dispatcher.py`'s `_deliver` was `return None`: every
row was marked `PROCESSED` without anything happening, so **no customer was
ever notified of order placement, payment, confirmation, readiness,
cancellation or refund.** The rows were always written correctly — only
delivery was missing.

It now follows Appointments' dispatcher as its template:

- `_CUSTOMER_NOTIFICATIONS` maps 19 customer-facing event types to a
  notification template code and channel. Everything else
  (`CHECKOUT_CREATED`, `SELLER_ORDER_CREATED`, the reconciliation signals,
  ...) is an audit/projection row or a seller-side workflow signal and stays
  silent — but now by an explicit table lookup that misses, not by a
  function that ignores its argument.
- `_resolve_customer_user_id` walks `customerUserId` -> `orderId` ->
  `sellerOrderId` -> `orders.customer_user_id`, so a service does not have
  to remember to denormalise the recipient into every payload. Several
  events (`SellerOrderConfirmed` among them) carry only a seller order id.
- A payload may still override with its own `notificationCommand`/
  `channel`, so a later iteration can pick a more specific template without
  touching the table.

Two things deliberately left as-is: **seller-facing notifications are not
delivered** (a seller is a pharmacy reached through its own staff records,
not a single `users` row — picking the right recipient among them is a
design decision this port does not carry), and `get_sms_adapter()` remains
a stdout mock, so this makes the module *correct*, not yet *delivering to
real phones*.

Three tests cover it in `tests/test_orders_module.py` (search `outbox`):
delivery of `OrderPlaced`, recipient resolution from a seller-order-only
payload, and the deliberate silence on audit-only events.

**Also:** the `fk_pharmacy_order_inventory_reservation` autogenerate
artifact that every migration in this repo had to hand-strip is gone — see
"Suggested order" item 7 for what that changes.

## Session 4 (2026-07-30) — what changed

Closed session 3's "Suggested order" item **1 — Iteration 4, prescription
orders**, the one substantial item that had been deferred three sessions
running. Items 2-8 are untouched; the list at the bottom has been rewritten.

1. **A real Prescriptions adapter** —
   `infrastructure/prescriptions_adapter.py`. Unlike
   `pharmacies_adapter.py`, which writes to Pharmacies' tables directly
   because Pharmacies has no reservation *service*, this one drives
   Prescriptions' **own application services**
   (`DocumentAccessService`, `PharmacyReviewService`, `DispensingService`).
   The quantity/fill arithmetic that stops a script being over-dispensed
   lives in `DispensingService` behind a row lock on
   `prescription_item_balances`; reimplementing it on the Orders side would
   mean two writers racing for the same authorised quantity. Prescriptions'
   error vocabulary is translated into Orders codes at the boundary so no
   Orders endpoint ever returns a `PRESCRIPTION_*` code.
2. **`order_prescription_allocations`** (spec 19.12) plus two nullable
   columns on `order_checkout_items` (`prescription_id`,
   `prescription_item_id`, paired by a CHECK). The allocation is the
   Orders-side answer to "which prescribed line does this order line
   consume, how far has it got, and what does cancellation have to
   release" — questions the seller order's single aggregate
   `prescription_status` can't answer once a seller order has two
   prescribed items.
3. **The full flow, end to end**, each step against real Prescriptions
   records:
   - `POST /order-checkouts/{id}/items/{itemId}/prescription` (spec 10.5) —
     the customer attaches a prescription. Validated for ownership,
     dispensability, an active line authorising *this exact catalogue
     item*, remaining quantity, and unit agreement. The item flips
     `ACTION_REQUIRED -> VALID` and becomes placeable. **Which line applies
     is resolved server-side** from the listing's
     `medication_catalogue_item_id` — a client naming its own
     `prescriptionItemId` could point a cheap listing at an expensive
     line's authorisation.
   - **Placement puts a prescribed group in `AWAITING_SELLER`**, not
     `AWAITING_PAYMENT`. Stock is still reserved (asking a pharmacy to
     commit without holding the stock would make an acceptance
     meaningless), but nothing is payable. The group gets an
     `action_deadline`, a `SELLER_RESPONSE_REQUIRED` action addressed to
     `PHARMACIST`, one allocation row per prescribed line, and a
     `DISPENSING` access grant into Prescriptions so the pharmacist can
     actually read what they're being asked to review.
   - `POST /seller-orders/{id}/accept` (spec 12.3) — **`accept` exists
     again.** It writes a real `PrescriptionPharmacyReview`, resolves the
     pharmacist's action, opens the customer's `PAYMENT_REQUIRED` one, and
     only then starts the payment clock.
   - `fulfilment/start` **claims** the prescribed quantities (a real
     `PrescriptionDispenseClaim`), which is what stops the same script
     being dispensed elsewhere while this order is picked.
   - `collected` records the **dispensation** — the handover *is* the
     dispensing event, and it moves the prescription's own
     `fulfilment_status`.
   - `reject` now also accepts `AWAITING_SELLER` (the pharmacist declining
     to dispense), releasing the stock and rejecting the review.
4. **Cancellation releases live claims.** `_unwind_prescriptions` is the
   prescription analogue of releasing reserved stock, and matters for the
   same reason: a claim that outlives its order silently subtracts from
   what the patient may still be dispensed elsewhere. **An already-dispensed
   allocation is deliberately left alone** — cancelling the commercial order
   refunds the money and returns the stock, but it cannot un-take a dose,
   and reversing the dispensation would tell the prescription it may be
   filled again. Reversal is Prescriptions' own pharmacist-attested act.
   `AWAITING_SELLER` was also added to every requester's eligibility set:
   nothing is paid and no pharmacist has committed, so it is the
   weakest-commitment state there is.
5. **A fifth scheduled job** — expire `AWAITING_SELLER` seller orders past
   their `action_deadline`, releasing the stock. The same leak the unpaid
   expiry job closes, one state earlier: before this, a dispensary that
   simply never looked at an order held its stock forever. New setting
   `order_seller_response_deadline_minutes` (1440 — generous next to the
   payment deadline on purpose: this clock runs against a dispensary's
   working day, not a customer at a checkout page).
6. **A pharmacist, not just any branch staff.** Every prescription path
   goes through `is_pharmacist_authorised`, which checks the `PHARMACIST`
   assignment role specifically. Orders' other seller endpoints accept any
   active staff assignment, so a warehouse clerk holding
   `SELLER_ORDER_ACCEPT` gets `ORDER_PRESCRIPTION_PHARMACIST_REQUIRED`
   (403). That is intended, not an accident of reuse — spec 30.4's own test
   list calls it out.
7. **New read endpoints**: `GET /orders/{id}/prescription-allocations`
   (customer) and `GET /seller-orders/{id}/prescription-allocations` (the
   dispensing queue view). Both inherit the module's 404-not-403 BOLA rule
   from the parent lookup.
8. **No permission codes were added**, again. `accept` reuses
   `SELLER_ORDER_ACCEPT` (it is literally what that grant is for),
   attachment reuses `ORDER_CHECKOUT_CREATE_SELF` (part of building your own
   checkout — the real boundary is the object-level ownership check against
   Prescriptions), and the allocation reads reuse the existing read codes.
9. **New migration** `1dd72551861f_orders_module_prescription_allocations.py`,
   additive on top of Nutrition's `2b9146a5c674`. Upgrade/downgrade/
   re-upgrade verified clean. Both the usual autogenerate artifacts stripped
   by hand.
10. **Ten new tests; the file now collects 37.** (Session 3's handoff
    recorded 26 for its own end state; the file actually held 27 — the
    numbers below are counted from `--collect-only`, not carried forward.)
    New: the full
    attach → accept → pay → claim → ready → dispense flow with balance
    assertions at each step and all four prescription external-reference
    types on the back-office timeline; another patient's prescription
    rejected as 404; quantity over what's authorised; a prescription for a
    different medication; a cancelled prescription; a non-pharmacist clerk
    refused; incomplete attestation refused with nothing moved; pharmacist
    rejection releasing stock while leaving the prescription fully
    available; cancellation mid-pick releasing the claim; and the
    unanswered-order expiry job (with its idempotent second tick).

## Session 3 (2026-07-30) — what changed

This session worked through session 2's own "Suggested order for the next
session" list, closing items **1, 3, 4, 5, 7, and 8** and part of 6.
**Item 2 (Iteration 4, prescription orders) is the one substantial item
left untouched** — see "Suggested order" at the bottom, which has been
rewritten.

1. **`order_required_actions` and `order_external_references`**
   (spec 19.10, 19.11) — item 1, built to the spec's DDL without trimming.
   Placement now opens a `PAYMENT_REQUIRED` action (audience `CUSTOMER`,
   deadline = the seller order's new `payment_deadline`) per
   successfully-reserved seller order; payment resolves it; cancellation,
   rejection, payment failure, and expiry all cancel it.
   `application/required_action_service.py` owns every transition so the
   four writers can't drift. External references are registered for
   `INVENTORY_RESERVATION`, `PAYMENT_INTENT`, `PAYMENT_CAPTURE`, and
   `REFUND`, and surfaced through a new back-office
   `GET /back-office/orders/{id}/timeline`.
2. **Cancellation with real compensation** (spec 6.9, 11.6-11.8, 12.9,
   13.5, 19.17) — item 5, plus the back-office half of item 4. New
   `order_cancellations` table and `application/cancellation_service.py`.
   Customer, seller, and back-office requesters each get their own
   eligibility set (`_ELIGIBLE_BY_REQUESTER`) — a customer loses the right
   to cancel unilaterally once the pharmacy reaches `PROCESSING`/`READY`,
   the seller and back office don't. Compensation is real: a `RESERVED`
   seller order has its reservation released; a `COMMITTED` one has the
   sold units returned to Pharmacies' `on_hand_quantity` via a new
   `PharmaciesAdapter.return_stock` (`RETURN_TO_STOCK` movement); a `PAID`
   one is refunded through the Payments mock, recorded as a `REFUND`
   payment allocation plus a `REFUND` external reference. Endpoints:
   `POST /orders/{id}/seller-orders/{sid}/cancel`, `POST /orders/{id}/cancel`,
   `GET /orders/{id}/cancellations/{cid}`,
   `POST /seller-orders/{sid}/cancel`, and
   `POST /back-office/orders/{id}/cancel[?sellerOrderId=]`
   (`ORDER_CANCEL_OVERRIDE`).
3. **Seller-side write actions** (spec 12.4, 12.6, 12.8, and the collection
   half of 12.7) — item 4. New `application/fulfilment_service.py`:
   `reject` (from `AWAITING_PAYMENT`, releases the reservation),
   `fulfilment/start` (`CONFIRMED -> PROCESSING`), `ready`
   (`PROCESSING -> READY`), and `collected` (`READY -> COMPLETED`).
   **This makes parent status `FULFILLED` reachable for the first time.**
   Every write honours `If-Match`. **`accept` (12.3) is deliberately not
   built** — nothing in this build produces `AWAITING_SELLER`, because
   placement already evaluates every precondition the spec lists for
   accept; see that service's module docstring for the full reasoning and
   what changes with Iteration 4.
4. **Scheduled jobs** (spec 24.1) — item 3. New
   `application/scheduled_tasks.py`, wired into `app.main`'s lifespan
   alongside every other module's loop. Four jobs: expire checkout
   sessions, **expire unpaid seller orders past their `payment_deadline`,
   releasing their reserved stock** (the leak Iteration 3 introduced and
   nothing reclaimed), expire overdue required actions, and reconcile
   parent status/`active_seller_order_count` against the children. Each
   claims its batch with `FOR UPDATE SKIP LOCKED` and is bounded by
   `order_scheduled_task_batch_size`. `run_once()` returns per-job counts
   so tests assert the work rather than inferring it.
5. **A real pre-existing bug fixed.** `handle_payment_completed` committed
   the stock and set the *reservation projection* to `COMMITTED`, but left
   `seller_orders.inventory_status` at `RESERVED`. Harmless until something
   read it — cancellation does, and took the "release a reservation" branch
   (a no-op, since `reserved_quantity` was already zero) instead of
   returning the sold units to stock. Found by
   `test_customer_cancel_after_payment_refunds_and_restocks`.
   `handle_payment_failed` had the same omission and was fixed too.
6. **`order_recalculation.py`** — extracted the parent roll-up that
   `PaymentService` had privately. Its version recomputed `status` and
   `captured_amount` but never `active_seller_order_count`, which was
   correct only because nothing yet moved a seller order to a terminal
   state after placement. Cancellation does, so the count is now recomputed
   from the children rather than nudged.
7. **`.http` REST Client collection** — item 8. `orders-customer.http`,
   `orders-seller.http`, `orders-back-office.http`, registered in
   `api-tests/README.md`.
8. **Pharmacies' dormant schema documented** — item 7. Chose documentation
   over deletion (fifteen tables in another module's schema, with
   concurrent work in flight). `app/modules/pharmacies/domain/models.py`'s
   docstring now names all fifteen dead tables, says Orders supersedes
   them, names the six Pharmacies tables Orders *does* really use, and
   records the `fk_pharmacy_order_inventory_reservation` drift. This turned
   out to matter concretely: `pharmacy_order_cancellations` already owns the
   index name `ix_order_cancellations_order`, and since Postgres index names
   are unique per schema, Orders' own equivalent had to be renamed
   `ix_orders_cancellations_order` (a `DuplicateTableError` on first
   migration run, not a hypothetical).
9. **New migration** `0a7302ee33de_orders_module_required_actions_external_.py`
   — additive on top of Nutrition's `4778d39bb2f5` (the shared dev DB's head
   when this session started). Upgrade/downgrade/re-upgrade verified clean.
   Both the usual autogenerate artifacts stripped by hand (documented in
   the migration's own docstring).
10. **New settings** in `app/core/config.py`:
    `order_checkout_ttl_minutes` (15, was a module constant),
    `order_payment_deadline_minutes` (30),
    `order_scheduled_task_interval_seconds` (60),
    `order_scheduled_task_batch_size` (100).
11. **Test suite grew from 15 to 26.** New: required-action open/resolve
    lifecycle, pre-payment cancellation releasing the reservation,
    post-payment cancellation refunding and restocking (with a back-office
    timeline assertion on all four external-reference types),
    customer-cannot-but-seller-can cancel a `PROCESSING` order, the full
    collection lifecycle reaching parent `FULFILLED`, out-of-order
    fulfilment calls and stale `If-Match` both rejected, seller reject
    releasing stock plus cross-pharmacy scope denial plus an assertion that
    `internalComments` never reaches the customer's view, parent-order
    cancel across two seller orders, back-office override cancelling a
    `READY` order a customer cannot, the expiry job releasing stock and
    being idempotent, and the reconciliation job correcting a drifted
    parent. **Full suite: 634 passed, 0 failures** (610 before this
    session; +11 Orders, +13 Nutrition — the same session also worked on
    Nutrition, see NUTRITION_MODULE_HANDOFF.md).

**No permission codes were added.** Every action reuses an existing code:
`ORDER_CANCEL_SELF`, `SELLER_ORDER_REJECT`,
`SELLER_ORDER_CANCELLATION_REQUEST`, `ORDER_CANCEL_OVERRIDE`,
`ORDER_TIMELINE_READ`, and — for the three fulfilment transitions —
`SELLER_ORDER_ACCEPT`, since the Orders spec's own permission list (20.2)
has no fulfilment-start/ready entries and "may progress a seller order this
pharmacy owns" is the closest existing grant (same reasoning the
simulate-payment endpoint reuses `ORDER_CORRECT`).

## What changed in the second session (2026-07-26)

Starting point was the first session's handoff (Iterations 1-2 built: core
order model, checkout/placement, read APIs). This session added
**Iteration 3 — inventory reservation and OTC payment**:

1. **Real stock reservation against Pharmacies' actual inventory**, not a
   mock. Investigated first (see "Architecture decisions" #2 below):
   Pharmacies' `InventoryService` has no reservation method at all
   (`receive_stock`/`adjust_stock`/`quarantine_batch`/`reconcile` only), but
   `PharmacyInventoryBalance` already has real `reserved_quantity` and a
   `GENERATED` `available_quantity` column, so reservation is implemented
   directly against that table (+ `PharmacyInventoryMovement` for audit)
   from `PharmaciesAdapter`, row-locked via `with_for_update()` — this is
   what actually prevents overselling under concurrency, not anything on
   the Orders side. **Not** built against Pharmacies' own
   `PharmacyInventoryReservation`/`...Item`/`...Allocation` models, which
   (like `PharmacyOrder`/`MarketplaceCart` from the first session) exist
   as migrated schema with no repository or service ever built for them.
2. **`checkout_service.submit_checkout` now attempts stock reservation per
   branch group** as part of placement, immediately after offer
   re-validation. If any item in a group fails to reserve, the whole group
   is rejected and any reservations already made for *other* items in that
   same group are released (compensation) — same "reject whole group,
   don't leave partial state dangling" pattern the first session
   established for offer re-validation failures.
3. **New tables**: `order_inventory_reservations` (Orders' own projection/
   reference — spec 19.13, trimmed), `order_payment_allocations` (spec
   19.14, trimmed — one row per seller order, `allocation_type=CAPTURE`
   created directly at initiation, no separate `AUTHORISATION` step, since
   this MVP does immediate OTC authorise-and-capture), `order_processed_events`
   (spec 19.27, trimmed to `event_id`/`event_type`/`processed_at` — just
   enough for idempotent payment-event handling, no external-sequence
   columns since nothing consumes a real sequenced feed yet).
4. **New migration** `alembic/versions/a33f2e6e9f74_...py` (additive, on
   top of the first session's `61c19af83eef` — **not amended**, since that
   revision was already applied to the shared dev DB and another
   concurrent session could depend on its exact ID).
5. **Payment integration reuses the existing shared Payments mock**
   (`app.shared.payments.port.MockPaymentAdapter`/`get_payment_adapter()`)
   — the same one Appointments already uses — rather than inventing a
   second one. Its `request_payment(appointment_id=...)` parameter name is
   a real naming wart (Orders passes a `seller_order_id` into it) —
   functionally fine (it's just an opaque UUID to the mock), cosmetically
   wrong, documented in `application/payment_service.py`'s docstring.
6. **New back-office endpoint**
   `POST /back-office/orders/{orderId}/seller-orders/{sellerOrderId}/simulate-payment`
   stands in for the missing Payments webhook — **exact same pattern**
   `app.modules.appointments.api.backoffice_routes.simulate_payment_event`
   already established (including its own simplification: a fresh
   `event_id` minted per call rather than one the caller controls, so the
   `order_processed_events` idempotency check is real but the practical
   "duplicate delivery" safety net for this endpoint is the *state*-based
   guard in `PaymentService.handle_payment_completed`, not the event-id
   one — tested explicitly in `test_full_otc_payment_flow_reaches_confirmed`'s
   replay assertion).
7. **New customer endpoint** `POST /orders/{orderId}/payments` (spec
   11.5) — initiates payment for one or more seller orders that are
   `AWAITING_PAYMENT` with inventory `RESERVED`.
8. **A seller order can now reach `CONFIRMED` for the first time** —
   `PaymentService.handle_payment_completed` commits the stock reservation
   (Pharmacies' `on_hand_quantity`/`reserved_quantity` both decrease),
   sets `payment_status=PAID`, `commercial_status=CONFIRMED`, updates
   `captured_amount`, and recalculates parent order status via the
   existing `derive_parent_status` (a single confirmed seller order now
   correctly derives parent status `PROCESSING`, not `FULFILLED` —
   `FULFILLED` requires `COMPLETED`, which needs fulfilment, Iteration 5).
   `handle_payment_failed` releases the reservation and moves the seller
   order to `CANCELLED`.
9. Test suite grew from 11 to 15 tests: full OTC payment flow to
   `CONFIRMED` (including a same-outcome replay proving idempotency and a
   direct check of Pharmacies' balance row before/after), payment failure
   releasing stock, insufficient-stock rejection at submit, and rejecting
   payment initiation for a non-`AWAITING_PAYMENT` seller order. All
   passing against real PostgreSQL. Full-suite regression also re-run —
   see "Verifying the current state" below.

## What "done" means here

**Iterations 1-4, plus the required-action, cancellation, and
collection-fulfilment slices of Iteration 5**, from the spec's own section
34 recommended sequence are built, scoped down to what's realistic without
Payments/Promotions/Delivery/Medication-Catalogue/Cart modules existing as
real modules:

- Checkout session creation, retrieval, and submission (placement).
- One parent `Order` + one or more `SellerOrder`s per branch, multi-seller
  best-effort splitting.
- Immutable product/offer/price snapshots on checkout items and order
  items.
- Parent-status derivation as a pure, tested function (spec 16.8, 27.13),
  now also exercised by real payment-driven transitions, not just
  placement.
- Real stock reservation, commit, and release against Pharmacies' actual
  inventory balance (row-locked, audited via movements) — no mock.
- OTC payment initiation and completion/failure handling via the shared
  Payments mock, reaching `CONFIRMED` for the first time.
- Customer, seller, and back-office read APIs, plus payment-initiation
  (customer) and simulate-payment (back-office) write APIs.
- Real integration with Pharmacies (branch/listing/price/inventory) — no
  port/Protocol, direct repository calls per this codebase's established
  adapter pattern.
- Transactional outbox (`orders_event_outbox`), append-only status/item
  histories, immutability triggers on those + pricing components.
- Idempotent checkout creation (shared `idempotency_keys` table) and
  idempotent payment-event handling (`order_processed_events` +
  state-based guards).
- BOLA-resistant access control: customer-to-customer, and seller-to-
  seller (a pharmacy cannot read another pharmacy's seller order).
- **Durable, resolvable required actions** (spec 19.10) with audiences and
  deadlines, opened at placement and closed by payment, cancellation,
  rejection, or expiry.
- **External-reference projections** (spec 19.11) for reservations, payment
  intents, captures, and refunds, surfaced as a back-office support
  timeline.
- **Cancellation with real compensation** (spec 19.17): reservation
  release, sold-stock return, and refund, for customer, seller, and
  back-office requesters with different eligibility sets.
- **The collection fulfilment lifecycle**, `CONFIRMED -> PROCESSING ->
  READY -> COMPLETED`, which makes parent status `FULFILLED` reachable.
- **Prescription orders end to end** (Iteration 4): prescription
  attachment at checkout validated against the real Prescriptions module,
  placement into `AWAITING_SELLER` with a `DISPENSING` access grant and a
  pharmacist-addressed required action, `accept`/`reject` as a real
  `PrescriptionPharmacyReview`, claiming at picking, dispensation at
  collection, and claim release on cancellation.
- **Scheduled jobs** (spec 24.1, five of them) — checkout expiry, unpaid
  seller-order expiry with stock release, unanswered prescription-order
  expiry with stock release, required-action expiry, and parent
  status/count reconciliation.

**37 tests in `tests/test_orders_module.py`, all passing against real
PostgreSQL.** Sessions 1-2 covered: single-seller happy path, multi-seller
split, prescription-required exclusion, over-max-quantity rejection,
idempotency replay + conflict, cross-customer BOLA on both checkout and
order, cross-seller BOLA, back-office search/detail, a real race (branch
suspended between checkout creation and submission) rejecting just that
seller order while the parent order still gets created, a standalone unit
test of `derive_parent_status` against the spec's own worked example from
8.2, full OTC payment flow to `CONFIRMED` (with a duplicate-outcome replay
check), payment failure releasing stock, insufficient-stock rejection, and
rejecting payment initiation for a non-payable seller order. Session 3
added the eleven listed in "Session 3" #11; session 4 added the ten listed
in "Session 4" #10.

**Explicitly NOT built** (see "Suggested order for the next session"
below):

- Chargebacks and voids. Refunds *are* built, but only as cancellation
  compensation — there is no standalone refund request, no partial refund,
  and no `order_refund_requests` aggregate (spec 19.18).
- `proposeChange` (spec 12.5) — needs a requote path. Explained in
  `application/fulfilment_service.py`'s docstring. (`accept`, listed here
  through session 3, **is** built as of session 4.)
- **Substitution.** Prescriptions has the whole
  propose/patient-decide/prescriber-decide flow, and Orders' allocation
  rows carry no substitution reference. A pharmacist who wants to
  substitute uses Prescriptions' own endpoints, and the resulting order
  would need a requote (see above) since the price would change. The
  `SUBSTITUTION_CONSENT` required-action type and
  `order_items.substitution_reference` column both exist unused.
- **Prescription clarification.** `PRESCRIPTION_CLARIFICATION` is in the
  required-action vocabulary and Prescriptions has real clarification
  cases, but Orders' `accept` is a single decision point — a pharmacist who
  needs to ask the prescriber something opens the clarification in
  Prescriptions and either accepts or rejects the order afterwards.
- **Partial prescription fulfilment.** An allocation always claims exactly
  the order line's quantity; there is no "dispense 20 of the 30 authorised"
  path, which would need the change-request machinery.
- `DELIVERY` fulfilment. The collection lifecycle is complete
  (`CONFIRMED -> PROCESSING -> READY -> COMPLETED`), but there is no
  dispatch/in-transit/delivered path and no Delivery integration.
- Returns, disputes, and saga/compensation machinery (Iterations 6-7).
  Cancellation compensation runs inline in the request transaction instead
  of through a saga — atomic, but with no retry if an external refund call
  fails (surfaced as `ORDER_REFUND_FAILED`, with the cancellation row left
  `FAILED`).
- Partial (per-item) cancellation — the unit of cancellation is a whole
  seller order.
- Cancellation fees. `order_cancellations.cancellation_fee` is always zero;
  there is no policy engine to compute one.
- FEFO batch-level stock allocation — reservation/commit/return is
  aggregate-balance-level only (see "Architecture decisions" #2); which
  physical batch gets consumed is a picking concern Pharmacies owns.
- `DELIVERY` fulfilment mode — rejected with `ORDER_FULFILMENT_MODE_NOT_SUPPORTED`.
  Only `COLLECTION` works.
- ~~`ALL_OR_NOTHING` checkout mode~~ — **built 2026-08-02**, see the
  section at the top of this document. Both modes work now.
- Tax, promotions, delivery fees — always zero; no calculation happens.
- Seller return decisions (spec 12.10) — needs the returns aggregate.
- Back-office saga detail/retry (13.3, 13.4), standalone refunds (13.6),
  corrections (13.7), on-demand reconciliation reports (13.8), and export
  (13.9). The *scheduled* half of 13.8 does exist
  (`application/scheduled_tasks.py`).
- Most of spec 24.1's 23-job list. Five jobs are built (see "Session 3" #4
  and "Session 4" #5); saga/compensation/refund retries, cancellation
  escalation, fulfilment-projection reconciliation, delivery/return/dispute
  deadlines, settlement eligibility, inbox processing, dead-letter retries,
  and archival are not — every one of them needs subject matter that
  doesn't exist yet. Prescription *claim* expiry is genuinely handled, but
  by Prescriptions' own scheduled task, which owns that aggregate; Orders
  running one too would be a second writer to the same balances.
- `PRESCRIPTION_REQUIRED` required actions — still not opened, and the
  reason survived Iteration 4: the table hangs off `orders`, and a
  prescription-required item with *nothing attached* is excluded from
  placement, so there is no order row for such an action to hang off.
  Attaching is a checkout-stage act (`order_checkout_items.status`), and
  once attached the item places normally, at which point the waiting really
  is the pharmacist's and `SELLER_RESPONSE_REQUIRED` is the accurate action.

## Architecture decisions (read this before changing anything)

### 1. Fresh tables, not Pharmacies' dormant schema

Pharmacies' `domain/models.py` already contains a full, previously-
migrated schema for `MarketplaceCart`/`MarketplaceCartItem`/`PharmacyOrder`/
`PharmacyOrderItem`/`PharmacyOrderPrescription`/`PharmacyInventoryReservation`/
`PharmacyFulfilment`/etc. — **but no service or API layer was ever built on
it** (confirmed: no `CartService`/`OrderService` anywhere, no cart/order
routes). This is genuinely dead-but-migrated scaffolding, not a live
system — the Orders spec's own section 2.8 anticipates exactly this
scenario ("where an earlier Pharmacies implementation owns
`pharmacy_orders`... keep Pharmacies authoritative only for listing/
inventory/picking/packing/dispensing/branch-fulfilment... prevent dual
writers") and since nothing ever wrote to those tables, there's nothing to
migrate/backfill — it's a "freeze before it started" case.

**Decision: Orders owns its own fresh tables** (`orders`, `seller_orders`,
`order_items`, ... — spec section 19's own design, not Pharmacies'
scaffold). Pharmacies' dormant tables were left untouched (not deleted —
touching another module's migration wasn't in scope, and there's a real
chance another concurrent session is relying on them existing even if
unused). **This dormant schema is worth flagging for cleanup in its own
right** — it's dead code that could confuse a future session into
thinking Pharmacies already has an order or reservation system. This now
extends to `PharmacyInventoryReservation`/`...Item`/`...Allocation` too
(confirmed this session: migrated, but no repository/service — see point
2 below), not just `MarketplaceCart`/`PharmacyOrder`.

### 2. What Pharmacies' inventory layer actually supports (investigated this session)

Before building reservation, this session checked what actually exists
rather than assuming: `app/modules/pharmacies/application/inventory_service.py`
has exactly four methods — `receive_stock`, `adjust_stock`,
`quarantine_batch`, `reconcile` (plus read-only getters) — **no
reservation method at all**. However `PharmacyInventoryBalance` (the
table those methods maintain) already has genuine reservation-shaped
columns: `on_hand_quantity`, `reserved_quantity`, `quarantined_quantity`,
and a `GENERATED ALWAYS AS (on_hand - reserved - quarantined) STORED`
`available_quantity`. `PharmacyInventoryMovement` already has
`RESERVATION`/`RESERVATION_RELEASE`/`SALE` in its `movement_type` CHECK
constraint, ready to use.

**Decision:** `PharmaciesAdapter.reserve_stock`/`release_stock`/
`commit_stock` (new this session) mutate `PharmacyInventoryBalance`
directly (row-locked via `get_by_listing_for_update`) and record a
`PharmacyInventoryMovement` for audit, using Pharmacies' own real,
working repositories — same "real adapter writes to the other module's
own tables, in the same transaction, via its own repos" pattern already
established for cross-module writes (e.g. Onboarding's
`PharmacyPortAdapter.create_and_activate_pharmacy`). This is
aggregate-balance-level only, **not** FEFO batch-level — no specific
`PharmacyInventoryBatch` row is selected or decremented. That's a
fulfilment-time (picking) concern, Iteration 5, not a checkout/payment-time
one, and doesn't affect correctness of the "can we sell this much"
question this session needed to answer.

### 2b. What the Prescriptions integration actually calls (session 4)

`infrastructure/prescriptions_adapter.py` is the module's second real
cross-module adapter, and it is shaped differently from the first on
purpose. Pharmacies had no reservation *service*, so
`pharmacies_adapter.py` writes to `pharmacy_inventory_balances` directly
through Pharmacies' own repositories. Prescriptions **does** have the whole
grant → review → claim → dispensation machinery already built and tested,
so this adapter drives those *services*:

| Orders action | Prescriptions call | What it writes |
|---|---|---|
| attach prescription (checkout) | repositories, read-only | nothing |
| placement | `DocumentAccessService.grant_access` | `prescription_access_grants` (`DISPENSING`) |
| `accept` | `PharmacyReviewService.create_review` + `approve_review` | `prescription_pharmacy_reviews` |
| `reject` | `PharmacyReviewService.reject_review` | same row, `REJECTED` |
| `fulfilment/start` | `DispensingService.create_dispense_claim` | `prescription_dispense_claims` + balances |
| `collected` | `DispensingService.record_dispensation` | `prescription_dispensations` + balances |
| cancellation | `DispensingService.release_dispense_claim` | balances returned |

Three decisions worth knowing before changing it:

- **Orders is not a second source of clinical truth.** Every rule about
  whether a prescription may be dispensed is enforced by Prescriptions and
  translated here. The adapter's own `get_dispensable_prescription` checks
  exist only so *checkout* can fail early with a useful message; the checks
  that are actually safe under concurrency are the row-locked ones inside
  `DispensingService`.
- **The access grant is created by Orders on the patient's behalf, at
  placement.** The raw token `grant_access` returns is deliberately
  discarded — a token exists so a pharmacy can prove access over HTTP, and
  this call is already in-process on the patient's own authenticated
  request. Storing it would create a bearer credential nothing needs.
- **The claim's `pharmacy_order_id` is set to the seller order id.** That
  column predates Orders and was named for Pharmacies' own dormant
  `pharmacy_orders` table, but it is an opaque UUID to Prescriptions and
  the seller order genuinely is the fulfilling order. Same class of naming
  wart as the Payments mock's `appointment_id` parameter.

### 3. What doesn't exist yet, and how checkout/payment cope

Confirmed via direct search:

| Module the spec assumes | Reality in this codebase |
|---|---|
| Payments | Doesn't exist. Mock port at `app/shared/payments/port.py` (`PaymentPort`/`MockPaymentAdapter`), already used by Appointments — **now also reused by Orders** (`application/payment_service.py`) rather than building a second mock. See "What changed" #5 above for the `appointment_id` naming wart. |
| Prescriptions | **Real, and really integrated since session 4** (`infrastructure/prescriptions_adapter.py` — see decision 2b). Note the *unrelated* `app/shared/prescriptions/port.py` mock: that is a Consultations-era stand-in from before the real module existed, and Orders deliberately does not use it. |
| Medication Catalogue | Doesn't exist. Mock port at `app/shared/medication_catalogue/port.py`, consumed by Prescriptions and (wrapped) by Pharmacies. **Orders does not call it** — `product_snapshot` is taken from `PharmacyListing.catalogue_snapshot` (what Pharmacies itself captured), since Pharmacies' listing `status` is what actually gates sellability. See `infrastructure/pharmacies_adapter.py`'s docstring. |
| Promotions | Nothing at all — no module, no mock port. No `/promotions` endpoint exists on checkout. |
| Delivery | Nothing at all. Only `DELIVERY` as a rejected fulfilment-mode value. |
| Marketplace Cart | Nothing real (see point 1 above). Checkout `source_type` is always `DIRECT` — the request body carries `{listingId, quantity, fulfilmentMode}` line items directly; there is no cart lookup/conversion step. |

### 4. Trimmed schema vs. the literal spec DDL

`app/modules/orders/domain/models.py`'s docstring lists every deviation
in detail. Summary:

- **18 tables built** (of the spec's ~30): `order_checkout_sessions`,
  `order_checkout_items`, `orders`, `seller_orders`, `order_items`,
  `order_parties`, `order_pricing_components`, `order_status_history`,
  `seller_order_status_history`, `order_item_history`,
  `order_inventory_reservations`, `order_payment_allocations`,
  `order_processed_events`, `orders_event_outbox`, — session 3 —
  `order_required_actions`, `order_external_references`,
  `order_cancellations`, and — session 4 —
  `order_prescription_allocations`.
- **Not created**: `order_address_snapshots` (COLLECTION-only, so "address"
  is just the branch), and everything for fulfilment groups/items, refund
  requests, returns, disputes, sagas, reconciliation, and inbox (spec
  19.15-19.16, 19.18-19.21, 19.25-19.26, 19.31-19.33).
- **`order_prescription_allocations` keeps no clinical detail.** Every id
  on it (`prescription_id`/`prescription_item_id`/`access_grant_id`/
  `pharmacy_review_id`/`dispense_claim_id`/`dispensation_id`) is a bare
  UUID pointing at a record Prescriptions owns, with no FK across the
  module boundary and no medication data copied. `prescription_snapshot`
  holds only what checkout captured for display; the DTO doesn't expose it
  at all.
- **`ix_orders_cancellations_order`, not the spec's own
  `ix_order_cancellations_order`** — Pharmacies' dormant
  `pharmacy_order_cancellations` table already owns that index name, and
  Postgres index names are unique per schema, so the spec's name fails with
  `DuplicateTableError`. Same class of collision as `orders_event_outbox`
  being renamed because Identity owned `event_outbox`.
- **No `order_refund_requests`** (19.18) — a refund is an
  `order_payment_allocations` row (`allocation_type=REFUND`) plus a `REFUND`
  external reference, since nothing yet needs a refund to have its own
  multi-step lifecycle.
- **No `order_idempotency_records`** — like every other module, HTTP
  idempotency uses the shared `idempotency_keys` table
  (`app.core.idempotency`), not a per-module one.
- **No `financial_version` column** — the spec keeps this separate from
  `version` for requote/payment-adjustment staleness detection; requote
  (8.5) isn't built, so `version` alone is the optimistic lock everywhere.
- **Business numbers** (`checkout_number`/`order_number`/
  `seller_order_number`) come from three dedicated Postgres sequences
  (`order_checkout_number_seq`, `order_number_seq`,
  `seller_order_number_seq` — created by raw SQL in the migration, read
  via `nextval()` in `infrastructure/numbering.py`), not `COUNT(*)+1`
  (would race) and not reset per calendar year (a global counter
  formatted with the current year is simpler; the spec's `ORD-2026-000001`
  examples are illustrative of format, not a year-reset mandate).
- **Immutability triggers** (spec 19.30) exist on the three history tables
  plus `order_pricing_components` — added by hand in the migration since
  autogenerate can't produce trigger DDL.
- **`order_processed_events` is trimmed** — just `event_id`/`event_type`/
  `processed_at`, no external-aggregate-type/id/sequence columns, since
  nothing consumes a real sequenced external event feed yet (the
  simulate-payment endpoint mints a fresh event id per call — see "What
  changed" #6).
- **Migrations are four files**: `61c19af83eef_orders_module_schema.py`
  (Iterations 1-2, session 1),
  `a33f2e6e9f74_orders_module_inventory_reservation_and_.py` (Iteration 3,
  session 2),
  `0a7302ee33de_orders_module_required_actions_external_.py` (required
  actions, external references, cancellations — session 3), and
  `1dd72551861f_orders_module_prescription_allocations.py` (Iteration 4 —
  session 4) — additive, not squashed, matching this codebase's own
  convention and because each was already applied to the shared dev DB
  before the next session started.
  **All four had the same unrelated autogenerate artifact removed by
  hand**: a `fk_pharmacy_order_inventory_reservation` foreign key on
  `pharmacy_orders` that autogenerate proposes every time because of
  pre-existing drift on Pharmacies' own dormant schema (its model declares
  the FK with `use_alter=True`, but the original Pharmacies migration never
  added it) — not this module's drift to fix, though it *is* now documented
  in `app/modules/pharmacies/domain/models.py`. Sessions 3 and 4's
  migrations also had to strip a `drop_index` of Nutrition's hand-written
  `ux_nutrition_open_engagement_scope` partial unique index, for the same
  "autogenerate can't see what declarative `Index()` can't express" reason.

### 5. Checkout/placement/payment business logic simplifications

All documented in the relevant module's own docstring
(`application/checkout_service.py`, `application/payment_service.py`,
`infrastructure/pharmacies_adapter.py`), but worth repeating:

- Every requested `listingId` must resolve to a currently-sellable offer
  **at creation time**, or the whole request is rejected
  (`ORDER_OFFER_NOT_FOUND`). This differs from the full spec's per-item
  `UNAVAILABLE` checkout-item outcome, which would need a stable "unknown
  seller/branch" placeholder — not introduced this session.
- At **submission** time, by contrast, a branch/pharmacy/listing that's
  gone unsellable, **or that fails stock reservation**, does *not* abort
  the request — that whole seller order is created with
  `commercial_status=REJECTED` instead, so the outcome stays visible
  (design principle 11; matches the spec's own 8.2 worked example). If
  *any* item in a branch group fails offer re-validation or reservation,
  the *whole* group is rejected, and any reservations already made for
  *other* items in that same group are released — no partial-group
  splitting (would need the change-request/required-action machinery
  Iteration 4+ builds).
- One payment allocation per seller order, `allocation_type=CAPTURE`
  created directly at initiation — no separate `AUTHORISATION` step. This
  MVP does immediate authorise-and-capture for OTC (spec 36's own
  recommended-MVP note implies Rx needs a separate capture-after-approval
  point; OTC doesn't).
- `handle_payment_failed` only acts (releases stock, cancels) if the
  seller order is still `AWAITING_PAYMENT` — a failure event arriving
  after some other transition already happened is a no-op, matching
  Appointments' own `handle_payment_failed`'s "leave it if the precondition
  no longer holds" precedent.
- Order/seller-order item status reaches `APPROVED`, `REJECTED`, or (once
  payment completes) stays `APPROVED` with the *seller order* moving to
  `CONFIRMED` — no fulfilment-related item status is reachable yet.

### 6. Permissions added (all additive)

`app/modules/identity/domain/enums.py`'s `PermissionCode` gained the full
Orders spec 20.1/20.2/20.3 vocabulary (customer/seller/back-office) in the
first session; unchanged this session. `scripts/seed_roles_permissions.py`
bundles (`ORDER_CUSTOMER_PERMISSIONS` -> `PATIENT`,
`ORDER_SELLER_PERMISSIONS` -> `PHARMACY_ADMIN`,
`ORDER_BACKOFFICE_PERMISSIONS`/`_APPROVER_PERMISSIONS` -> the two
back-office roles) also unchanged. The new simulate-payment endpoint reuses
the existing `ORDER_CORRECT` permission (an administrative-override
action standing in for infrastructure that doesn't exist, closest existing
fit) rather than adding a new permission code for a single stand-in
endpoint.

### 7. Prescription orders: the four decisions most likely to be undone (session 4)

Fully described in `infrastructure/prescriptions_adapter.py`,
`application/checkout_service.py`, and `application/fulfilment_service.py`,
which are the authoritative read. In one line each:

- **Which prescription line applies is resolved server-side** from the
  listing's catalogue item, never taken from the request — a client naming
  its own `prescriptionItemId` could point a cheap listing at an expensive
  line's authorisation.
- **A prescribed group places into `AWAITING_SELLER` with stock already
  reserved**, because asking a pharmacy to commit to dispensing without
  holding the stock would make its acceptance meaningless. That reservation
  is why the unanswered-order expiry job had to exist in the same session.
- **The three attestation booleans on `accept` do not default to `true`** —
  they are what `PrescriptionPharmacyReview` records, and defaulting them
  would have Orders assert, on a pharmacist's behalf, that they checked a
  patient's identity and a prescriber's signature.
- **Cancelling after dispensation does not reverse the dispensation.** The
  medicine has changed hands; refunding and restocking is right, telling the
  prescription it may be filled again is not.

### 8. Patient/dependant handling

Identity has no dependant support (`project_identity_missing_patient_fields`
— same gap Appointments already degrades around). `patientId` is accepted
in the checkout-creation request for forward compatibility but must
currently equal the caller's own user id, or the request is rejected with
`ORDER_ACCESS_DENIED`. `dependant_id` columns exist on the relevant tables
but are always `NULL`.

## Repo-wide context you need

This repo has **multiple concurrent Claude Code sessions** building
different modules. Run `git status` before assuming exclusive ownership
of any file. Orders work has touched only `app/modules/orders/**`, its four
migrations, `tests/test_orders_module.py`, and the additive shared-file
edits listed below — nothing else. Session 4 added one genuinely
cross-module read/write dependency: Orders now calls into
`app/modules/prescriptions/**` (its services and repositories) *without
modifying it*, the same way it already calls into Pharmacies. If a
concurrent session is refactoring Prescriptions' `DispensingService` or
`PharmacyReviewService` constructor signatures, Orders' adapter is a second
caller they need to know about.

## Files created in sessions 1-2

```
backend/app/modules/orders/__init__.py
backend/app/modules/orders/domain/__init__.py
backend/app/modules/orders/domain/enums.py
backend/app/modules/orders/domain/models.py
backend/app/modules/orders/domain/events.py
backend/app/modules/orders/domain/exceptions.py
backend/app/modules/orders/domain/repositories.py
backend/app/modules/orders/infrastructure/__init__.py
backend/app/modules/orders/infrastructure/repositories.py
backend/app/modules/orders/infrastructure/numbering.py
backend/app/modules/orders/infrastructure/pharmacies_adapter.py
backend/app/modules/orders/application/__init__.py
backend/app/modules/orders/application/schemas.py
backend/app/modules/orders/application/parent_status.py
backend/app/modules/orders/application/checkout_service.py
backend/app/modules/orders/application/payment_service.py        (session 2)
backend/app/modules/orders/application/query_service.py
backend/app/modules/orders/application/outbox_dispatcher.py
backend/app/modules/orders/api/__init__.py
backend/app/modules/orders/api/deps.py
backend/app/modules/orders/api/dto.py
backend/app/modules/orders/api/checkout_routes.py
backend/app/modules/orders/api/order_routes.py
backend/app/modules/orders/api/seller_routes.py
backend/app/modules/orders/api/backoffice_routes.py
backend/app/modules/orders/api/router.py
backend/alembic/versions/61c19af83eef_orders_module_schema.py
backend/alembic/versions/a33f2e6e9f74_orders_module_inventory_reservation_and_.py   (session 2)
backend/tests/test_orders_module.py
backend/ORDERS_MODULE_HANDOFF.md   (this file)
```

Session 3 added:

```
backend/app/modules/orders/application/required_action_service.py
backend/app/modules/orders/application/cancellation_service.py
backend/app/modules/orders/application/fulfilment_service.py
backend/app/modules/orders/application/order_recalculation.py
backend/app/modules/orders/application/scheduled_tasks.py
backend/alembic/versions/0a7302ee33de_orders_module_required_actions_external_.py
backend/api-tests/orders-customer.http
backend/api-tests/orders-seller.http
backend/api-tests/orders-back-office.http
```

Session 4 added:

```
backend/app/modules/orders/infrastructure/prescriptions_adapter.py
backend/alembic/versions/1dd72551861f_orders_module_prescription_allocations.py
```

## Files modified in sessions 1-2 (all additive)

- `backend/app/modules/identity/domain/enums.py` — added ~35
  `PermissionCode` members (Orders spec 20.1-20.3), no removals. Session 1
  only.
- `backend/scripts/seed_roles_permissions.py` — added permission
  descriptions + three bundles + wired them into `PATIENT`/
  `PHARMACY_ADMIN`/`BACK_OFFICE_REVIEWER`/`BACK_OFFICE_APPROVER`. Session 1
  only.
- `backend/alembic/env.py` — one import line registering
  `app.modules.orders.domain.models` on `Base.metadata`. Session 1 only.
- `backend/app/main.py` — router include, outbox-loop background task, 3
  `openapi_tags` entries, one description paragraph. Session 1 only.
- No shared files were touched in session 2 — all Iteration 3 work is
  additive within `app/modules/orders/**` plus reads/writes to
  Pharmacies' *existing* inventory tables through its *existing*
  repositories (no changes to Pharmacies' own source).

Session 3 modified (all additive):

- `backend/app/core/config.py` — four new `order_*` settings.
- `backend/app/main.py` — the scheduled-task loop, an updated Orders
  description paragraph, and three richer `openapi_tags` entries.
- `backend/api-tests/README.md` — registered the three new `.http` files.
- `backend/app/modules/pharmacies/domain/models.py` — **docstring only**,
  no schema change: documents the fifteen dormant Orders-superseded tables,
  the six tables Orders really uses, and the
  `fk_pharmacy_order_inventory_reservation` drift.
- Within the module: `domain/enums.py`, `domain/models.py`,
  `domain/exceptions.py`, `infrastructure/repositories.py`,
  `infrastructure/pharmacies_adapter.py` (`return_stock`),
  `application/checkout_service.py`, `application/payment_service.py`
  (including the `inventory_status` bug fix), `application/query_service.py`
  (`get_order_for_seller`), `application/parent_status.py` (docstring),
  `api/deps.py`, `api/dto.py`, `api/order_routes.py`, `api/seller_routes.py`,
  `api/backoffice_routes.py`, `application/schemas.py`,
  `tests/test_orders_module.py`.
- **No permission codes were added**, so
  `app/modules/identity/domain/enums.py` and
  `scripts/seed_roles_permissions.py` were untouched by Orders' session-3
  work (the same session's Nutrition work did add one — see that handoff).

Session 4 modified (all additive):

- `backend/app/core/config.py` — one new setting,
  `order_seller_response_deadline_minutes`.
- `backend/app/main.py` — an updated Orders description paragraph and three
  richer `openapi_tags` entries.
- `backend/api-tests/orders-customer.http`, `orders-seller.http`, and
  `README.md` — the prescription-order sections.
- Within the module: `domain/enums.py` (`PrescriptionAllocationStatus`),
  `domain/models.py` (`OrderPrescriptionAllocation` + the two
  `order_checkout_items` columns + docstrings),
  `domain/exceptions.py` (thirteen prescription error codes),
  `infrastructure/repositories.py`
  (`SqlAlchemyOrderPrescriptionAllocationRepository`,
  `list_seller_response_expired_candidates`),
  `application/checkout_service.py` (`attach_prescription`,
  `_allocate_prescriptions`, prescription-aware placement),
  `application/fulfilment_service.py` (`accept`, `expire_unanswered`, the
  four prescription helpers, `reject` from `AWAITING_SELLER`),
  `application/cancellation_service.py` (`_unwind_prescriptions`, wider
  eligibility), `application/required_action_service.py`
  (`open_seller_response_required`), `application/scheduled_tasks.py` (the
  fifth job), `application/schemas.py`, `api/deps.py`, `api/dto.py`,
  `api/checkout_routes.py`, `api/order_routes.py`, `api/seller_routes.py`,
  `tests/test_orders_module.py`.
- **No permission codes were added** in session 4 either — see "Session 4"
  #8 for what each route reuses instead.

## Verifying the current state

```bash
cd backend
export PATH="/opt/homebrew/opt/libpq/bin:$PATH"   # per project memory: needed for pytest
.venv/bin/alembic upgrade head                     # applies cleanly, verified all four sessions
.venv/bin/python -m pytest tests/test_orders_module.py -q   # 37 passed, verified session 4
```

All four migrations' downgrade/re-upgrade cycle was verified clean
(`alembic downgrade -1` then `alembic upgrade head` against the dev DB,
once per migration as it was written).

Session 4's Prescriptions integration means Orders' tests now write to
Prescriptions' tables too. Running both modules' suites together is the
quickest check that neither side drifted:

```bash
.venv/bin/python -m pytest tests/test_orders_module.py tests/test_prescriptions_lifecycle.py tests/test_prescriptions_lifecycle_extra.py -q
```

Full-suite regression runs: 588 after session 1, 592 after session 2, 634
after session 3, and **658 passed in 528.72s (0:08:48), zero failures**
after session 4 — 10 new Orders tests and 13 new Nutrition tests, since
session 4 also worked on Nutrition (see `NUTRITION_MODULE_HANDOFF.md`).

Neither of Orders' two cross-module write paths has any observed side
effect on the other module's own suite: Pharmacies' inventory tables
(including `RETURN_TO_STOCK` movements) as before, and now Prescriptions'
grants/reviews/claims/dispensations —
`tests/test_prescriptions_lifecycle.py` and `_extra.py` both still pass
unchanged alongside Orders' own.

**Run only one `pytest` invocation against this repo at a time.** The
autouse `_clean_database` fixture truncates every table before each test, so
two concurrent processes corrupt each other's fixtures and produce spurious
failures in unrelated files (`ACCESS_TOKEN_INVALID`, `Role`/`Permission`
`NoResultFound`, `permissions_code_key` duplicate keys). See
NUTRITION_MODULE_HANDOFF.md's "Repo-wide context" for the incident that
established this.

## Suggested order for the next session

Rewritten after session 4, which closed item 1 (Iteration 4, prescription
orders) — the item that had been deferred three sessions running. Nothing
else on the previous list was touched, so items 2-8 below are the old 2-8,
renumbered.

1. **Requote, `proposeChange`, and substitution** (spec 8.5, 12.5, and
   Prescriptions' own substitution flow). Now the most valuable next piece,
   and prescription orders are what make it concrete: a pharmacist who
   wants to dispense an equivalent product has to be able to re-price the
   order and get the customer's consent, and today they can only accept or
   reject wholesale. Needs the `financial_version` column the schema
   deliberately omits (see `domain/models.py`), a `REQUOTE_ACCEPTANCE`
   customer action, and a `SUBSTITUTION_CONSENT` one.

   **Most of the scaffolding is already there**: `order_required_actions`
   handles open/resolve/cancel/expire for any type, both action types are
   already in its CHECK constraint, `order_items.substitution_reference`
   exists unused, and Prescriptions' `propose_substitution` /
   `patient_decide_substitution` / `prescriber_decide_substitution` are all
   built and tested. What's missing is the money side — re-pricing an
   accepted quote — which is genuinely new.
2. **`DELIVERY` fulfilment.** The collection lifecycle is complete, so the
   remaining work is genuinely delivery-specific: a Delivery adapter,
   `order_address_snapshots` (spec 19.8), and the dispatch/in-transit/
   delivered fulfilment statuses. Currently rejected at checkout with
   `ORDER_FULFILMENT_MODE_NOT_SUPPORTED`.
3. **Returns and disputes** (spec 11.9-11.10, 12.10, 19.19-19.21). Needs
   the returns/return-items/disputes aggregates. The refund primitive
   already exists from session 3's cancellation work, so a return's
   money side is largely wiring.
4. **Sagas** (spec 17, 19.25-19.26). The honest trigger for building these
   is when compensation needs to survive a failed external call — which
   cancellation's refund path already can't (`ORDER_REFUND_FAILED` aborts
   the whole transaction with no retry). That is the concrete gap to point
   at when this becomes worth the machinery.
5. **The rest of spec 24.1's job list.** Five jobs exist; the remainder all
   depend on the above. `application/scheduled_tasks.py` is structured so
   adding one is a numbered block plus a repository query — follow the
   `FOR UPDATE SKIP LOCKED` + batch-size convention the existing five use.
6. **Standalone refunds and back-office corrections** (spec 13.6, 13.7).
   Would need `order_refund_requests` (19.18) once a refund needs its own
   multi-step lifecycle rather than being one step of a cancellation.
7. **Optional cleanup:** actually *delete* Pharmacies' fifteen dormant
   cart/order/fulfilment tables, now that they're documented as
   Orders-superseded (`app/modules/pharmacies/domain/models.py`). Session 3
   chose documentation over deletion because of concurrent work in flight;
   if that's no longer a concern, deleting them would also let
   Orders' `ix_orders_cancellations_order` index be renamed back to the
   spec's own `ix_order_cancellations_order`.

   **Update 2026-08-01:** the third reason this listed — the
   `fk_pharmacy_order_inventory_reservation` autogenerate artifact that
   every migration had to strip by hand — is **gone**. The production-
   readiness pass created the constraint for real in migration
   `c4b1e07a92f3`, and added an `include_object` hook to `alembic/env.py`
   for Nutrition's hand-written expression index. `alembic check` now
   passes, and `--autogenerate` output needs no hand-stripping. This item
   is therefore pure tidiness now, not a recurring tax — its priority drops
   accordingly.
8. **Partial prescription fulfilment**, if it turns out to matter. An
   allocation currently claims exactly the order line's quantity, so
   "dispense 20 of the 30 authorised" has no path. It needs item 1's
   change-request machinery first, which is why it is last rather than
   grouped with the prescription work.
