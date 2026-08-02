# Nutrition Module — Handoff Document

**Written:** 2026-07-26. **Updated:** 2026-07-30 (sessions 2, 3 and 4),
then **2026-08-01 (session 5 — see "Session 5" immediately below, which
built Iteration 4: the plan aggregate, targets, validation and
publication).**

**Spec source:** `/Users/rjcossa/Downloads/health-platform-nutrition-backend-specification.md`
(8,034 lines, sections 1-41). **The entire spec has been read** — no
further spec-reading is required before continuing this module. Like the
Orders spec, it is written for a Java/Spring Boot stack and assumes
several modules (Consent, Medical Records, Food and Nutrient Catalogue,
Supplements/Clinical Safety, Notifications/Messaging, Payments/
Entitlements, Device Integration) that don't exist as real modules in this
codebase; see "Architecture decisions" below for how it was adapted.

## Session 6 (2026-08-02) — the review queue, and nothing else

A cross-module session working all four handoffs' outstanding lists (see
`OUTSTANDING_WORK_REPORT_2026-08-02.md`). It took one bounded piece of
session 5's "Suggested order" item 1 — the part that item explicitly
flagged as ready — and deliberately left the rest of Iteration 5
(assignments) alone rather than half-build it.

**Built:** `GET /back-office/nutrition/plan-versions/pending-review`, the
consumer `submit_for_review` never had.
`SqlAlchemyNutritionPlanVersionRepository.list_pending_review` had existed
and been called by nothing, so a submitted version sat in `PENDING_REVIEW`
where nobody outside its own engagement could see it.
`NutritionPlanService.list_pending_review` pairs each version with its plan
(a queue row that names no plan, no engagement and no submitter is not
actionable) and is the **one deliberately non-engagement-scoped read on
that service** — a queue filtered to the caller's own engagements would
show a back-office reviewer nothing, which is the whole reason the
capability was inert.

**Permission:** reused `NUTRITION_ENGAGEMENT_SEARCH`, the existing
back-office "read across engagements" code. **No new permission code, no
migration, no schema change.** A dedicated
`NUTRITION_PLAN_REVIEW_QUEUE_READ` belongs with reviewer *assignment*, when
there is something to assign; adding one now would seed a permission
nothing distinguishes.

**What this does not change:** deciding still runs through `review()`,
which keeps its engagement-membership check. Surfacing the queue is a read,
not a grant of authority over its contents — one of the two tests asserts
exactly that a nutritionist outside the engagement cannot approve what the
queue shows them.

**Tests:** two, in `tests/test_nutrition_module.py` (queue contents before/
after submission and after decision; permission gating).

Iteration 5's actual substance — `nutrition_plan_assignments`,
`nutrition_assignment_status_history`, acknowledgement/pause/revoke/expiry,
the patient active-plan reads, and the `PLAN_NUTRIENTS` calculation record
that wants an assignment as its consumer — remains **exactly as session 5
left it**, and is still the top of the list below.

## Session 5 (2026-08-01) — what changed

Closed session 4's "Suggested order" item **1 — Iteration 4, plan authoring
and safety**, which is the capability the whole module exists to produce.
Everything before it was input; a plan is the artefact a patient is
actually given.

Also in this session, but *not* Nutrition-specific: a repo-wide production-
readiness remediation pass (see `PRODUCTION_READINESS.md`). Two parts of it
touched this module directly and are described under "Repo-wide changes
that touched Nutrition" below.

### What was built

1. **Nine new tables** (spec 14, 23.10-23.12), migration `aa27a9d1f171`:
   `nutrition_plans`, `nutrition_plan_versions`, `nutrition_plan_days`,
   `nutrition_plan_meals`, `nutrition_plan_items`,
   `nutrition_plan_item_alternatives`, `nutrition_plan_targets`,
   `nutrition_plan_validation_runs`, `nutrition_plan_validation_findings`.
   Plus the `nutrition_plan_number_seq` sequence (`NPLN-YYYY-nnnnnn`), and
   a widening of `nutrition_status_history_entity_check` to admit `PLAN` as
   a fourth entity type.

2. **`domain/plan_nutrients.py`** — pure aggregation *and* validation, in
   the same session-free, clock-free style as `domain/calculations.py` and
   `domain/recipe_nutrients.py`. Validation lives in the domain, not the
   service, so the rules are unit-testable at the edges rather than only
   through HTTP.

3. **`application/plan_service.py`** — the lifecycle, plus target
   provenance, nutrient snapshotting and validation orchestration.

4. **`api/plan_routes.py`** — 16 endpoints across two prefixes
   (`/nutrition/engagements/{id}/plans` for create/list,
   `/nutrition/plans/{id}/...` for everything else), reusing the six spec
   6.1 plan permission codes that had been declared since session 1 and
   unreachable until now. **No new permission codes.**

5. **18 new tests** in `tests/test_nutrition_module.py`, covering each rule
   below plus the BOLA and enumeration-resistance paths.

### The decisions most likely to be "fixed" wrongly by a future session

Each is stated at its own definition site too; this is the index.

- **`DRAFT` is the only mutable state**, and **any structural edit resets
  `validation_status` to `NOT_RUN`** (`_invalidate`). Without that reset a
  nutritionist could validate a safe plan, add an allergenic item, and
  publish on the stale `PASSED`. It is the single most important line in
  `plan_service.py`.
- **A plan item binds to a published recipe *version*, never a template**,
  and snapshots that version's frozen `perServing`. Aggregation sums those
  snapshots — it does **not** re-derive from the recipe's ingredients,
  which would re-read the Food Catalogue and reintroduce exactly the drift
  the recipe snapshot exists to prevent.
- **`PLAN_NUTRIENTS` genuinely is a fit for `nutrition_calculation_records`
  where `RECIPE_NUTRIENTS` was not** — a plan is engagement-scoped and
  headlining on mean daily energy is defensible. The plan version carries
  its own summary today; wiring a `PLAN_NUTRIENTS` calculation record
  alongside it is a small, sound follow-up, not a correction.
- **Per-day means, not totals.** A 7-day and a 14-day plan holding the same
  pattern must compare equal, so every target comparison runs against the
  daily mean.
- **A `CALCULATION` target carries a real FK to the calculation record**,
  and the record must belong to *this plan's engagement*. Accepting another
  engagement's would let one patient's advisory numbers become another
  patient's plan targets — a cross-patient leak arriving through a field
  nobody thinks of as an access path.
- **Severity is the design.** ERROR = "cannot be given to this patient"
  (allergen conflict, unpublished recipe version, unresolvable nutrients,
  structurally empty plan) and blocks publication. WARNING = a professional
  judgement call (daily mean outside a target) and does not. Alternatives
  are checked for allergens too — an alternative reintroducing an allergen
  the primary item avoided is arguably *more* dangerous, because nobody is
  looking at it.
- **Publishing supersedes; `WITHDRAWN` is distinct from `SUPERSEDED`.** A
  safety recall and a routine revision are different events, and a recall
  has to be findable. Withdrawal clears `plan.published_version_id`, so the
  engagement has no plan in force until a new one is published.
- **Validation runs are append-only history**, with a `context_snapshot`
  recording what the plan was checked *against*. Without it a finding is
  unfalsifiable a month later.

### What Iteration 4 deliberately did NOT build

The spec's external safety adapters — drug/nutrient interaction, supplement
screening, anti-doping — are **not wired**, because nothing real backs
them: `app.shared.medical_records.port` is a mock and there is no
interaction or anti-doping service anywhere in this codebase.

Rather than fabricate a clean bill of health, `_patient_allergens` reads
the `FOOD_ALLERGY`/`FOOD_INTOLERANCE` facts the engagement's own **completed
assessments** recorded, and the finding vocabulary carries only what this
module can genuinely substantiate. **A plan passing validation therefore
means "consistent with what this engagement knows", not "clinically
cleared".** That distinction is deliberate and should survive until a real
safety service exists — do not quietly upgrade the claim.

### Repo-wide changes that touched Nutrition

Both from the same day's production-readiness pass; see
`PRODUCTION_READINESS.md` for the full list.

- **The three `*_encrypted` columns are now genuinely encrypted** (P1-5).
  `closure_comments_encrypted`, `interpreted_summary_encrypted` and
  `description_encrypted` were `TEXT` holding plaintext. They are now
  `BYTEA`, encrypted via `infrastructure/crypto.NutritionContentCipher`
  (Fernet, keyed by the new `nutrition_content_encryption_key` setting,
  which `validate_for_production()` guards). Migration `e5f28c1b60a7`
  converts existing rows in place and reverses. **Running the app or
  migrations locally now needs `NUTRITION_CONTENT_ENCRYPTION_KEY` in
  `.env`** — see `.env.example`.
- **The outbox dispatcher delivers for real** (P1-3). `_deliver` was
  `return None`, so no patient was ever notified of anything. It now
  addresses engagement events to the patient and recipe-moderation outcomes
  to the recipe owner.

## Session 4 (2026-07-30) — what changed

Closed session 3's "Suggested order" item **1 — Iteration 3's recipe
half** — which completes Iteration 3. Items 2-6 are untouched; the list at
the bottom has been rewritten.

1. **A shared Food Catalogue mock port** — `app/shared/food_catalogue/port.py`,
   the eleventh shared mock port and an exact mirror of
   `app.shared.medication_catalogue.port`. Nothing real or mocked existed
   anywhere in this codebase for food data. Four foods are pre-seeded with
   fixed ids (rice, chicken breast, sunflower oil, peanuts — the last
   carrying a `PEANUT` allergen so allergen propagation is testable), plus
   `register_food` for tests that need their own.

   Two shape decisions, both driven by what aggregation actually needs:
   nutrients are declared **per a stated reference quantity** rather than
   per item (aggregation scales; it never assumes 100 g), and
   **`convert_quantity` lives on the port** (spec 19.13) because household
   measures are food-specific — a cup of flour and a cup of rice are
   different masses, and only the catalogue can say so. It returns `None`
   rather than a guess when it doesn't know, which is what lets the caller
   refuse instead of publishing a recipe resting on an invented density.

2. **`domain/recipe_nutrients.py`** — pure, session-free, clock-free
   aggregation, the same discipline `domain/calculations.py` follows and
   for the same reason: it makes reproduction possible and lets the
   reference-fixture tests run with no database. Missing inputs produce
   `NOT_CALCULABLE` naming the offending ingredients, never zero (spec
   21.6). Per-serving values are divided from the *unrounded* totals and
   rounded once, so a long ingredient list can't accumulate rounding error.
   Macro-energy reconciliation is a warning, not an error — a composition
   table disagreeing with its own Atwater arithmetic is the catalogue's
   problem, and refusing to save the recipe over it would blame the
   nutritionist.

3. **Three tables** (spec 23.9): `nutrition_recipe_templates` (the stable
   identity — owner, title, visibility), `nutrition_recipe_versions` (every
   editable thing, plus the frozen `nutrient_summary`/
   `computation_snapshot`/`allergen_summary`), and
   `nutrition_recipe_ingredients`. Plus a `nutrition_recipe_number_seq`
   sequence, hand-added in the migration like the module's other two.

4. **`application/recipe_service.py`** — the whole design turns on one
   rule: **only a `DRAFT` version is mutable**, and every change to one
   immediately recomputes its nutrient summary. That is what makes a
   published version's numbers trustworthy: they aren't a cache that might
   be stale, they're the values computed from exactly the ingredient rows
   the version froze with, at the catalogue versions it froze with.

   Editing a published recipe means starting a *new* draft, which copies
   the ingredients forward; publishing it **supersedes** the old version
   rather than replacing it, so a recipe already handed to a patient keeps
   saying what it said. A partial unique index
   (`ux_nutrition_recipe_open_draft`) allows at most one open draft, so two
   parallel "start a new draft" calls can't each produce one and have the
   second publish silently discard the first's work.

5. **Moderation applies only to `PLATFORM` visibility.** A `PRIVATE`
   recipe publishes straight from `DRAFT` — there is nobody but its author
   to protect, and putting a back-office queue in front of a nutritionist's
   own private notes would be ceremony, not safety. A platform-visible
   recipe goes `DRAFT -> PENDING_MODERATION -> PUBLISHED|REJECTED`, and
   direct publication of one is refused, because a queue you can skip is
   the same as no queue.

6. **The one reversal from session 3's plan, and why.** Session 3's
   handoff said to wire `RECIPE_NUTRIENTS` into the calculation engine's
   `_DEFAULT_FORMULA`. **That turned out to be the wrong table**, for two
   independent reasons found while building it:

   - `nutrition_calculation_records.engagement_id` is **NOT NULL**, and a
     recipe is not engagement-scoped — it is a reusable artifact owned by a
     nutritionist, shared across patients.
   - Every `Formula` there produces **one scalar with one unit**, which is
     what `raw_result_value`/`final_result_value` can hold. Recipe
     nutrients are a *vector*; squeezing one in would mean either picking a
     headline value and losing the rest, or writing six records that then
     have to be kept consistent.

   So a recipe version carries its own `nutrient_summary` and
   `computation_snapshot`, with the same discipline the calculation records
   apply — versioned policy, stored inputs, recomputation on any change.
   `RECIPE_NUTRIENTS` stays a declared-but-unwritten `CalculationType`.
   **A plan's nutrients are a different case** and remain a good fit for
   that table when Iteration 4 builds them: a plan *is* engagement-scoped,
   and headlining on energy is defensible there.

7. **No permission codes were added.** Every professional route reuses
   spec 6.1's single `NUTRITION_RECIPE_MANAGE_SELF` (declared in session 1,
   unreachable until now), including the reads — the spec grants no
   separate recipe read/publish code, and the real boundary is the
   object-level "is this yours, or published platform-wide" check either
   way. Moderation reuses spec 24.2's `NUTRITION_PLAN_TEMPLATE_MODERATE`,
   also previously declared-but-unreachable. Both were already wired into
   the right role bundles in `seed_roles_permissions.py`, so that script
   and `identity/domain/enums.py` were **untouched** this session.

8. **New migration** `f371c684b2d4_nutrition_recipe_templates_versions_.py`,
   additive on top of Orders' `1dd72551861f`. Upgrade/downgrade/re-upgrade
   verified clean. The usual two autogenerate artifacts stripped by hand.

9. **Test suite grew from 31 to 44** (counted from `--collect-only`, not
   carried forward). Two more are pure unit tests with no
   database (aggregation arithmetic plus the never-substitute-zero and
   empty-recipe cases; the macro-energy mismatch warning). Eleven are
   integration tests: aggregation matching the catalogue's own arithmetic
   with per-ingredient contributions, servings changes recomputing
   per-serving values, household-measure conversion and the refusal of an
   undeclared measure, allergen propagation and its removal, the full
   publish → new draft → supersede cycle (including the immutability of a
   published version and the one-open-draft rule), refusing to publish a
   recipe with no ingredients, the platform-moderation path end to end,
   rejection requiring a reason, cross-nutritionist BOLA on a private
   recipe (404, and absent from the other's list), an unverified
   nutritionist refused, and recalled-food/duplicate-line rejections.

## Session 3 (2026-07-30) — what changed

Closed session 2's "Suggested order" items **1 (the calculation half) and
5**, plus architecture decision 3's flagged `resume` gap. Item 1's *recipe*
half and items 2-4 are untouched.

1. **Iteration 3's calculation engine is built** (spec 7.7, 13.7, 13.8,
   19.6, 21.6, 31.8) — the piece everything in Iteration 4 depends on.

   - **`domain/calculations.py`** — pure, session-free, clock-free formulas
     behind an approved allowlist (`FORMULAS`): `BMI`,
     `BMR_MIFFLIN_ST_JEOR`, `BMR_HARRIS_BENEDICT` (Roza & Shizgal revision),
     `BMR_KATCH_MCARDLE`, `TDEE`, `ENERGY_TARGET`, `PROTEIN_TARGET`,
     `CARBOHYDRATE_TARGET`, `FAT_TARGET`, `HYDRATION_TARGET`. Purity is
     load-bearing, not stylistic: it's what makes reproduction from a stored
     snapshot possible, and what lets the reference-fixture test run without
     a database.
   - **Missing inputs produce `NOT_CALCULABLE`, never zero** (spec 21.6),
     declaratively — each `Formula` names its `required` inputs and absence
     short-circuits with the missing keys listed.
   - **Safety clamps retain raw *and* final values** (spec 21.6), enforced
     by a CHECK constraint (`nutrition_calculation_clamp_values_check`), not
     just by convention. The `ENERGY_TARGET` floor is the clinically
     important one — it's how spec 21.7's "detect aggressive energy
     deficits" actually surfaces.
   - **Unknown sex routes to the configured alternative** (spec 31.8): a
     sex-specific BMR formula with no `MALE`/`FEMALE` returns
     `NOT_CALCULABLE` with a warning naming `BMR_KATCH_MCARDLE`, which is
     sex-independent.
   - **`nutrition_calculation_records`** (spec 23.8), built to the DDL. Two
     documented deviations only: `override_rationale_encrypted` is plain
     `Text` (no encryption key provisioned for Nutrition — the same gap
     `closure_comments_encrypted` already carries), and
     `override_evidence_document_id` is an unpopulated bare UUID (Documents
     is only a shared mock port). No `version` column — the spec's DDL has
     none either, and a record is written once then only closed out by a
     review or superseded by a new one, which is what makes "configuration
     changes do not alter historical results" hold structurally.
   - **`application/calculation_service.py`** — input resolution,
     persistence, and the review state machine. Never arithmetic.
   - **Endpoints**: `POST /nutrition/engagements/{id}/calculations` (13.7),
     `GET .../calculations`, `GET .../calculations/macro-reconciliation`,
     `GET /nutrition/calculations/{id}`,
     `POST /nutrition/calculations/{id}/review` (13.8),
     `POST /nutrition/calculations/{id}/reproduce` (19.6's
     `reproduceCalculation`).

2. **Three decisions in the calculation engine worth knowing before
   changing it** (all also in the relevant docstrings):

   - **Inputs come from real measurements, not the request.** `weight_kg`/
     `height_cm`/`lean_mass_kg` resolve from this engagement's own
     `nutrition_measurements` rows via `canonical_value` (kg/cm — the
     conversion already happened at recording time in `domain/units.py`).
     `inputMeasurementIds` can pin exact rows; otherwise the latest of each
     type is used. Either way the measurement ids land in `input_snapshot`
     (spec 31.8's "input IDs are stored"). **A pinned id belonging to another
     engagement is silently ignored, not rejected** — accepting it would leak
     another patient's measurement, and a 404 would confirm the id exists.
   - **Chained calculations read prior *records*, not recomputed values.**
     TDEE reads the latest usable `BMR` record, `ENERGY_TARGET` the latest
     `TDEE`, `FAT_TARGET` the energy target plus the latest protein and
     carbohydrate targets. This is what makes a professional override
     actually take effect downstream, and why
     `SqlAlchemyNutritionCalculationRepository.get_latest` excludes
     `SUPERSEDED`/`FAILED`/`NOT_CALCULABLE`/`REJECTED` but deliberately
     *includes* `OVERRIDDEN`. Recomputing the chain in one call would
     silently discard the override.
   - **Demographics (`ageYears`, `biologicalSex`) come from the request.**
     Identity has no date-of-birth or sex field
     (`[[project-identity-missing-patient-fields]]`), and Nutrition's own
     `_FACT_CATEGORY_VALUES` vocabulary has no demographic slot either, so
     there is nowhere else to read them from. They're captured in
     `input_snapshot`, so the result is still reproducible and auditable.
     When Identity grows those fields, the change is to how
     `_resolve_inputs` populates `CalculationInputs` — nothing in
     `domain/calculations.py` moves.

3. **Review, override, and the one place professional judgement isn't
   final.** `ACCEPT` / `ACCEPT_WITH_OVERRIDE` / `REJECT` (spec 13.8). An
   override sets `override_value` *and* `final_result_value` (so downstream
   chaining picks it up without every consumer knowing about overrides),
   while `raw_result_value` keeps the formula's own number. **An override
   outside the formula's safe clamp range is refused with
   `NUTRITION_CALCULATION_OVERRIDE_UNSAFE` (422), not clamped** — spec 21.6's
   "manual targets must still pass safety thresholds"; quietly clamping an
   explicit professional instruction would leave them believing a number
   they never chose is in force. Review status starts `PENDING` (not
   `NOT_REQUIRED`) whenever a result was clamped or came back
   `NOT_CALCULABLE`/`FAILED`, which is spec 19.6's "advisory until reviewed
   where policy requires professional review".

4. **`POST /nutrition/engagements/{id}/resume`** — closed architecture
   decision 3's flagged gap. `PAUSED` was a dead end: only `COMPLETED` or
   `TERMINATED` were reachable, so pausing care for a hospital admission
   meant closing the engagement and losing its assessment/goal/measurement
   history. Spec section 11's public API list omits resume but its own
   internal `NutritionEngagementCommandService.resumeEngagement` (19.2)
   exists, so the omission reads as an oversight rather than a restriction.
   New `NutritionEvent.ENGAGEMENT_RESUMED`.

5. **Back-office query-param casing fixed** — session 2's flagged item 5.
   `search_engagements` now uses `Query(alias="patientId")` /
   `Query(alias="engagementType")`, matching the nutritionist-facing list
   route. Query params aren't covered by `CamelModel`'s automatic aliasing
   (`[[feedback-fastapi-camelcase-query-params]]`), which is what caused the
   inconsistency. Covered by a test that also asserts the alias actually
   *binds* (a non-matching filter really filters) rather than being silently
   ignored as an unknown parameter.

6. **One permission added**: `NUTRITION_CALCULATION_REVIEW_SELF` (spec
   24.2's `NUTRITION_CALCULATION_REVIEW`, `_SELF`-suffixed per this module's
   convention), granted to `NUTRITIONIST`. **Running** a calculation reuses
   the existing `NUTRITION_ENGAGEMENT_UPDATE_SELF` rather than adding a
   second code, since the spec grants no separate calculate permission;
   reviewing/overriding is its own act and gets its own.

7. **New migration** `2b9146a5c674_nutrition_calculation_records.py`,
   additive on top of Orders' `0a7302ee33de`. Upgrade/downgrade/re-upgrade
   verified clean. The usual two autogenerate artifacts stripped by hand.

8. **Test suite grew from 18 to 31.** Three are pure unit tests with no
   database (fixed reference fixtures for every BMR formula plus the macro
   chain; `NOT_CALCULABLE`-never-zero including the unknown-sex alternative;
   safety clamp retaining raw and final, plus a divide-by-zero becoming
   `FAILED` rather than `NaN`). Ten are integration tests: the full
   measurement→BMR→TDEE→energy→macro chain with reconciliation, a
   no-measurements calculation stored as `NOT_CALCULABLE`, unapproved/
   mismatched/defaultless/unsupported formula rejections, an override taking
   effect on the *next* chained calculation, an unsafe override refused,
   reproduction still working after the source measurements were superseded
   (plus the supersession chain), calculation BOLA (404 for an unrelated
   nutritionist, patient can read but not run), a pinned foreign measurement
   id being ignored, pause→resume, and the back-office camelCase params.
   **Full suite: 634 passed, 0 failures** (610 before; +13 Nutrition, +11
   Orders — the same session also worked on Orders, see
   ORDERS_MODULE_HANDOFF.md).

**Recipes — the other half of Iteration 3 — were still not built at the end
of session 3.** Session 4 built them; see "Session 4" above, including why
its item 6 reverses this section's original suggestion that recipe
nutrients should be wired into the calculation engine's formula allowlist.

## Session 2 (2026-07-30) — what changed

This session picked up exactly where session 1 left off: a stub migration
(`4778d39bb2f5_nutrition_assessment_fact_immutability_.py`, `upgrade`/
`downgrade` both `pass`) was already sitting in the repo, already stamped
as the DB's head revision (a no-op), created 2026-07-29 — evidently a
start on architecture decision 7's flagged gap, cut short before the
trigger logic itself was written. Closed that, then picked up two more
items already flagged as small and self-contained in session 1's own
"Suggested order for the next session":

1. **Closed the fact-immutability gap** (was architecture decision 7).
   Filled in the stub migration with a real `BEFORE UPDATE OR DELETE`
   trigger (`trg_nutrition_assessment_facts_immutable_when_completed` /
   `reject_nutrition_completed_assessment_fact_change()`) on
   `nutrition_assessment_facts`, joining back to
   `nutrition_assessments.status` and rejecting the write if `COMPLETED`.
   Verified with `alembic downgrade -1` + `upgrade head` against the dev
   DB, and a new test,
   `test_completed_assessment_fact_immutable_at_db_level`, that goes
   around the service layer entirely (a raw ORM-level `UPDATE`/`DELETE`
   via `session_factory`) to prove the *trigger*, not just the
   application-level `_MUTABLE_ASSESSMENT_STATUSES` check, is what blocks
   it.
2. **Real Screening adapter** (was "Suggested order" item 3).
   `app.modules.nutrition.infrastructure.screening_adapter.ScreeningAdapter`
   mirrors `app.modules.prescriptions.infrastructure.consultations_adapter
   .ConsultationsAdapter`'s pattern exactly: constructed fresh per call
   site (`api/deps.py`'s `_screening_adapter`), calls
   `screening_runtime`'s own `SqlAlchemyResponseSnapshotRepository`
   directly (real module-to-real module, no port). `screeningResponseId`
   is now validated at assessment creation — not found ->
   `NUTRITION_SCREENING_RESPONSE_NOT_FOUND` (404), belongs to a different
   patient -> `NUTRITION_SCREENING_RESPONSE_PATIENT_MISMATCH` (422) — the
   same two-error-code shape `PRESCRIPTION_CONSULTATION_NOT_FOUND`/
   `PRESCRIPTION_PATIENT_MISMATCH` already established. Covered by
   `test_assessment_screening_response_validated_against_screening_runtime`,
   which drives a real screening definition/assignment/session/submission
   end-to-end to get a genuine `screeningResponseId` rather than faking
   one.
3. **`.http` REST Client collection** (was "Suggested order" item 7):
   `nutrition-provider.http`, `nutrition-self-service.http`,
   `nutrition-back-office.http`, registered in `api-tests/README.md`. In
   passing, this surfaced a small pre-existing inconsistency worth
   flagging but not fixed this session (out of scope for a test-collection
   pass, and cosmetic, not a correctness bug): the back-office search
   route's `engagement_type`/`patient_id` query params are plain,
   un-aliased Pydantic parameter names (snake_case on the wire), unlike
   the nutritionist-facing list route's `Query(alias="engagementType")`
   (camelCase) for the conceptually identical filter. See
   `backend/app/modules/nutrition/api/backoffice_routes.py`'s
   `search_engagements` vs. `engagement_routes.py`'s `list_engagements`.
   **(Fixed in session 3.)**
4. **Full-suite regression check**: `pytest tests/ -q` ->
   **610 passed, 0 failures** (592 pre-existing + 18 Nutrition tests: the
   16 from session 1 plus this session's 2 new ones). Two earlier runs
   this session showed spurious failures/errors in unrelated Screening
   test files (`ACCESS_TOKEN_INVALID`, `NoResultFound` on `Role`/
   `Permission` lookups) — traced to this session's *own* concurrent
   `pytest` invocations racing each other against the shared
   `health_platform_test` database (the autouse `_clean_database` fixture
   truncates every table before each test; two processes doing that
   concurrently corrupt each other's fixtures). Not a real regression —
   a clean, uncontended re-run confirmed 610/610. Worth remembering for
   any future session: **never run more than one `pytest` invocation
   against this repo at a time**, whether that's your own overlapping
   commands or another concurrent session's (see "Repo-wide context"
   below).

**Nothing from Iteration 3 onward was started in session 2** — that
judgement (that the calculation engine deserved its own dedicated session
rather than being squeezed in alongside session 1's loose ends) held up:
session 3 spent most of itself on exactly that one piece. Recipes, plan
authoring, publication, patient execution, and progress/safety operations
are still open.

## What "done" means here

**Iteration 1 (Foundation and access), Iteration 2 (Assessment, goals,
measurements), and all of Iteration 3 (calculations *and* recipes)** from
the spec's own section 38 recommended sequence are built:

- Engagement creation, read (professional/patient/back-office), update
  (non-historical metadata), pause, resume, complete, terminate, and
  care-team member addition — spec 11.1-11.8, plus `resume` from 19.2 which
  the public API list omits (see architecture decision 3).
- Nutrition assessments: create, add/update draft facts (PUT-upsert),
  complete, get, list facts — spec 12.1-12.5.
- Goals: create, update, change status (small explicit transition table)
  — spec 13.1-13.3.
- Measurements: professional recording (with local unit conversion,
  kg/cm-canonical), patient self-submission, list — spec 13.4-13.6.
- Back-office engagement search and detail — spec 18.1-18.2 (camelCase
  query-param aliases, fixed in session 3).
- **Versioned advisory-target calculations** — BMI, three BMR formulas,
  TDEE, energy target, protein/carbohydrate/fat targets, hydration target
  (spec 13.7-13.8, 19.6), with formula-allowlist enforcement, safety
  clamping that retains raw and final values, `NOT_CALCULABLE` for missing
  inputs, professional review/override that takes effect downstream,
  reproduction from the stored input snapshot, and a macro-energy
  reconciliation report (session 3).
- **Recipes** (spec 15, 23.9, and 19.6's `calculateRecipeNutrition`) —
  authoring with draft/publish versioning and supersession, ingredients
  resolved and snapshotted against a Food Catalogue mock port, nutrient
  aggregation with per-ingredient contributions and per-serving values,
  household-measure conversion delegated to the catalogue, allergen
  propagation, and back-office moderation of platform-visible recipes
  (session 4).
- Real, verified-nutritionist-only authorisation
  (`app.modules.nutrition.infrastructure.providers_adapter.ProvidersAdapter`,
  `NUTRITION_PROVIDER_TYPES = frozenset({"NUTRITIONIST"})`), engagement-
  scoped BOLA resistance (`application/access.py` — primary nutritionist,
  patient, or active care-team member; 404 not 403 for unrelated callers),
  optimistic locking (`If-Match` + row-level `for_update`), idempotent
  engagement creation (shared `idempotency_keys` table), transactional
  outbox (`nutrition_event_outbox`), append-only polymorphic status
  history + audit trail with DB-trigger immutability.
- **44 tests in `tests/test_nutrition_module.py`** (39 against real
  PostgreSQL, 5 pure unit tests of the formula and recipe-aggregation
  modules — both of which take no session and no clock precisely so this is
  possible). Sessions 1-2
  covered: full engagement→assessment→fact→goal→measurement
  happy path, permission checks (patient can't create engagement, can't
  create goals), provider-authorisation checks (unverified nutritionist
  rejected, can't name another nutritionist as primary), dependant
  rejection, duplicate-open-engagement rejection, cross-patient and
  cross-nutritionist BOLA (both correctly 404, not 403 — see "Architecture
  decisions" below), stale-`If-Match` version conflict, full assessment
  lifecycle including fact upsert-in-place and post-completion
  immutability, goal status transition table (legal and illegal
  transitions), measurement unit conversion (lb→kg) and incompatible-unit
  rejection, care-team member addition, back-office search/detail,
  idempotent engagement-creation replay, DB-trigger-level fact
  immutability on a completed assessment (session 2), and
  `screeningResponseId` validation against a real Screening Runtime
  submission — not found and cross-patient cases (session 2). Session 3
  added the thirteen listed in "Session 3" #8.

**Explicitly NOT built** (still the bulk of the spec — see "Suggested order
for the next session" below):

- **`calculatePlanNutrition`** (spec 19.6) — needs the plan aggregate
  below. (`calculateRecipeNutrition` **is** built, as recipe aggregation —
  see "Session 4" #6 for why it lives on the recipe version rather than in
  `nutrition_calculation_records`.)
- **A real Food and Nutrient Catalogue.** `app/shared/food_catalogue/port.py`
  is a mock with four seeded foods and a six-nutrient vocabulary. Real
  composition data, a full nutrient set, allergen coding, and food
  recalls-as-events all wait on a real module.
- **Recipe features beyond authoring**: no cost estimation, no scaling to a
  target energy, no ingredient substitution suggestions, no
  `ORGANISATION` visibility (there is no organisation aggregate for a
  nutritionist to belong to, so the value is declared and unreachable), and
  no patient-facing recipe read API — recipes reach patients through plans,
  which now exist (session 5) but are not yet *assigned* to a patient
  (Iteration 5), so a patient still has no recipe-bearing read surface.
- ~~**Iteration 4 (Plan authoring and safety)**~~ — **BUILT in session 5**,
  except its external safety adapters. The plan/version/day/meal/item/
  alternative aggregate, target sets, and validation runs/findings all
  exist. Still **not** built, and gated on modules that don't exist:
  Medical Records as a real allergy source, and the drug/nutrient
  interaction, supplement-screening and anti-doping adapters. Allergens
  come from the engagement's own completed assessments instead — so a
  validated plan means "consistent with what this engagement knows", not
  "clinically cleared".
- **Iteration 5 (Publication and assignment)**: assignment, acknowledgement,
  replacement, pause, revoke and expiry, plus the patient active-plan APIs
  (spec 16.1-16.6, 16.16). `nutrition_plan_assignments` and
  `nutrition_assignment_status_history` don't exist. Note the *version*
  lifecycle (submit/review/publish/supersede/withdraw) and immutable
  publication were built in session 5 — what remains here is giving a
  published version to a patient with a start date, and the reviewer
  routing behind `submit_for_review`.
- **Iteration 6 (Patient execution)**: meal logs, adherence entries/
  summaries, shopping-list generation, Documents/Notifications
  integration (spec 16.7-16.11). `nutrition_shopping_lists/_items`,
  `nutrition_meal_logs/_items`, `nutrition_adherence_entries` don't exist.
- **Iteration 7 (Progress and safety operations)**: progress review/
  amendment, safety flags, referrals, follow-up recommendations, provider-
  suspension/consent-withdrawal/allergy-recall event processing (spec
  16.12, 17). `nutrition_progress_reviews`, `nutrition_safety_flags`,
  `nutrition_referrals` don't exist.
- **Iteration 8 (Production hardening)**: back-office corrections/export
  (spec 18.5-18.6), reconciliation, scheduled jobs (spec 27 — e.g.
  expiring stale `PROPOSED` engagements, which matters less here since
  this build never produces that status — see below), sharing grants
  (spec 16.13-16.15), professional notes.
- `nutrition_inbox_events`/`nutrition_processed_events`/
  `nutrition_source_projections` (spec 23.25) — nothing in this build
  consumes a real external event feed yet. Every module this one would
  consume events from (`ProviderApproved`/`ConsentWithdrawn`/
  `ClinicalAllergyRecorded`/`FoodProductRecalled`/...) either doesn't
  exist as a real module or doesn't yet publish real domain events another
  module subscribes to — see "What doesn't exist yet" below.
- `nutrition_idempotency_records` (spec 23.26) — like every other module,
  HTTP idempotency uses the shared `idempotency_keys` table.

## Architecture decisions (read this before changing anything)

### 1. What doesn't exist yet, and how engagement creation copes

Confirmed via direct search of `app/modules/` and `app/shared/`:

| Module the spec assumes | Reality in this codebase |
|---|---|
| Consent | Doesn't exist. No module, **no shared mock port either** (unlike Payments/Medication Catalogue/Documents/Medical Records, which all have `app/shared/*/port.py` mocks). `consentReference` is accepted and stored (`nutrition_engagements.consent_reference_id`) but only checked for presence (`NUTRITION_CONSENT_REQUIRED` if null) — its "active" status is never validated against anything, since there's nothing real or mocked to validate it against. Deliberately **not** invented this session: building a brand-new shared cross-cutting mock (unlike a module-specific one) is a bigger unilateral architectural move than warranted for one field, and this repo has multiple concurrent sessions that could collide on exactly that kind of shared-infrastructure decision (see "Repo-wide context" below). |
| Screening (runtime + evaluation) | **Does** exist as real modules (`screening_runtime`, `screening`) — unlike when Prescriptions was built. **Session 2**: `screeningResponseId` is now validated at assessment creation against a real `screening_runtime` submission via `ScreeningAdapter` (existence + patient ownership) — see decision 11 below. |
| Medical Records | Doesn't exist as a real module. Mock port at `app.shared.medical_records.port` exists but is **not called** — this build doesn't touch safety-context at all (that's Iteration 4's `getNutritionSafetyContext`/`getAllergySummary`, needed for plan publication, which isn't built). |
| Food and Nutrient Catalogue | Doesn't exist as a real module. **Session 4 built the shared mock port** `app/shared/food_catalogue/port.py` (four seeded foods, a six-nutrient vocabulary, food-specific household-measure conversion via `convert_quantity` per spec 19.13). This *was* the "bigger unilateral architectural move" the Consent row below still declines to make — it was warranted here because recipes are unbuildable without food data, whereas `consentReference` is one field. |
| Providers | Real, already built. `ProvidersAdapter` (mirrors Prescriptions') resolves `NUTRITIONIST`-type, `ACTIVE`, `VERIFIED`/`CONDITIONALLY_VERIFIED` providers only. |
| Patients (Identity) | No dependant/guardian support (`[[project-identity-missing-patient-fields]]`) — `dependantId` is rejected outright at engagement creation with `NUTRITION_GUARDIAN_AUTHORITY_REQUIRED`, not silently accepted-but-unused like some other modules' looser handling. `nutrition_engagement_members.dependant_id` and `nutrition_measurements.dependant_id` columns exist for schema parity but are always `NULL`. |

### 2. Engagement status is collapsed to skip `PROPOSED`/`PENDING_CONSENT`/`PENDING_INTAKE`

Spec 9.1's workflow is `PROPOSED → (consent/intake round trips) → ACTIVE`.
Since every one of spec 11.1's synchronous validations (provider
authorised, subject exists, consent reference present, no duplicate open
engagement) already runs before this build's `create_engagement` inserts
a row, and none of those checks involve a real async round trip (no real
Consent service, no real "request nutrition screening/intake" trigger),
there is no genuine intermediate state to represent — the engagement is
created directly as `ACTIVE`. `PROPOSED`/`PENDING_CONSENT`/
`PENDING_INTAKE` remain declared, valid `EngagementStatus`/CHECK-
constraint values (schema-complete, per this codebase's "declare full
vocab, reach a subset" convention already established by Orders'
`domain/enums.py`) but are never produced by this build's only creation
path. If a future session adds a real consent round trip or intake
trigger, this is the place to reintroduce the intermediate statuses.

### 3. `resume` endpoint — added in session 3, reversing session 1's call

Spec section 11's public API list (11.1-11.8) has no `resume` — only the
internal `NutritionEngagementCommandService.resumeEngagement` (spec 19.2),
which has no corresponding public route. Sessions 1 and 2 built exactly the
given public contract and left `PAUSED` as a dead end, flagging it as
something a future session might trip over.

**Session 3 built it** (`POST /nutrition/engagements/{id}/resume`,
`PAUSED -> ACTIVE`, `NutritionEvent.ENGAGEMENT_RESUMED`). The reasoning that
changed the call: a paused engagement that can only reach `COMPLETED` or
`TERMINATED` means pausing care — for a pregnancy, a hospital admission, a
few weeks of travel — forces closing the engagement and losing its
assessment, goal, and measurement history to restart it. The spec's own
internal command says resuming is intended, so the missing route reads as an
omission from the API list rather than a deliberate restriction. It reuses
`PauseEngagementRequest` (both bodies are a single optional `reason`).

### 4. Local unit conversion for measurements, not the Food Catalogue port

`app.modules.nutrition.domain.units` is a small, local, pure conversion
table (kg/cm canonical, lb/g/m/in/ft recognised) — **not** a call to the
spec's `convertQuantity` Food-Catalogue port (spec 19.13), which is for
food/serving/recipe quantities (Iteration 3+), not body measurements. Only
`WEIGHT`, `HEIGHT`, `WAIST_CIRCUMFERENCE`, `HIP_CIRCUMFERENCE`,
`BODY_FAT_PERCENTAGE`, `LEAN_MASS`, `MUSCLE_MASS` have a declared
canonical unit; `HYDRATION_MARKER`, `RESTING_ENERGY_ESTIMATE`,
`TRAINING_DURATION`, `PERFORMANCE_METRIC`, `BMI`, `CUSTOM` pass their
reported unit through unchanged (no fixed canonical system given in the
spec for these). An unrecognised unit for a canonical-having type is
rejected with `NUTRITION_MEASUREMENT_UNIT_INCOMPATIBLE` (422).

### 5. One polymorphic `nutrition_status_history` table

Matches the spec's own section 4.2 table list literally — **one**
`nutrition_status_history` table, not per-aggregate ones (contrast with
the Orders spec, which named three separate history tables and got three
separate tables). `entity_type` (`ENGAGEMENT`/`ASSESSMENT`/`GOAL`)
discriminates; `entity_id` is a bare UUID with no FK since it points at
different tables depending on `entity_type`. Immutable via a DB trigger
(`reject_nutrition_immutable_change`), same pattern as
`nutrition_audit_events` and Orders' own three history tables.

### 6. Trimmed schema vs. the literal spec DDL

`app/modules/nutrition/domain/models.py`'s own docstring lists every
deviation in detail (read it before adding columns back). Summary:

- **13 tables built** (of the spec's ~37 in section 4.2):
  `nutrition_engagements`, `nutrition_engagement_members`,
  `nutrition_status_history`, `nutrition_assessments`,
  `nutrition_assessment_facts`, `nutrition_goals`,
  `nutrition_measurements`, `nutrition_audit_events`,
  `nutrition_event_outbox`, — session 3 —
  `nutrition_calculation_records`, and — session 4 —
  `nutrition_recipe_templates`, `nutrition_recipe_versions`,
  `nutrition_recipe_ingredients`.
- `nutrition_recipe_templates.current_version_id`/`published_version_id`
  are bare UUIDs **with no FK**, the second exception to "same-module
  references get a real FK" (after `nutrition_goals.baseline_measurement_id`)
  and for the same reason: a real FK would form an unresolvable cycle with
  `nutrition_recipe_versions.recipe_id`, since each table's row has to exist
  before the other's can point at it.
- **Business numbers** for recipes come from a third sequence,
  `nutrition_recipe_number_seq` (`NRCP-{year}-{n:06d}`), read via
  `nextval()` like the engagement and assessment ones. Versions and
  ingredients have no business number in the spec's own DDL, so none was
  added.
- `nutrition_calculation_records` has **no `version` column**, unlike most
  aggregates here — and the spec's own DDL doesn't give it one either. A
  record is written once, then only closed out by a review (guarded by a
  `review_status` state check) or superseded by a new record pointing back
  via `supersedes_calculation_id`. There is no edit path for the calculated
  values, which is what makes spec 21.6's "configuration changes do not
  alter historical results" hold structurally rather than by convention.
  Two CHECK constraints beyond the spec's three enforce invariants the spec
  only states in prose: `nutrition_calculation_clamp_values_check` (a
  clamped record must keep both raw and final values) and
  `nutrition_calculation_override_check` (an `OVERRIDDEN` record must have a
  value and a reason code).
- Outbox is `nutrition_event_outbox`, not the spec's plain `event_outbox`
  (Identity already owns that name) — same rename every module has made.
- `_encrypted`-suffixed columns (`closure_comments_encrypted`,
  `interpreted_summary_encrypted`, `description_encrypted`) are plain
  unencrypted `Text` columns — no field-level encryption key is
  provisioned for Nutrition yet, same documented gap Orders'
  `contact_snapshot_encrypted` already carries.
- `nutrition_goals.baseline_measurement_id` is a bare UUID **with no FK**,
  an exception to "same-module references get a real FK" — a real FK
  would form an unresolvable cycle with `nutrition_measurements.goal_id`
  (confirmed via a live SQLAlchemy `SAWarning` during autogenerate: "Cannot
  correctly sort tables... mutually dependent foreign key constraints").
  Neither direction is populated by a write path needing the other to
  exist first in this build.
- The spec's optional configurable `ux_nutrition_open_engagement_scope`
  partial unique index (COALESCE-based, section 23.2) **is** built — by
  hand in the migration (SQLAlchemy's declarative `Index()` can't express
  a `COALESCE(...)` expression), same reasoning Orders' migration
  hand-adds sequences/triggers outside the ORM model. This is what backs
  `NUTRITION_ENGAGEMENT_ALREADY_EXISTS`.
- **Business numbers** (`engagement_number`/`assessment_number`) come from
  two dedicated Postgres sequences (`nutrition_engagement_number_seq`,
  `nutrition_assessment_number_seq`), read via `nextval()` in
  `infrastructure/numbering.py` — not reset per calendar year, same
  reasoning as Orders' `numbering.py`. Goals and measurements have no
  business-number column in the spec's own DDL, so none was added.
- **Schema migration is one file**: `10a93276c24b_nutrition_module_schema.py`,
  autogenerated then hand-adjusted (sequences, the COALESCE partial index,
  immutability triggers added; the same spurious
  `fk_pharmacy_order_inventory_reservation` autogenerate artifact on
  `pharmacy_orders` that Orders' own two migrations already document and
  strip was removed here too — confirmed **still** present in autogenerate
  output this session, i.e. still nobody's fixed Pharmacies' own dormant-
  schema drift; not this module's concern to fix either). A second,
  small migration was added in session 2 —
  `4778d39bb2f5_nutrition_assessment_fact_immutability_.py` — see
  decision 7. A third in session 3 —
  `2b9146a5c674_nutrition_calculation_records.py`, additive on top of
  Orders' `0a7302ee33de`, with **both** the `pharmacy_orders` FK artifact and
  a `drop_index` of this module's own `ux_nutrition_open_engagement_scope`
  stripped by hand (autogenerate can't see an index declarative `Index()`
  can't express, so it proposes dropping it every run — dropping it would
  silently remove what enforces `NUTRITION_ENGAGEMENT_ALREADY_EXISTS`).
  A fourth in session 4 — `f371c684b2d4_nutrition_recipe_templates_versions_.py`,
  additive on top of Orders' `1dd72551861f`, adding the three recipe tables
  plus the `nutrition_recipe_number_seq` sequence by hand, with the same two
  artifacts stripped again.
- Upgrade/downgrade cycle verified clean in all four sessions
  (`alembic downgrade -1` then `alembic upgrade head` against the dev DB,
  re-run for each migration as it was written).

### 7. Assessment fact upsert is in-place, not versioned

`PUT /assessments/{id}/facts/{factCode}` upserts on the natural key
`(assessment_id, fact_category, fact_code)` via a single `INSERT ...
ON CONFLICT DO UPDATE` (`infrastructure/repositories.py`'s
`SqlAlchemyNutritionAssessmentFactRepository.upsert`) while the
*assessment* is `DRAFT`/`IN_PROGRESS`. The spec's per-fact
`fact_sequence`/`supersedes_fact_id`/`superseded_at` versioning columns
were dropped — the DDL's own note ("Completed assessments and their facts
must be immutable... Later corrections... never an in-place change") only
binds once the assessment reaches `COMPLETED`, which this build enforces
two ways: application-level (`_MUTABLE_ASSESSMENT_STATUSES` check,
`NUTRITION_ASSESSMENT_IMMUTABLE`, tested by
`test_assessment_fact_and_completion_flow`) and, **as of session 2**, a
real DB trigger as defence in depth —
`trg_nutrition_assessment_facts_immutable_when_completed`
(`4778d39bb2f5_nutrition_assessment_fact_immutability_.py`), whose
function (`reject_nutrition_completed_assessment_fact_change`) looks up
the parent's status with a `SELECT ... FROM nutrition_assessments WHERE
id = OLD.assessment_id` subquery and raises if `COMPLETED`, on `BEFORE
UPDATE OR DELETE FOR EACH ROW`. (Session 1 flagged this as a real gap —
the fact table has no status column of its own to key a flat trigger off,
unlike `nutrition_status_history`/`nutrition_audit_events`'s
`reject_nutrition_immutable_change`, so it needed a join instead of being
just another table added to that same loop — and left it for "the next
session rather than fixed here... needs a bit more care than the flat
append-only-table triggers already in place." That care turned out to be
one subquery.) `test_completed_assessment_fact_immutable_at_db_level`
proves this by going around the service layer entirely — a raw ORM-level
`UPDATE`/`DELETE` via `session_factory`, not an API call — so it's
actually exercising the trigger, not re-proving the application-level
check `test_assessment_fact_and_completion_flow` already covers.

The first fact write on a `DRAFT` assessment automatically transitions it
to `IN_PROGRESS` (`assessment_service.upsert_fact`) — cheap, matches spec
8.2's status model having both values, no separate endpoint needed.

### 8. BOLA resistance: 404-before-403 by construction, not by special-casing

`application/access.py`'s `require_read_access` raises
`NUTRITION_ENGAGEMENT_NOT_FOUND` (404) for any caller who is neither the
primary nutritionist, the patient, nor an active care-team member — per
spec section 26 ("Use 404 for inaccessible resources to avoid subject
enumeration"). Because every mutating route (`pause`/`complete`/
`terminate`/`update`) first calls the read-access-checked getter to
resolve the *current* version for the `If-Match` fallback, **a totally
unrelated nutritionist gets 404, never reaching the write-only
`require_primary_nutritionist` 403 check inside the service method**. A
*related*-but-unauthorised caller (e.g. a `CARE_TEAM_VIEWER` member trying
to pause an engagement only the primary nutritionist may pause) *would*
reach and trigger that 403. `test_cross_nutritionist_bola_on_pause`
documents and asserts the 404 case specifically; the 403-for-a-related-
but-lesser-role case isn't currently exercised by a test — worth adding
if care-team-scoped write permissions ever get more granular than
"primary nutritionist only."

### 9. Permissions added (all additive)

`app/modules/identity/domain/enums.py`'s `PermissionCode` gained the full
Nutrition spec 6.1/6.2/6.3 vocabulary (37 members) in session 1, plus
`NUTRITION_CALCULATION_REVIEW_SELF` in session 3 (spec 24.2's
`NUTRITION_CALCULATION_REVIEW`, `_SELF`-suffixed per this module's
convention, granted to `NUTRITIONIST`). **Running** a calculation reuses
`NUTRITION_ENGAGEMENT_UPDATE_SELF` rather than adding a second code — the
spec grants no separate calculate permission, and running one is an
engagement-scoped professional action; reviewing/overriding is its own act
and gets its own code.
`scripts/seed_roles_permissions.py` adds `NUTRITION_PROVIDER_PERMISSIONS`
(→ `NUTRITIONIST` only — **not** `DOCTOR`, mirroring how
`PRESCRIPTION_PROVIDER_PERMISSIONS` is `DOCTOR`-only and `NUTRITIONIST`
doesn't get it back; spec 2.1's "only an active, verified... nutrition
professional" is read as excluding doctors from authoring nutrition
engagements/plans), `NUTRITION_PATIENT_PERMISSIONS` (→ `PATIENT`), and
`NUTRITION_BACKOFFICE_PERMISSIONS`/`_APPROVER_PERMISSIONS` (→
`BACK_OFFICE_REVIEWER`/`BACK_OFFICE_APPROVER`, same reviewer/approver
split as every other module — though only `NUTRITION_ENGAGEMENT_SEARCH`/
`_READ` are actually enforced by a route this session; the approver-only
extras — `NUTRITION_PLAN_TEMPLATE_MODERATE`,
`NUTRITION_SAFETY_CASE_ASSIGN`, `NUTRITION_ADMIN_CORRECT`,
`NUTRITION_EXPORT` — are declared but unreachable until their features
exist). `NUTRITION_ENGAGEMENT_READ_SELF` is granted to **both**
`NUTRITIONIST` and `PATIENT` (matching the spec listing the identical
permission code in both section 6.1 and 6.2) — the two audiences are
distinguished by which URL prefix they call
(`/nutrition/engagements/...` vs. `/nutrition/me/engagements/...`), not by
holding different permission strings; the *real* authorisation boundary
is the object-level check in `application/access.py`, not the permission
code (see decision 8's docstring in `engagement_routes.py` for why a
narrower permission-code-based route restriction here would actually be
weaker, not stronger).

### 10. Recipe of the engagement-scoped authorization helper

`application/access.py` centralises the "is this actor allowed to touch
this engagement" check used by all four services, so it isn't
reimplemented four times. Two layers, matching every other module:
`require_permission` (in `api/deps.py`) gates whether the caller's *role*
can ever call the endpoint; `access.py`'s functions gate whether *this
specific* engagement is theirs — comparing
`engagement.primary_nutritionist_user_id`/`patient_id` directly (no extra
query) for the common cases, falling back to a
`nutrition_engagement_members` lookup only for care-team members.
Professional write actions (pause/complete/terminate/update/add-member,
create-assessment/goal/measurement) are currently restricted to the
**primary nutritionist specifically** — a `SUPERVISING_NUTRITIONIST`/
`ASSISTANT` care-team member can be added (spec 11.5) but can't yet
mutate engagement/assessment/goal/measurement state, only read it. Worth
revisiting once the spec's finer-grained `accessScope` per member (spec
11.5's `accessScope: ["PLAN_READ", "PROGRESS_READ"]`) has a real
enforcement point to key off of — right now `access_scopes` is stored
(JSONB) but never read back for an authorization decision.

### 11. Real Screening adapter, added session 2

`app.modules.nutrition.infrastructure.screening_adapter.ScreeningAdapter`
is a direct real-module-to-real-module call (constructed fresh per call
site in `api/deps.py`'s `_screening_adapter`, no port) into
`screening_runtime`'s own `SqlAlchemyResponseSnapshotRepository.get_by_id`
— the exact pattern `app.modules.prescriptions.infrastructure
.consultations_adapter.ConsultationsAdapter` already established for
calling into Consultations. `NutritionAssessmentService.create_assessment`
now validates a non-null `screening_response_id` two ways before
inserting the assessment: not found ->
`NUTRITION_SCREENING_RESPONSE_NOT_FOUND` (404); found but
`submission.patient_id != engagement.patient_id` ->
`NUTRITION_SCREENING_RESPONSE_PATIENT_MISMATCH` (422) — deliberately
*not* reusing `ConsultationsAdapter`'s own unused
`validate_prescribing_relationship` convenience method as a model (that
method is dead code, defined but never actually called from
`draft_service.py`, which does the same two checks inline instead) —
`ScreeningAdapter` only exposes the one method (`get_submission`) this
build actually calls, matching what's actually used rather than what
looks tidier. Dependant screening responses aren't special-cased (no
dependant support in this module at all — see decision 1's Patients row);
`ScreeningResponseSnapshot.dependant_id` is read into
`ScreeningSubmissionSummary` but never compared against anything.

The finer-grained `screening_definition_id`/`_version`/
`screening_assignment_id`/`screening_session_id` columns the spec's own
DDL lists alongside `screening_response_id` are still not reintroduced
(see decision 6/`domain/models.py`'s own docstring) — nothing in this
build reads them back, so adding the columns without a reader would just
be unused weight.

### 12. The calculation engine (session 3)

Fully described in "Session 3" #1-#3 above and in the two new modules' own
docstrings, which are the authoritative read before changing anything:
`domain/calculations.py` (why the formula layer is pure, how
`NOT_CALCULABLE`/clamping/the sex-specific alternative work) and
`application/calculation_service.py` (input resolution from real
measurements, chaining off prior *records* so overrides propagate, and the
review/override state machine). The four decisions most likely to be
"fixed" wrongly by a future session, in one line each:

- The formula layer takes no session and no clock **on purpose** — that is
  what makes reproduction and the reference-fixture unit tests possible.
- Chained inputs read the previous stored *record*, not a recomputation,
  **so that a professional override takes effect downstream**.
- A missing input is a stored `NOT_CALCULABLE` record returned with 200, not
  a 4xx — the attempt is auditable, and spec 21.6 forbids falling back to
  zero.
- An out-of-safe-range override is **refused, not clamped** — clamping an
  explicit professional instruction would leave them believing a number they
  never chose is in force.

### 13. The recipe layer (session 4)

Fully described in "Session 4" above and in the three new modules' own
docstrings, which are the authoritative read before changing anything:
`app/shared/food_catalogue/port.py` (why nutrients are per a declared
reference quantity and why `convert_quantity` is the catalogue's job),
`domain/recipe_nutrients.py` (why aggregation is pure, and why it is *not*
a `Formula` in `domain/calculations.py`), and
`application/recipe_service.py` (the draft-only-mutable rule, supersession,
and when moderation applies). The five decisions most likely to be "fixed"
wrongly by a future session, in one line each:

- **Recipe nutrients do not belong in `nutrition_calculation_records`** —
  that table is engagement-scoped and single-valued; a recipe is neither.
  See "Session 4" #6, which reverses session 3's own suggestion.
- **Only a `DRAFT` version is mutable**, and every edit recomputes the
  summary — which is the whole reason a published version's numbers can be
  trusted.
- **The catalogue is read at write time and snapshotted, never re-read.** A
  later catalogue revision must not silently restate a recipe somebody has
  already been given.
- **An unconvertible quantity is refused, not stored as zero** — a "1 cup of
  chicken breast" line contributing nothing is exactly the silent-zero
  failure spec 21.6 forbids.
- **Publishing supersedes, it does not overwrite.** A patient holding
  version 1 keeps seeing what version 1 said.

## Repo-wide context you need

This repo has **multiple concurrent Claude Code sessions** building
different modules. Run `git status` before assuming exclusive ownership
of any file. Across sessions 1-2, Nutrition's own work touched only
`app/modules/nutrition/**`, its migrations,
`tests/test_nutrition_module.py`, `backend/api-tests/nutrition-*.http` +
`backend/api-tests/README.md` (session 2 only), and the additive
shared-file edits listed below — nothing else. **Session 3 was different:
it worked on Orders as well as Nutrition** (see
`ORDERS_MODULE_HANDOFF.md`'s "Session 3"), so its diff spans
`app/modules/orders/**`, `app/modules/pharmacies/domain/models.py`
(docstring only), `app/core/config.py`, and two migrations rather than one.
**Session 4 was the same**: it worked on Orders (Iteration 4, prescription
orders) as well as Nutrition, so its diff spans `app/modules/orders/**`,
`app/core/config.py`, and two migrations. It also added a **new shared
package**, `app/shared/food_catalogue/` — the first new shared mock port
since this module started, and the kind of cross-cutting addition another
concurrent session could plausibly have wanted too, so check for a
duplicate before adding another food-data abstraction.
Nutrition's own session-3 changes are still confined to
`app/modules/nutrition/**` plus the additive shared edits listed under
"Files modified in session 3".

The dev database (`health_platform`, shared across sessions per
`[[project-dev-environment-notes]]`) was already at Orders' `a33f2e6e9f74`
head when session 1 started, and at Nutrition's own `4778d39bb2f5` when
session 3 started; every Nutrition migration has been applied on top of
whatever head it found, additively. **The current head is
`f371c684b2d4`** (session 4's recipe migration, itself on top of Orders'
`1dd72551861f` from the same session).

Session 2 hit this first-hand: two of this session's own `pytest`
invocations run concurrently against each other (not a *different*
session — just an unmanaged background run plus a foreground one, both
from this same session) produced spurious failures in unrelated Screening
test files, because the autouse `_clean_database` fixture truncates every
table before every test and two processes doing that at once corrupt
each other's fixtures mid-test. A clean, single, uncontended run showed
610/610 passing. Treat any failure that mentions `ACCESS_TOKEN_INVALID`,
a `Role`/`Permission` `NoResultFound`, or a `permissions_code_key`
duplicate-key `IntegrityError` **in a test file you didn't touch** as a
signal to check for a concurrent `pytest` process (yours or another
session's) before concluding there's a real regression.

## Files created in session 1

```
backend/app/modules/nutrition/__init__.py
backend/app/modules/nutrition/domain/__init__.py
backend/app/modules/nutrition/domain/models.py
backend/app/modules/nutrition/domain/enums.py
backend/app/modules/nutrition/domain/events.py
backend/app/modules/nutrition/domain/exceptions.py
backend/app/modules/nutrition/domain/repositories.py
backend/app/modules/nutrition/domain/units.py
backend/app/modules/nutrition/infrastructure/__init__.py
backend/app/modules/nutrition/infrastructure/repositories.py
backend/app/modules/nutrition/infrastructure/numbering.py
backend/app/modules/nutrition/infrastructure/providers_adapter.py
backend/app/modules/nutrition/infrastructure/identity_adapter.py
backend/app/modules/nutrition/application/__init__.py
backend/app/modules/nutrition/application/schemas.py
backend/app/modules/nutrition/application/access.py
backend/app/modules/nutrition/application/engagement_service.py
backend/app/modules/nutrition/application/assessment_service.py
backend/app/modules/nutrition/application/goal_service.py
backend/app/modules/nutrition/application/measurement_service.py
backend/app/modules/nutrition/application/outbox_dispatcher.py
backend/app/modules/nutrition/api/__init__.py
backend/app/modules/nutrition/api/deps.py
backend/app/modules/nutrition/api/dto.py
backend/app/modules/nutrition/api/engagement_routes.py
backend/app/modules/nutrition/api/assessment_routes.py
backend/app/modules/nutrition/api/goal_routes.py
backend/app/modules/nutrition/api/measurement_routes.py
backend/app/modules/nutrition/api/patient_routes.py
backend/app/modules/nutrition/api/backoffice_routes.py
backend/app/modules/nutrition/api/router.py
backend/alembic/versions/10a93276c24b_nutrition_module_schema.py
backend/tests/test_nutrition_module.py
backend/NUTRITION_MODULE_HANDOFF.md   (this file)
```

## Files created in session 2

```
backend/alembic/versions/4778d39bb2f5_nutrition_assessment_fact_immutability_.py
backend/app/modules/nutrition/infrastructure/screening_adapter.py
backend/api-tests/nutrition-provider.http
backend/api-tests/nutrition-self-service.http
backend/api-tests/nutrition-back-office.http
```

## Files created in session 3

```
backend/app/modules/nutrition/domain/calculations.py
backend/app/modules/nutrition/application/calculation_service.py
backend/app/modules/nutrition/api/calculation_routes.py
backend/alembic/versions/2b9146a5c674_nutrition_calculation_records.py
```

## Files created in session 4

```
backend/app/shared/food_catalogue/__init__.py
backend/app/shared/food_catalogue/port.py
backend/app/modules/nutrition/domain/recipe_nutrients.py
backend/app/modules/nutrition/application/recipe_service.py
backend/app/modules/nutrition/api/recipe_routes.py
backend/alembic/versions/f371c684b2d4_nutrition_recipe_templates_versions_.py
backend/api-tests/nutrition-recipes.http
```

## Files modified in session 1 (all additive)

- `backend/app/modules/identity/domain/enums.py` — added 37
  `PermissionCode` members (Nutrition spec 6.1-6.3), no removals.
- `backend/scripts/seed_roles_permissions.py` — added permission
  descriptions + three bundles (`NUTRITION_PROVIDER_PERMISSIONS`,
  `NUTRITION_PATIENT_PERMISSIONS`, `NUTRITION_BACKOFFICE_PERMISSIONS`/
  `_APPROVER_PERMISSIONS`) + wired them into `NUTRITIONIST`/`PATIENT`/
  `BACK_OFFICE_REVIEWER`/`BACK_OFFICE_APPROVER`.
- `backend/alembic/env.py` — one import line registering
  `app.modules.nutrition.domain.models` on `Base.metadata`.
- `backend/app/main.py` — router include, outbox-loop background task, 6
  `openapi_tags` entries, one description paragraph.

## Files modified in session 2 (all additive)

- `backend/app/modules/nutrition/domain/exceptions.py` — added
  `NUTRITION_SCREENING_RESPONSE_NOT_FOUND` (404) and
  `NUTRITION_SCREENING_RESPONSE_PATIENT_MISMATCH` (422).
- `backend/app/modules/nutrition/application/assessment_service.py` —
  `NutritionAssessmentService` takes a new `screening: ScreeningAdapter`
  constructor argument; `create_assessment` validates a non-null
  `screening_response_id` against it.
- `backend/app/modules/nutrition/api/deps.py` — added
  `_screening_adapter` factory, wired into `get_assessment_service`.
- `backend/app/modules/nutrition/domain/models.py` — updated the
  `screening_response_id` docstring line (was: "no adapter validates it
  ... yet"; now describes `ScreeningAdapter`).
- `backend/api-tests/README.md` — registered the three new `.http` files
  in the file table.
- `backend/tests/test_nutrition_module.py` — added the two new tests
  described above, plus their imports.

## Files modified in session 3 (all additive)

- `backend/app/modules/identity/domain/enums.py` — one new
  `PermissionCode`: `NUTRITION_CALCULATION_REVIEW_SELF`.
- `backend/scripts/seed_roles_permissions.py` — its description plus adding
  it to `NUTRITION_PROVIDER_PERMISSIONS` (→ `NUTRITIONIST`).
- `backend/app/main.py` — one new `openapi_tags` entry
  (`Nutrition — Calculations`) and an updated description paragraph.
- `backend/api-tests/nutrition-provider.http` + `README.md` — resume and the
  full calculation chain (including review/override and reproduce).
- Within the module: `domain/enums.py` (calculation vocabularies),
  `domain/models.py` (`NutritionCalculationRecord` + docstring),
  `domain/exceptions.py` (nine calculation error codes),
  `domain/events.py` (`ENGAGEMENT_RESUMED`),
  `infrastructure/repositories.py`
  (`SqlAlchemyNutritionCalculationRepository`),
  `application/engagement_service.py` (`resume_engagement`),
  `application/schemas.py`, `api/deps.py`, `api/dto.py`, `api/router.py`,
  `api/engagement_routes.py` (resume route),
  `api/backoffice_routes.py` (camelCase query aliases),
  `tests/test_nutrition_module.py`.

## Files modified in session 4 (all additive)

- `backend/app/main.py` — one new `openapi_tags` entry
  (`Nutrition — Recipes`) and an updated description paragraph.
- `backend/api-tests/README.md` — registered `nutrition-recipes.http`.
- Within the module: `domain/enums.py` (`RecipeStatus`,
  `RecipeVisibilityScope`, `RecipeVersionStatus`,
  `RecipeModerationDecision`, and an updated `CalculationType` docstring),
  `domain/models.py` (the three recipe tables + docstring),
  `domain/exceptions.py` (fourteen recipe/food error codes),
  `domain/events.py` (four recipe events),
  `infrastructure/repositories.py` (three recipe repositories),
  `infrastructure/numbering.py` (`next_recipe_number`),
  `application/schemas.py`, `api/deps.py`, `api/dto.py`, `api/router.py`,
  `tests/test_nutrition_module.py`.
- **No permission codes were added**, so
  `backend/app/modules/identity/domain/enums.py` and
  `backend/scripts/seed_roles_permissions.py` were untouched this session —
  see "Session 4" #7.

## Verifying the current state

```bash
cd backend
export PATH="/opt/homebrew/opt/libpq/bin:$PATH"   # per project memory: needed for pytest
.venv/bin/alembic upgrade head                     # applies cleanly, verified all four sessions
.venv/bin/python -m scripts.seed_roles_permissions  # no new permissions in session 4
.venv/bin/python -m pytest tests/test_nutrition_module.py -q   # 44 passed, verified session 4
```

All four migrations' downgrade/re-upgrade cycles were verified clean
(`alembic downgrade -1` then `alembic upgrade head` against the dev DB,
re-run for each migration as it was written). The dev DB's head is now
Nutrition's own `f371c684b2d4`.

Full-suite regression runs, each on a clean single invocation (see
"Repo-wide context" above for why that matters): 608 after session 1, 610
after session 2, 634 after session 3, and **658 passed in 528.72s
(0:08:48), zero failures** after session 4 — 13 new Nutrition tests and 10
new Orders tests, since session 4 worked on both modules (see
`ORDERS_MODULE_HANDOFF.md`).

## Suggested order for the next session

Rewritten after session 5, which closed item 1 (Iteration 4) and so made
the module able to produce the artefact it exists for. Items 2-6 of the
previous list are untouched and are renumbered below.

1. **Iteration 5 — publication workflow and assignment.** The natural next
   step, and the one that makes Iteration 4 useful to a patient rather than
   only to its author. Needed: `nutrition_plan_assignments` and
   `nutrition_assignment_status_history`; assigning a *published version*
   to the patient with a start date (the plan is a repeatable pattern —
   `day_number` is an offset, and the calendar mapping belongs here, which
   is why `nutrition_plan_days` deliberately stores no dates);
   acknowledgement, replacement, pause, revoke and expiry; and the patient
   active-plan read APIs (spec 16.1-16.6, 16.16).

   Two things Iteration 4 left ready for it:
   - `NUTRITION_PLAN_ASSIGN_SELF` is declared, seeded, and still
     unreachable — it is the permission this iteration should consume.
   - The version lifecycle already reaches `PENDING_REVIEW` via
     `submit_for_review`. **Half of the routing gap is now closed**
     (session 6): a back-office *queue* exists
     (`GET /back-office/nutrition/plan-versions/pending-review`, consuming
     `list_pending_review`). What is still missing is reviewer
     **assignment** — nothing routes a specific version to a specific
     reviewer, and `review()` remains engagement-membership-scoped, so the
     queue is today a visibility surface rather than a work queue.

   Also worth doing here: **write a `PLAN_NUTRIENTS` calculation record**
   alongside the version's own `nutrient_summary` when a plan is published.
   Session 3's original suggestion was right about plans (and wrong only
   about recipes) — a plan is engagement-scoped and headlining on mean
   daily energy is defensible. Iteration 4 did not do it because nothing
   consumed it yet; an assignment gives it a consumer.

2. **Iterations 6-7** (patient execution: meal logs, adherence, shopping
   lists; then progress reviews, safety flags, referrals). Both depend on
   Iteration 5's assignments — there is nothing to log against until a
   patient has been given a plan.

3. **A real Consent module or shared mock port** — unchanged from the
   previous list. `consentReference` is still only presence-checked.
   Session 4's Food Catalogue port is the precedent for when this becomes
   worth doing.

4. **Identity's missing date-of-birth and sex fields**
   (`[[project-identity-missing-patient-fields]]`) — unchanged. Still
   confined to `NutritionCalculationService._resolve_inputs` if it lands.

5. **Nutrition still has no scheduled-task loop.** This is no longer purely
   hypothetical: Iteration 5's assignment *expiry* will be the first job
   with something real to expire, so build the loop with that iteration
   rather than before it.
   `app/modules/orders/application/scheduled_tasks.py` remains the closest
   in-repo template.

6. **A real Food and Nutrient Catalogue**, whenever one exists — unchanged.
   Note the plan layer inherits the same snapshot discipline: a published
   plan reads its items' stored contributions and never re-queries, so a
   real catalogue would not retroactively restate existing plans. A
   "recompute against current data" affordance is worth offering for plans
   as well as recipes.

7. **The external safety adapters Iteration 4 deliberately skipped** —
   drug/nutrient interaction, supplement screening, anti-doping, and a real
   allergy source. This is gated on a real Medical Records module (and on
   `PRODUCTION_READINESS.md` P0-2 more broadly), not on Nutrition. Until
   then, do not let anything imply a validated plan is clinically cleared.
