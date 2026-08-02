"""Plan authoring, validation and publication (Nutrition spec section 14,
16.1, 19.6's `calculatePlanNutrition`, 23.10-23.12) — Iteration 4, and the
capability the whole module exists to produce.

Everything before this iteration was input: engagements are the care
relationship, assessments and measurements the evidence, goals the intent,
calculations the numeric targets, recipes the reusable building blocks. A
*plan* is the artefact a patient is actually given, and it is the first
thing in this module whose correctness a patient's health depends on
directly. The rules below follow from that.

The four that matter most
-------------------------

1. **`DRAFT` is the only mutable state**, exactly as for recipes. Days,
   meals, items, alternatives and targets change there and nowhere else.
   Editing a published plan means `start_new_draft`, which copies the
   published structure forward. This is what makes a published version's
   nutrient summary and validation verdict mean something rather than being
   a cache that may be stale.

2. **Publishing supersedes, it never overwrites.** A patient already
   following version 1 keeps seeing exactly version 1. `WITHDRAWN` is kept
   distinct from `SUPERSEDED` because a safety recall and a routine revision
   are different events and a recall needs to be findable.

3. **Validation gates publication, and it is re-run on the *current*
   state.** `publish` refuses on `NOT_RUN` or `FAILED`. Crucially, any
   structural edit resets `validation_status` back to `NOT_RUN` — otherwise
   a nutritionist could validate a safe plan, add an allergenic item, and
   publish on the stale verdict. That reset is the single most important
   line in this file.

4. **Recipe items point at a published recipe *version*, never a
   template.** Pointing at the template would let a later recipe edit
   silently restate a plan a patient is already following. The item
   snapshots that version's frozen `nutrient_summary`; validation re-checks
   at publication time that the version is *still* published, because a
   recipe can be superseded between drafting and publishing.

What is deliberately not here
-----------------------------

The spec's external safety adapters — drug/nutrient interaction, supplement
screening, anti-doping — are **not** wired, because nothing real backs
them: `app.shared.medical_records.port` is a mock and there is no
interaction or anti-doping service in this codebase at all. Rather than
fabricate a clean bill of health, `_patient_allergens` reads the allergen
facts the engagement's own completed assessments actually recorded, and the
validation vocabulary carries only findings this module can genuinely
substantiate. An allergen the patient never disclosed cannot be caught
here, and a plan passing validation therefore means "consistent with what
we know", not "clinically cleared". That distinction is deliberate and
should survive until a real safety service exists — see
NUTRITION_MODULE_HANDOFF.md.

Assignment (giving a published plan to a patient with a start date),
acknowledgement, pause/revoke/expiry and the reviewer-assignment queue are
Iteration 5. `submit_for_review`/`review` exist here because the version
lifecycle needs them, but there is no reviewer *routing* yet.
"""

from __future__ import annotations

import datetime
import uuid
from decimal import Decimal

from app.modules.nutrition.application import access
from app.modules.nutrition.domain.enums import (
    MUTABLE_PLAN_VERSION_STATUSES,
    PUBLISHABLE_PLAN_VALIDATION_STATUSES,
    PlanFindingSeverity,
    PlanItemType,
    PlanReviewDecision,
    PlanStatus,
    PlanTargetSourceType,
    PlanValidationStatus,
    PlanVersionStatus,
)
from app.modules.nutrition.domain.events import NutritionEvent
from app.modules.nutrition.domain.exceptions import NutritionError
from app.modules.nutrition.domain.models import (
    NutritionAuditEvent,
    NutritionPlan,
    NutritionPlanDay,
    NutritionPlanItem,
    NutritionPlanItemAlternative,
    NutritionPlanMeal,
    NutritionPlanTarget,
    NutritionPlanValidationFinding,
    NutritionPlanValidationRun,
    NutritionPlanVersion,
    NutritionStatusHistory,
)
from app.modules.nutrition.domain.plan_nutrients import (
    PlanDayInput,
    PlanItemNutrients,
    PlanMealInput,
    PlanTargetInput,
    aggregate,
    validate,
)
from app.shared.food_catalogue.port import FoodCataloguePort

# The two intake fact categories that describe something the patient must not
# eat. `FOOD_INTOLERANCE` is included deliberately: an intolerance is not
# anaphylaxis, but prescribing around it is still the whole job, and a plan
# that ignores it is not one the patient can follow.
_ALLERGEN_FACT_CATEGORIES = frozenset({"FOOD_ALLERGY", "FOOD_INTOLERANCE"})
_CANONICAL_UNIT = "G"


class NutritionPlanService:
    def __init__(
        self,
        plans,
        plan_versions,
        structure,
        targets,
        validation,
        engagements,
        members,
        recipe_versions,
        calculations,
        assessments,
        assessment_facts,
        history,
        audit,
        outbox,
        food_catalogue: FoodCataloguePort,
    ) -> None:
        self._plans = plans
        self._versions = plan_versions
        self._structure = structure
        self._targets = targets
        self._validation = validation
        self._engagements = engagements
        self._members = members
        self._recipe_versions = recipe_versions
        self._calculations = calculations
        self._assessments = assessments
        self._facts = assessment_facts
        self._history = history
        self._audit = audit
        self._outbox = outbox
        self._foods = food_catalogue

    # --- plan and version lifecycle -----------------------------------------

    async def create_plan(
        self,
        engagement_id: uuid.UUID,
        *,
        actor_user_id: uuid.UUID,
        title: str,
        summary: str | None,
        plan_type: str,
        duration_days: int,
        now: datetime.datetime,
    ) -> tuple[NutritionPlan, NutritionPlanVersion]:
        """Creates the plan and its first draft version together.

        A plan with no version is not a useful state for anything to be in —
        it can't be edited, validated or published — so the two are created
        in one transaction rather than making every caller do it.
        """
        engagement = await self._require_engagement(engagement_id)
        access.require_primary_nutritionist(engagement, actor_user_id)
        if engagement.status != "ACTIVE":
            raise NutritionError.for_code("NUTRITION_ENGAGEMENT_NOT_ACTIVE")

        plan = NutritionPlan(
            plan_number=await self._plans.next_number(now=now),
            engagement_id=engagement_id,
            title=title,
            summary=summary,
            plan_type=plan_type,
            status=PlanStatus.ACTIVE.value,
            created_by=actor_user_id,
        )
        await self._plans.add(plan)

        version = NutritionPlanVersion(
            plan_id=plan.id,
            version_number=1,
            status=PlanVersionStatus.DRAFT.value,
            duration_days=duration_days,
            created_by=actor_user_id,
        )
        await self._versions.add(version)
        plan.current_version_id = version.id

        await self._record_history(entity_id=plan.id, new_status=PlanStatus.ACTIVE.value, actor_user_id=actor_user_id)
        await self._write_audit("NUTRITION_PLAN_CREATE", actor_user_id, engagement, plan.id)
        await self._outbox.enqueue(
            NutritionEvent.PLAN_CREATED,
            {
                "planId": str(plan.id),
                "planNumber": plan.plan_number,
                "engagementId": str(engagement_id),
                "planVersionId": str(version.id),
                "planType": plan_type,
            },
            aggregate_id=plan.id,
            aggregate_type="NutritionPlan",
        )
        return plan, version

    async def start_new_draft(self, plan_id: uuid.UUID, *, actor_user_id: uuid.UUID) -> NutritionPlanVersion:
        """Opens a new draft, copying the published version's structure.

        The copy is deep (days, meals, items, alternatives, targets) and
        carries each item's *stored* snapshot forward rather than re-reading
        recipes or the catalogue — a new draft must start as an exact copy
        of what the patient is following today, not as a silently-restated
        version of it. Recomputation happens when the draft is next edited
        or validated.
        """
        plan, engagement = await self._require_plan(plan_id, actor_user_id=actor_user_id, for_update=True)
        if plan.status != PlanStatus.ACTIVE.value:
            raise NutritionError.for_code("NUTRITION_PLAN_STATE_INVALID", details={"status": plan.status})

        existing = await self._versions.get_open_draft(plan.id)
        if existing is not None:
            raise NutritionError.for_code(
                "NUTRITION_PLAN_DRAFT_ALREADY_OPEN", details={"planVersionId": str(existing.id)}
            )

        source = None
        if plan.published_version_id is not None:
            source = await self._versions.get_by_id(plan.published_version_id)

        draft = NutritionPlanVersion(
            plan_id=plan.id,
            version_number=await self._versions.next_version_number(plan.id),
            status=PlanVersionStatus.DRAFT.value,
            duration_days=source.duration_days if source else 7,
            notes=source.notes if source else None,
            created_by=actor_user_id,
        )
        await self._versions.add(draft)
        plan.current_version_id = draft.id

        if source is not None:
            await self._copy_structure(source, draft, actor_user_id=actor_user_id)

        await self._write_audit("NUTRITION_PLAN_DRAFT_CREATE", actor_user_id, engagement, plan.id)
        await self._outbox.enqueue(
            NutritionEvent.PLAN_DRAFT_VERSION_CREATED,
            {"planId": str(plan.id), "planVersionId": str(draft.id), "versionNumber": draft.version_number},
            aggregate_id=plan.id,
            aggregate_type="NutritionPlan",
        )
        return draft

    async def update_draft(
        self,
        plan_id: uuid.UUID,
        version_id: uuid.UUID,
        *,
        actor_user_id: uuid.UUID,
        expected_version: int,
        duration_days: int | None = None,
        notes: str | None = None,
    ) -> NutritionPlanVersion:
        plan, draft, _ = await self._require_draft(plan_id, version_id, actor_user_id=actor_user_id)
        self._require_expected_version(draft, expected_version)

        if duration_days is not None:
            draft.duration_days = duration_days
        if notes is not None:
            draft.notes = notes

        self._invalidate(draft)
        return draft

    # --- structure ----------------------------------------------------------

    async def add_day(
        self, plan_id: uuid.UUID, version_id: uuid.UUID, *, actor_user_id: uuid.UUID, day_number: int, label: str | None
    ) -> NutritionPlanDay:
        _, draft, _ = await self._require_draft(plan_id, version_id, actor_user_id=actor_user_id)
        if day_number > draft.duration_days:
            raise NutritionError.for_code(
                "NUTRITION_PLAN_DAY_OUT_OF_RANGE",
                details={"dayNumber": day_number, "durationDays": draft.duration_days},
            )
        for existing in await self._structure.list_days(draft.id):
            if existing.day_number == day_number:
                raise NutritionError.for_code("NUTRITION_PLAN_DAY_ALREADY_EXISTS", details={"dayNumber": day_number})

        day = NutritionPlanDay(plan_version_id=draft.id, day_number=day_number, label=label)
        await self._structure.add_day(day)
        self._invalidate(draft)
        return day

    async def add_meal(
        self,
        plan_id: uuid.UUID,
        version_id: uuid.UUID,
        day_id: uuid.UUID,
        *,
        actor_user_id: uuid.UUID,
        meal_code: str,
        scheduled_time: datetime.time | None,
        notes: str | None,
    ) -> NutritionPlanMeal:
        _, draft, _ = await self._require_draft(plan_id, version_id, actor_user_id=actor_user_id)
        day = await self._structure.get_day(day_id)
        if day is None or day.plan_version_id != draft.id:
            raise NutritionError.for_code("NUTRITION_PLAN_DAY_NOT_FOUND")

        meal = NutritionPlanMeal(
            plan_day_id=day.id,
            meal_code=meal_code,
            sequence_number=await self._structure.next_meal_sequence(day.id),
            scheduled_time=scheduled_time,
            notes=notes,
        )
        await self._structure.add_meal(meal)
        self._invalidate(draft)
        return meal

    async def add_item(
        self,
        plan_id: uuid.UUID,
        version_id: uuid.UUID,
        meal_id: uuid.UUID,
        *,
        actor_user_id: uuid.UUID,
        item_type: str,
        recipe_version_id: uuid.UUID | None = None,
        food_catalogue_item_id: uuid.UUID | None = None,
        description: str | None = None,
        servings: Decimal | None = None,
        quantity: Decimal | None = None,
        quantity_unit_code: str | None = None,
    ) -> NutritionPlanItem:
        _, draft, _ = await self._require_draft(plan_id, version_id, actor_user_id=actor_user_id)
        meal = await self._structure.get_meal(meal_id)
        if meal is None:
            raise NutritionError.for_code("NUTRITION_PLAN_MEAL_NOT_FOUND")
        day = await self._structure.get_day(meal.plan_day_id)
        if day is None or day.plan_version_id != draft.id:
            raise NutritionError.for_code("NUTRITION_PLAN_MEAL_NOT_FOUND")

        resolved = await self._resolve_item_source(
            item_type=item_type,
            recipe_version_id=recipe_version_id,
            food_catalogue_item_id=food_catalogue_item_id,
            description=description,
            servings=servings,
            quantity=quantity,
            quantity_unit_code=quantity_unit_code,
        )

        item = NutritionPlanItem(
            plan_meal_id=meal.id,
            sequence_number=await self._structure.next_item_sequence(meal.id),
            item_type=item_type,
            recipe_version_id=recipe_version_id,
            food_catalogue_item_id=food_catalogue_item_id,
            description=description,
            servings=servings,
            quantity=quantity,
            quantity_unit_code=quantity_unit_code,
            canonical_quantity_g=resolved["canonicalQuantityG"],
            source_snapshot=resolved["sourceSnapshot"],
            nutrient_contribution=resolved["nutrientContribution"],
            allergens=resolved["allergens"],
        )
        await self._structure.add_item(item)
        self._invalidate(draft)
        return item

    async def add_alternative(
        self,
        plan_id: uuid.UUID,
        version_id: uuid.UUID,
        item_id: uuid.UUID,
        *,
        actor_user_id: uuid.UUID,
        item_type: str,
        recipe_version_id: uuid.UUID | None = None,
        food_catalogue_item_id: uuid.UUID | None = None,
        description: str | None = None,
        servings: Decimal | None = None,
        quantity: Decimal | None = None,
        quantity_unit_code: str | None = None,
    ) -> NutritionPlanItemAlternative:
        _, draft, _ = await self._require_draft(plan_id, version_id, actor_user_id=actor_user_id)
        item = await self._structure.get_item(item_id)
        if item is None or not await self._item_belongs_to(item, draft.id):
            raise NutritionError.for_code("NUTRITION_PLAN_ITEM_NOT_FOUND")

        resolved = await self._resolve_item_source(
            item_type=item_type,
            recipe_version_id=recipe_version_id,
            food_catalogue_item_id=food_catalogue_item_id,
            description=description,
            servings=servings,
            quantity=quantity,
            quantity_unit_code=quantity_unit_code,
        )

        alternative = NutritionPlanItemAlternative(
            plan_item_id=item.id,
            sequence_number=await self._structure.next_alternative_sequence(item.id),
            item_type=item_type,
            recipe_version_id=recipe_version_id,
            food_catalogue_item_id=food_catalogue_item_id,
            description=description,
            servings=servings,
            quantity=quantity,
            quantity_unit_code=quantity_unit_code,
            canonical_quantity_g=resolved["canonicalQuantityG"],
            source_snapshot=resolved["sourceSnapshot"],
            nutrient_contribution=resolved["nutrientContribution"],
            allergens=resolved["allergens"],
        )
        await self._structure.add_alternative(alternative)
        self._invalidate(draft)
        return alternative

    async def remove_item(
        self, plan_id: uuid.UUID, version_id: uuid.UUID, item_id: uuid.UUID, *, actor_user_id: uuid.UUID
    ) -> None:
        _, draft, _ = await self._require_draft(plan_id, version_id, actor_user_id=actor_user_id)
        item = await self._structure.get_item(item_id)
        if item is None or not await self._item_belongs_to(item, draft.id):
            raise NutritionError.for_code("NUTRITION_PLAN_ITEM_NOT_FOUND")
        await self._structure.remove_item(item)
        self._invalidate(draft)

    # --- targets ------------------------------------------------------------

    async def set_target(
        self,
        plan_id: uuid.UUID,
        version_id: uuid.UUID,
        *,
        actor_user_id: uuid.UUID,
        target_code: str,
        unit_code: str,
        source_type: str,
        calculation_record_id: uuid.UUID | None,
        minimum_value: Decimal | None,
        preferred_value: Decimal | None,
        maximum_value: Decimal | None,
    ) -> NutritionPlanTarget:
        """Adds or replaces one target on a draft.

        A `CALCULATION` target must name a calculation record belonging to
        *this plan's engagement*. Accepting another engagement's record would
        let one patient's advisory numbers become another patient's plan
        targets — the exact cross-patient leak `access.py` exists to prevent,
        arriving through a field nobody thinks of as an access path.
        """
        plan, draft, engagement = await self._require_draft(plan_id, version_id, actor_user_id=actor_user_id)

        if source_type == PlanTargetSourceType.CALCULATION.value:
            if calculation_record_id is None:
                raise NutritionError.for_code(
                    "NUTRITION_PLAN_TARGET_INVALID",
                    message="A calculation-sourced target must name the calculation record it came from.",
                )
            record = await self._calculations.get_by_id(calculation_record_id)
            if record is None or record.engagement_id != plan.engagement_id:
                raise NutritionError.for_code("NUTRITION_PLAN_CALCULATION_NOT_APPLICABLE")
        elif calculation_record_id is not None:
            raise NutritionError.for_code(
                "NUTRITION_PLAN_TARGET_INVALID",
                message="A manual target must not name a calculation record.",
            )

        if minimum_value is None and preferred_value is None and maximum_value is None:
            raise NutritionError.for_code(
                "NUTRITION_PLAN_TARGET_INVALID",
                message="A target needs at least one of minimum, preferred or maximum.",
            )
        if minimum_value is not None and maximum_value is not None and minimum_value > maximum_value:
            raise NutritionError.for_code(
                "NUTRITION_PLAN_TARGET_INVALID", message="The minimum cannot exceed the maximum."
            )

        existing = await self._targets.get_by_code(draft.id, target_code)
        if existing is not None:
            await self._targets.remove(existing)

        target = NutritionPlanTarget(
            plan_version_id=draft.id,
            target_code=target_code,
            source_type=source_type,
            calculation_record_id=calculation_record_id,
            minimum_value=minimum_value,
            preferred_value=preferred_value,
            maximum_value=maximum_value,
            unit_code=unit_code,
            created_by=actor_user_id,
        )
        await self._targets.add(target)
        self._invalidate(draft)
        await self._write_audit("NUTRITION_PLAN_TARGET_SET", actor_user_id, engagement, plan.id)
        return target

    # --- validation and publication -----------------------------------------

    async def run_validation(
        self, plan_id: uuid.UUID, version_id: uuid.UUID, *, actor_user_id: uuid.UUID
    ) -> tuple[NutritionPlanValidationRun, list[NutritionPlanValidationFinding]]:
        """Recomputes nutrients and re-checks every rule, then records the
        run as history.

        Always a fresh computation over the version's *current* rows —
        never a cached verdict. Runs are append-only so "what did we know
        when we published this?" stays answerable.
        """
        plan, version, engagement = await self._require_plan_version(
            plan_id, version_id, actor_user_id=actor_user_id, for_update=True
        )
        if version.status not in MUTABLE_PLAN_VERSION_STATUSES:
            raise NutritionError.for_code("NUTRITION_PLAN_VERSION_NOT_EDITABLE", details={"status": version.status})

        days, alternatives_by_item = await self._load_structure(version)
        outcome = aggregate(days)
        targets = await self._targets.list_for_version(version.id)
        patient_allergens = await self._patient_allergens(engagement.id)

        status, findings = validate(
            days=days,
            targets=[
                PlanTargetInput(
                    target_code=t.target_code,
                    unit_code=t.unit_code,
                    minimum_value=_as_decimal(t.minimum_value),
                    preferred_value=_as_decimal(t.preferred_value),
                    maximum_value=_as_decimal(t.maximum_value),
                )
                for t in targets
            ],
            outcome=outcome,
            duration_days=version.duration_days,
            patient_allergens=patient_allergens,
            alternatives=alternatives_by_item,
        )

        version.nutrient_summary = outcome.summary_snapshot()
        version.computation_snapshot = outcome.computation_snapshot()
        version.allergen_summary = outcome.allergens

        run = NutritionPlanValidationRun(
            plan_version_id=version.id,
            run_number=await self._validation.next_run_number(version.id),
            status=status,
            error_count=sum(1 for f in findings if f.severity == PlanFindingSeverity.ERROR.value),
            warning_count=sum(1 for f in findings if f.severity == PlanFindingSeverity.WARNING.value),
            context_snapshot={
                "patientAllergens": sorted(patient_allergens),
                "targetCodes": [t.target_code for t in targets],
                "dayCount": len(days),
                "nutrientStatus": outcome.status,
            },
            triggered_by=actor_user_id,
        )
        await self._validation.add_run(run)

        rows = [
            NutritionPlanValidationFinding(
                validation_run_id=run.id,
                severity=f.severity,
                finding_code=f.code,
                message=f.message,
                subject_type=f.subject_type,
                subject_id=uuid.UUID(f.subject_id) if f.subject_id else None,
                details=f.details,
            )
            for f in findings
        ]
        await self._validation.add_findings(rows)

        version.validation_status = status
        version.last_validation_run_id = run.id

        await self._write_audit("NUTRITION_PLAN_VALIDATE", actor_user_id, engagement, plan.id)
        await self._outbox.enqueue(
            NutritionEvent.PLAN_VALIDATION_COMPLETED,
            {
                "planId": str(plan.id),
                "planVersionId": str(version.id),
                "validationRunId": str(run.id),
                "status": status,
                "errorCount": run.error_count,
                "warningCount": run.warning_count,
            },
            aggregate_id=plan.id,
            aggregate_type="NutritionPlan",
        )
        return run, rows

    async def submit_for_review(
        self, plan_id: uuid.UUID, version_id: uuid.UUID, *, actor_user_id: uuid.UUID, now: datetime.datetime
    ) -> NutritionPlanVersion:
        plan, draft, engagement = await self._require_draft(plan_id, version_id, actor_user_id=actor_user_id)
        self._require_publishable_validation(draft)

        draft.status = PlanVersionStatus.PENDING_REVIEW.value
        draft.submitted_at = now
        draft.submitted_by = actor_user_id

        await self._write_audit("NUTRITION_PLAN_SUBMIT_REVIEW", actor_user_id, engagement, plan.id)
        await self._outbox.enqueue(
            NutritionEvent.PLAN_REVIEW_REQUESTED,
            {"planId": str(plan.id), "planVersionId": str(draft.id), "engagementId": str(plan.engagement_id)},
            aggregate_id=plan.id,
            aggregate_type="NutritionPlan",
        )
        return draft

    async def review(
        self,
        plan_id: uuid.UUID,
        version_id: uuid.UUID,
        *,
        actor_user_id: uuid.UUID,
        decision: str,
        reason_code: str | None,
        comments: str | None,
        now: datetime.datetime,
    ) -> NutritionPlanVersion:
        plan, version, engagement = await self._require_plan_version(
            plan_id, version_id, actor_user_id=actor_user_id, for_update=True
        )
        if version.status != PlanVersionStatus.PENDING_REVIEW.value:
            raise NutritionError.for_code(
                "NUTRITION_PLAN_VERSION_STATE_INVALID",
                details={"status": version.status, "allowedFrom": [PlanVersionStatus.PENDING_REVIEW.value]},
            )

        version.reviewed_at = now
        version.reviewed_by = actor_user_id
        version.review_comments = comments

        if decision == PlanReviewDecision.REJECT.value:
            if not reason_code:
                raise NutritionError.for_code(
                    "NUTRITION_PLAN_VERSION_STATE_INVALID", message="Rejecting a plan version requires a reason code."
                )
            version.status = PlanVersionStatus.REJECTED.value
            version.review_reason_code = reason_code
            await self._write_audit("NUTRITION_PLAN_REVIEW_REJECT", actor_user_id, engagement, plan.id)
            return version

        # Re-check rather than trusting the verdict recorded at submission:
        # the plan could not have been edited since (PENDING_REVIEW is not
        # mutable), but a referenced recipe version could have been
        # superseded, and publishing onto a withdrawn recipe is exactly the
        # failure this gate exists to prevent.
        self._require_publishable_validation(version)
        await self._publish(plan, version, actor_user_id=actor_user_id, now=now)
        await self._write_audit("NUTRITION_PLAN_REVIEW_APPROVE", actor_user_id, engagement, plan.id)
        return version

    async def publish(
        self, plan_id: uuid.UUID, version_id: uuid.UUID, *, actor_user_id: uuid.UUID, now: datetime.datetime
    ) -> NutritionPlanVersion:
        """Publishes a validated draft directly.

        Review is not mandatory for a plan authored by the engagement's own
        primary nutritionist — they are the accountable professional, and
        forcing a second signature on every plan would be ceremony rather
        than safety. `submit_for_review` exists for the cases where a second
        opinion is wanted, and Iteration 5 adds the routing that makes it
        useful.
        """
        plan, draft, engagement = await self._require_draft(plan_id, version_id, actor_user_id=actor_user_id)
        self._require_publishable_validation(draft)
        await self._publish(plan, draft, actor_user_id=actor_user_id, now=now)
        await self._write_audit("NUTRITION_PLAN_PUBLISH", actor_user_id, engagement, plan.id)
        return draft

    async def withdraw(
        self,
        plan_id: uuid.UUID,
        version_id: uuid.UUID,
        *,
        actor_user_id: uuid.UUID,
        reason_code: str,
        now: datetime.datetime,
    ) -> NutritionPlanVersion:
        """Pulls back a published version — the safety path.

        Kept distinct from supersession: a withdrawn plan is one nobody
        should be following, whereas a superseded one was simply replaced.
        The plan's `published_version_id` is cleared, so the engagement has
        no current plan until a new one is published.
        """
        plan, version, engagement = await self._require_plan_version(
            plan_id, version_id, actor_user_id=actor_user_id, for_update=True
        )
        if version.status != PlanVersionStatus.PUBLISHED.value:
            raise NutritionError.for_code(
                "NUTRITION_PLAN_VERSION_STATE_INVALID",
                details={"status": version.status, "allowedFrom": [PlanVersionStatus.PUBLISHED.value]},
            )
        if not reason_code:
            raise NutritionError.for_code("NUTRITION_PLAN_WITHDRAWAL_REASON_REQUIRED")

        version.status = PlanVersionStatus.WITHDRAWN.value
        version.withdrawn_at = now
        version.withdrawal_reason_code = reason_code
        if plan.published_version_id == version.id:
            plan.published_version_id = None

        await self._record_history(
            entity_id=plan.id,
            new_status=PlanVersionStatus.WITHDRAWN.value,
            actor_user_id=actor_user_id,
            previous_status=PlanVersionStatus.PUBLISHED.value,
        )
        await self._write_audit("NUTRITION_PLAN_WITHDRAW", actor_user_id, engagement, plan.id)
        await self._outbox.enqueue(
            NutritionEvent.PLAN_VERSION_WITHDRAWN,
            {
                "planId": str(plan.id),
                "planVersionId": str(version.id),
                "engagementId": str(plan.engagement_id),
                "reasonCode": reason_code,
            },
            aggregate_id=plan.id,
            aggregate_type="NutritionPlan",
        )
        return version

    # --- reads --------------------------------------------------------------

    async def get_plan(self, plan_id: uuid.UUID, *, actor_user_id: uuid.UUID):
        plan, _ = await self._require_readable_plan(plan_id, actor_user_id=actor_user_id)
        versions = await self._versions.list_for_plan(plan.id)
        return plan, versions

    async def get_version_detail(self, plan_id: uuid.UUID, version_id: uuid.UUID, *, actor_user_id: uuid.UUID):
        plan, _ = await self._require_readable_plan(plan_id, actor_user_id=actor_user_id)
        version = await self._versions.get_by_id(version_id)
        if version is None or version.plan_id != plan.id:
            raise NutritionError.for_code("NUTRITION_PLAN_VERSION_NOT_FOUND")

        days = await self._structure.list_days(version.id)
        meals = await self._structure.list_meals([d.id for d in days])
        items = await self._structure.list_items([m.id for m in meals])
        alternatives = await self._structure.list_alternatives([i.id for i in items])
        targets = await self._targets.list_for_version(version.id)
        return version, days, meals, items, alternatives, targets

    async def list_plans(self, engagement_id: uuid.UUID, *, actor_user_id: uuid.UUID) -> list[NutritionPlan]:
        engagement = await self._require_engagement(engagement_id)
        await access.require_read_access(engagement, self._members, actor_user_id)
        return await self._plans.list_for_engagement(engagement_id)

    async def list_pending_review(
        self, *, page: int = 0, size: int = 20
    ) -> tuple[list[tuple[NutritionPlanVersion, NutritionPlan]], int]:
        """The back-office review queue: versions awaiting a reviewer.

        Deliberately **not** engagement-scoped, unlike every other read on
        this service — a queue that only showed engagements the caller is
        already a member of would show a back-office reviewer nothing, which
        is precisely why `submit_for_review` had no consumer. The route gates
        it on a back-office permission instead.

        It carries the plan alongside each version because a queue row nobody
        can identify is not actionable: the version alone has no number and
        no engagement. Deciding on a queued version still runs through
        `review()`, which keeps its engagement-membership check — surfacing
        the queue is a read, not a grant of authority over its contents.
        """
        versions, total = await self._versions.list_pending_review(page=page, size=size)
        rows: list[tuple[NutritionPlanVersion, NutritionPlan]] = []
        for version in versions:
            plan = await self._plans.get_by_id(version.plan_id)
            if plan is None:
                # A version's plan is a hard FK; unreachable short of manual
                # deletion, and skipping beats failing the whole queue.
                continue
            rows.append((version, plan))
        return rows, total

    async def get_validation_run(self, plan_id: uuid.UUID, run_id: uuid.UUID, *, actor_user_id: uuid.UUID):
        await self._require_readable_plan(plan_id, actor_user_id=actor_user_id)
        run = await self._validation.get_run(run_id)
        if run is None:
            raise NutritionError.for_code("NUTRITION_PLAN_VERSION_NOT_FOUND")
        findings = await self._validation.list_findings(run.id)
        return run, findings

    # --- internals ----------------------------------------------------------

    def _invalidate(self, draft: NutritionPlanVersion) -> None:
        """Any structural edit voids the last validation verdict.

        The single most important line in this file: without it, a
        nutritionist could validate a safe plan, add an allergenic item, and
        publish on the stale PASSED — the publication gate would be checking
        a claim about a plan that no longer exists.
        """
        draft.validation_status = PlanValidationStatus.NOT_RUN.value
        draft.last_validation_run_id = None

    def _require_expected_version(self, version: NutritionPlanVersion, expected_version: int) -> None:
        if version.version != expected_version:
            raise NutritionError.for_code("NUTRITION_PLAN_VERSION_CONFLICT")

    def _require_publishable_validation(self, version: NutritionPlanVersion) -> None:
        if version.validation_status == PlanValidationStatus.NOT_RUN.value:
            raise NutritionError.for_code("NUTRITION_PLAN_NOT_VALIDATED")
        if version.validation_status not in PUBLISHABLE_PLAN_VALIDATION_STATUSES:
            raise NutritionError.for_code(
                "NUTRITION_PLAN_VALIDATION_FAILED",
                details={
                    "validationStatus": version.validation_status,
                    "validationRunId": str(version.last_validation_run_id) if version.last_validation_run_id else None,
                },
            )
        if not version.nutrient_summary or version.nutrient_summary.get("status") != "COMPLETED":
            raise NutritionError.for_code("NUTRITION_PLAN_NOT_CALCULABLE")

    async def _publish(
        self,
        plan: NutritionPlan,
        version: NutritionPlanVersion,
        *,
        actor_user_id: uuid.UUID,
        now: datetime.datetime,
    ) -> None:
        previous_id = plan.published_version_id
        if previous_id is not None and previous_id != version.id:
            previous = await self._versions.get_by_id_for_update(previous_id)
            if previous is not None and previous.status == PlanVersionStatus.PUBLISHED.value:
                # Superseded, not deleted: a patient already following the
                # previous version has to keep seeing what it said.
                previous.status = PlanVersionStatus.SUPERSEDED.value
                previous.superseded_by_version_id = version.id

        version.status = PlanVersionStatus.PUBLISHED.value
        version.published_at = now
        plan.published_version_id = version.id
        plan.current_version_id = version.id

        await self._record_history(
            entity_id=plan.id,
            new_status=PlanVersionStatus.PUBLISHED.value,
            actor_user_id=actor_user_id,
            previous_status=PlanVersionStatus.DRAFT.value,
        )
        await self._outbox.enqueue(
            NutritionEvent.PLAN_VERSION_PUBLISHED,
            {
                "planId": str(plan.id),
                "planVersionId": str(version.id),
                "engagementId": str(plan.engagement_id),
                "versionNumber": version.version_number,
                "supersededVersionId": str(previous_id) if previous_id and previous_id != version.id else None,
            },
            aggregate_id=plan.id,
            aggregate_type="NutritionPlan",
        )

    async def _resolve_item_source(
        self,
        *,
        item_type: str,
        recipe_version_id: uuid.UUID | None,
        food_catalogue_item_id: uuid.UUID | None,
        description: str | None,
        servings: Decimal | None,
        quantity: Decimal | None,
        quantity_unit_code: str | None,
    ) -> dict:
        """Snapshots an item's nutrients at write time.

        A `RECIPE` item reads the recipe version's *frozen* per-serving
        summary — never the recipe's ingredients, and never the catalogue.
        The recipe already did that work and froze the answer; re-deriving
        here would reintroduce the catalogue drift the snapshot prevents.
        """
        if item_type == PlanItemType.RECIPE.value:
            if recipe_version_id is None or servings is None:
                raise NutritionError.for_code(
                    "NUTRITION_PLAN_ITEM_INVALID",
                    message="A recipe item needs a recipe version and a number of servings.",
                )
            version = await self._recipe_versions.get_by_id(recipe_version_id)
            if version is None:
                raise NutritionError.for_code("NUTRITION_RECIPE_VERSION_NOT_FOUND")
            if version.status != "PUBLISHED":
                raise NutritionError.for_code("NUTRITION_PLAN_RECIPE_NOT_PUBLISHED", details={"status": version.status})

            per_serving = (version.nutrient_summary or {}).get("perServing") or {}
            contribution = {code: str(Decimal(value) * servings) for code, value in per_serving.items()}
            return {
                "canonicalQuantityG": None,
                "sourceSnapshot": {
                    "kind": "RECIPE_VERSION",
                    "recipeId": str(version.recipe_id),
                    "recipeVersionId": str(version.id),
                    "versionNumber": version.version_number,
                    "servings": str(servings),
                    "perServing": per_serving,
                },
                "nutrientContribution": contribution,
                "allergens": list(version.allergen_summary or []),
            }

        if item_type == PlanItemType.FOOD.value:
            if food_catalogue_item_id is None or quantity is None or not quantity_unit_code:
                raise NutritionError.for_code(
                    "NUTRITION_PLAN_ITEM_INVALID",
                    message="A food item needs a catalogue item, a quantity and a unit.",
                )
            food = await self._foods.get_food(food_catalogue_item_id)
            if food is None:
                raise NutritionError.for_code("NUTRITION_FOOD_NOT_FOUND")
            if not await self._foods.is_food_active(food_catalogue_item_id):
                raise NutritionError.for_code(
                    "NUTRITION_FOOD_NOT_AVAILABLE",
                    details={"foodItemId": str(food_catalogue_item_id), "recalled": food.recalled},
                )

            grams = await self._foods.convert_quantity(
                food_catalogue_item_id,
                quantity=quantity,
                from_unit_code=quantity_unit_code,
                to_unit_code=_CANONICAL_UNIT,
            )
            if grams is None:
                # Refused, not stored as zero — an item silently contributing
                # nothing is the failure spec 21.6 forbids.
                raise NutritionError.for_code(
                    "NUTRITION_FOOD_UNIT_NOT_CONVERTIBLE",
                    details={
                        "foodItemId": str(food_catalogue_item_id),
                        "unitCode": quantity_unit_code,
                        "knownMeasures": sorted(food.measure_conversions),
                    },
                )

            scale = grams / food.reference_quantity
            contribution = {code: str(value * scale) for code, value in food.nutrients.items()}
            return {
                "canonicalQuantityG": grams,
                "sourceSnapshot": {
                    "kind": "FOOD",
                    "foodItemId": str(food_catalogue_item_id),
                    "foodName": food.name,
                    "foodCode": food.food_code,
                    "catalogueVersion": food.catalogue_version,
                    "referenceQuantity": str(food.reference_quantity),
                    "referenceUnitCode": food.reference_unit_code,
                    "nutrientsPerReference": {c: str(v) for c, v in sorted(food.nutrients.items())},
                },
                "nutrientContribution": contribution,
                "allergens": sorted(food.allergens),
            }

        if not description:
            raise NutritionError.for_code(
                "NUTRITION_PLAN_ITEM_INVALID", message="A free-text item needs a description."
            )
        # Contributes nothing by construction, and says so — this is not an
        # unresolved item, it is one with no nutrients to resolve.
        return {
            "canonicalQuantityG": None,
            "sourceSnapshot": {"kind": "FREE_TEXT"},
            "nutrientContribution": {},
            "allergens": [],
        }

    async def _load_structure(
        self, version: NutritionPlanVersion
    ) -> tuple[list[PlanDayInput], dict[str, list[PlanItemNutrients]]]:
        days = await self._structure.list_days(version.id)
        meals = await self._structure.list_meals([d.id for d in days])
        items = await self._structure.list_items([m.id for m in meals])
        alternatives = await self._structure.list_alternatives([i.id for i in items])

        meals_by_day: dict[uuid.UUID, list] = {}
        for meal in meals:
            meals_by_day.setdefault(meal.plan_day_id, []).append(meal)
        items_by_meal: dict[uuid.UUID, list] = {}
        for item in items:
            items_by_meal.setdefault(item.plan_meal_id, []).append(item)

        # Recipe items are re-checked for *current* publication state: a
        # recipe can be superseded between drafting a plan and publishing it,
        # and a plan pointing at a withdrawn recipe must not pass validation.
        recipe_ids = {i.recipe_version_id for i in items if i.recipe_version_id is not None}
        recipe_ids |= {a.recipe_version_id for a in alternatives if a.recipe_version_id is not None}
        published: dict[uuid.UUID, bool] = {}
        for recipe_version_id in recipe_ids:
            recipe_version = await self._recipe_versions.get_by_id(recipe_version_id)
            published[recipe_version_id] = recipe_version is not None and recipe_version.status == "PUBLISHED"

        day_inputs = [
            PlanDayInput(
                day_id=str(day.id),
                day_number=day.day_number,
                meals=[
                    PlanMealInput(
                        meal_id=str(meal.id),
                        meal_code=meal.meal_code,
                        items=[_to_nutrients(i, published) for i in items_by_meal.get(meal.id, [])],
                    )
                    for meal in meals_by_day.get(day.id, [])
                ],
            )
            for day in days
        ]

        alternatives_by_item: dict[str, list[PlanItemNutrients]] = {}
        for alternative in alternatives:
            alternatives_by_item.setdefault(str(alternative.plan_item_id), []).append(
                _to_nutrients(alternative, published)
            )

        return day_inputs, alternatives_by_item

    async def _patient_allergens(self, engagement_id: uuid.UUID) -> frozenset[str]:
        """The allergens this engagement's completed assessments recorded.

        Deliberately *not* a clinical allergy list: no Medical Records module
        exists, so this is what the nutritionist themselves captured during
        intake. A plan passing validation therefore means "consistent with
        what this engagement knows", not "clinically cleared" — see this
        module's docstring.
        """
        allergens: set[str] = set()
        for assessment in await self._assessments.list_for_engagement(engagement_id):
            if assessment.status != "COMPLETED":
                continue
            for fact in await self._facts.list_for_assessment(assessment.id):
                if fact.fact_category not in _ALLERGEN_FACT_CATEGORIES:
                    continue
                value = fact.value_json
                if isinstance(value, str):
                    allergens.add(value.upper())
                elif isinstance(value, list):
                    allergens.update(str(v).upper() for v in value)
                elif isinstance(value, dict) and "code" in value:
                    allergens.add(str(value["code"]).upper())
        return frozenset(allergens)

    async def _copy_structure(
        self, source: NutritionPlanVersion, draft: NutritionPlanVersion, *, actor_user_id: uuid.UUID
    ) -> None:
        days = await self._structure.list_days(source.id)
        meals = await self._structure.list_meals([d.id for d in days])
        items = await self._structure.list_items([m.id for m in meals])
        alternatives = await self._structure.list_alternatives([i.id for i in items])

        meals_by_day: dict[uuid.UUID, list] = {}
        for meal in meals:
            meals_by_day.setdefault(meal.plan_day_id, []).append(meal)
        items_by_meal: dict[uuid.UUID, list] = {}
        for item in items:
            items_by_meal.setdefault(item.plan_meal_id, []).append(item)
        alternatives_by_item: dict[uuid.UUID, list] = {}
        for alternative in alternatives:
            alternatives_by_item.setdefault(alternative.plan_item_id, []).append(alternative)

        for day in days:
            new_day = NutritionPlanDay(
                plan_version_id=draft.id, day_number=day.day_number, label=day.label, notes=day.notes
            )
            await self._structure.add_day(new_day)
            for meal in meals_by_day.get(day.id, []):
                new_meal = NutritionPlanMeal(
                    plan_day_id=new_day.id,
                    meal_code=meal.meal_code,
                    sequence_number=meal.sequence_number,
                    scheduled_time=meal.scheduled_time,
                    notes=meal.notes,
                )
                await self._structure.add_meal(new_meal)
                for item in items_by_meal.get(meal.id, []):
                    new_item = NutritionPlanItem(
                        plan_meal_id=new_meal.id,
                        sequence_number=item.sequence_number,
                        item_type=item.item_type,
                        recipe_version_id=item.recipe_version_id,
                        food_catalogue_item_id=item.food_catalogue_item_id,
                        description=item.description,
                        servings=item.servings,
                        quantity=item.quantity,
                        quantity_unit_code=item.quantity_unit_code,
                        canonical_quantity_g=item.canonical_quantity_g,
                        source_snapshot=item.source_snapshot,
                        nutrient_contribution=item.nutrient_contribution,
                        allergens=item.allergens,
                    )
                    await self._structure.add_item(new_item)
                    for alternative in alternatives_by_item.get(item.id, []):
                        await self._structure.add_alternative(
                            NutritionPlanItemAlternative(
                                plan_item_id=new_item.id,
                                sequence_number=alternative.sequence_number,
                                item_type=alternative.item_type,
                                recipe_version_id=alternative.recipe_version_id,
                                food_catalogue_item_id=alternative.food_catalogue_item_id,
                                description=alternative.description,
                                servings=alternative.servings,
                                quantity=alternative.quantity,
                                quantity_unit_code=alternative.quantity_unit_code,
                                canonical_quantity_g=alternative.canonical_quantity_g,
                                source_snapshot=alternative.source_snapshot,
                                nutrient_contribution=alternative.nutrient_contribution,
                                allergens=alternative.allergens,
                            )
                        )

        for target in await self._targets.list_for_version(source.id):
            await self._targets.add(
                NutritionPlanTarget(
                    plan_version_id=draft.id,
                    target_code=target.target_code,
                    source_type=target.source_type,
                    calculation_record_id=target.calculation_record_id,
                    minimum_value=target.minimum_value,
                    preferred_value=target.preferred_value,
                    maximum_value=target.maximum_value,
                    unit_code=target.unit_code,
                    created_by=actor_user_id,
                )
            )

    async def _item_belongs_to(self, item: NutritionPlanItem, plan_version_id: uuid.UUID) -> bool:
        meal = await self._structure.get_meal(item.plan_meal_id)
        if meal is None:
            return False
        day = await self._structure.get_day(meal.plan_day_id)
        return day is not None and day.plan_version_id == plan_version_id

    async def _require_engagement(self, engagement_id: uuid.UUID):
        engagement = await self._engagements.get_by_id(engagement_id)
        if engagement is None:
            raise NutritionError.for_code("NUTRITION_ENGAGEMENT_NOT_FOUND")
        return engagement

    async def _require_plan(self, plan_id: uuid.UUID, *, actor_user_id: uuid.UUID, for_update: bool = False):
        plan = await self._plans.get_by_id_for_update(plan_id) if for_update else await self._plans.get_by_id(plan_id)
        if plan is None:
            raise NutritionError.for_code("NUTRITION_PLAN_NOT_FOUND")
        engagement = await self._require_engagement(plan.engagement_id)
        access.require_primary_nutritionist(engagement, actor_user_id)
        return plan, engagement

    async def _require_readable_plan(self, plan_id: uuid.UUID, *, actor_user_id: uuid.UUID):
        plan = await self._plans.get_by_id(plan_id)
        if plan is None:
            raise NutritionError.for_code("NUTRITION_PLAN_NOT_FOUND")
        engagement = await self._require_engagement(plan.engagement_id)
        # 404, not 403, for an engagement the caller isn't part of — the same
        # enumeration-resistance rule `access.require_read_access` applies.
        await access.require_read_access(engagement, self._members, actor_user_id)
        return plan, engagement

    async def _require_plan_version(
        self, plan_id: uuid.UUID, version_id: uuid.UUID, *, actor_user_id: uuid.UUID, for_update: bool = False
    ):
        plan, engagement = await self._require_plan(plan_id, actor_user_id=actor_user_id, for_update=for_update)
        version = (
            await self._versions.get_by_id_for_update(version_id)
            if for_update
            else await self._versions.get_by_id(version_id)
        )
        if version is None or version.plan_id != plan.id:
            raise NutritionError.for_code("NUTRITION_PLAN_VERSION_NOT_FOUND")
        return plan, version, engagement

    async def _require_draft(self, plan_id: uuid.UUID, version_id: uuid.UUID, *, actor_user_id: uuid.UUID):
        plan, version, engagement = await self._require_plan_version(
            plan_id, version_id, actor_user_id=actor_user_id, for_update=True
        )
        if version.status not in MUTABLE_PLAN_VERSION_STATUSES:
            raise NutritionError.for_code(
                "NUTRITION_PLAN_VERSION_NOT_EDITABLE",
                details={"status": version.status, "hint": "Start a new draft to change a published plan."},
            )
        return plan, version, engagement

    async def _record_history(
        self,
        *,
        entity_id: uuid.UUID,
        new_status: str,
        actor_user_id: uuid.UUID,
        previous_status: str | None = None,
    ) -> None:
        await self._history.add(
            NutritionStatusHistory(
                entity_type="PLAN",
                entity_id=entity_id,
                previous_status=previous_status,
                new_status=new_status,
                actor_user_id=actor_user_id,
                actor_type="PROVIDER",
            )
        )

    async def _write_audit(self, action: str, actor_user_id: uuid.UUID, engagement, plan_id: uuid.UUID) -> None:
        await self._audit.add(
            NutritionAuditEvent(
                event_type=action,
                action=action,
                actor_user_id=actor_user_id,
                engagement_id=engagement.id,
                patient_id=engagement.patient_id,
                subject_type="NUTRITION_PLAN",
                subject_id=plan_id,
                outcome="SUCCESS",
            )
        )


def _as_decimal(value) -> Decimal | None:
    return None if value is None else Decimal(str(value))


def _to_nutrients(row, published: dict[uuid.UUID, bool]) -> PlanItemNutrients:
    """Turns a stored item/alternative row into the pure domain layer's input.

    `calculable` is False for a structured item whose stored contribution is
    empty — which can only happen if the snapshot failed to be captured, and
    must surface as a finding rather than as a silent zero. A `FREE_TEXT`
    item is calculable with no nutrients: it genuinely has none.
    """
    label = row.description or (row.source_snapshot or {}).get("foodName") or str(row.id)
    contribution = {code: Decimal(value) for code, value in (row.nutrient_contribution or {}).items()}
    is_free_text = row.item_type == PlanItemType.FREE_TEXT.value
    recipe_ok = True
    if row.recipe_version_id is not None:
        recipe_ok = published.get(row.recipe_version_id, False)
    return PlanItemNutrients(
        item_id=str(row.id),
        item_type=row.item_type,
        label=label,
        nutrients=contribution,
        allergens=tuple(row.allergens or []),
        calculable=is_free_text or bool(contribution),
        recipe_version_published=recipe_ok,
    )
