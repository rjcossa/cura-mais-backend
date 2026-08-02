"""SQLAlchemy implementations of the Nutrition module's repository
protocols (`app.modules.nutrition.domain.repositories`). Same conventions
as every other module: no `relationship()` graph, explicit `select()`,
`flush()` (never `commit()` — the request boundary in
`app.core.database.get_db` owns the single commit).
"""

from __future__ import annotations

import datetime
import uuid

from sqlalchemy import and_, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.nutrition.domain.enums import TERMINAL_ENGAGEMENT_STATUSES, EngagementStatus
from app.modules.nutrition.domain.models import (
    NutritionAssessment,
    NutritionAssessmentFact,
    NutritionAuditEvent,
    NutritionCalculationRecord,
    NutritionEngagement,
    NutritionEngagementMember,
    NutritionEventOutbox,
    NutritionGoal,
    NutritionMeasurement,
    NutritionPlan,
    NutritionPlanDay,
    NutritionPlanItem,
    NutritionPlanItemAlternative,
    NutritionPlanMeal,
    NutritionPlanTarget,
    NutritionPlanValidationFinding,
    NutritionPlanValidationRun,
    NutritionPlanVersion,
    NutritionRecipeIngredient,
    NutritionRecipeTemplate,
    NutritionRecipeVersion,
    NutritionStatusHistory,
)
from app.modules.nutrition.infrastructure import numbering

_OPEN_ENGAGEMENT_STATUSES = tuple(s.value for s in EngagementStatus if s not in TERMINAL_ENGAGEMENT_STATUSES)


class SqlAlchemyNutritionEngagementRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, engagement: NutritionEngagement) -> None:
        self._session.add(engagement)
        await self._session.flush()

    async def get_by_id(self, engagement_id: uuid.UUID) -> NutritionEngagement | None:
        stmt = select(NutritionEngagement).where(NutritionEngagement.id == engagement_id)
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_by_id_for_update(self, engagement_id: uuid.UUID) -> NutritionEngagement | None:
        stmt = select(NutritionEngagement).where(NutritionEngagement.id == engagement_id).with_for_update()
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def next_number(self, *, now: datetime.datetime) -> str:
        return await numbering.next_engagement_number(self._session, now=now)

    async def has_open_engagement(
        self,
        *,
        patient_id: uuid.UUID,
        dependant_id: uuid.UUID | None,
        primary_nutritionist_provider_id: uuid.UUID,
        programme_code: str | None,
        purpose_code: str,
    ) -> bool:
        conditions = [
            NutritionEngagement.patient_id == patient_id,
            NutritionEngagement.primary_nutritionist_provider_id == primary_nutritionist_provider_id,
            NutritionEngagement.purpose_code == purpose_code,
            NutritionEngagement.status.in_(_OPEN_ENGAGEMENT_STATUSES),
        ]
        conditions.append(
            NutritionEngagement.dependant_id == dependant_id
            if dependant_id is not None
            else NutritionEngagement.dependant_id.is_(None)
        )
        conditions.append(
            NutritionEngagement.programme_code == programme_code
            if programme_code is not None
            else NutritionEngagement.programme_code.is_(None)
        )
        stmt = select(func.count()).select_from(NutritionEngagement).where(and_(*conditions))
        return (await self._session.execute(stmt)).scalar_one() > 0

    async def search(
        self,
        *,
        patient_id: uuid.UUID | None = None,
        primary_nutritionist_provider_id: uuid.UUID | None = None,
        status: str | None = None,
        engagement_type: str | None = None,
        page: int = 0,
        size: int = 20,
    ) -> tuple[list[NutritionEngagement], int]:
        conditions = []
        if patient_id is not None:
            conditions.append(NutritionEngagement.patient_id == patient_id)
        if primary_nutritionist_provider_id is not None:
            conditions.append(NutritionEngagement.primary_nutritionist_provider_id == primary_nutritionist_provider_id)
        if status is not None:
            conditions.append(NutritionEngagement.status == status)
        if engagement_type is not None:
            conditions.append(NutritionEngagement.engagement_type == engagement_type)

        count_stmt = select(func.count()).select_from(NutritionEngagement)
        list_stmt = (
            select(NutritionEngagement).order_by(NutritionEngagement.updated_at.desc()).offset(page * size).limit(size)
        )
        for cond in conditions:
            count_stmt = count_stmt.where(cond)
            list_stmt = list_stmt.where(cond)

        total = (await self._session.execute(count_stmt)).scalar_one()
        rows = list((await self._session.execute(list_stmt)).scalars().all())
        return rows, total


class SqlAlchemyNutritionEngagementMemberRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, member: NutritionEngagementMember) -> None:
        self._session.add(member)
        await self._session.flush()

    async def get_by_id(self, member_id: uuid.UUID) -> NutritionEngagementMember | None:
        stmt = select(NutritionEngagementMember).where(NutritionEngagementMember.id == member_id)
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def list_for_engagement(self, engagement_id: uuid.UUID) -> list[NutritionEngagementMember]:
        stmt = (
            select(NutritionEngagementMember)
            .where(NutritionEngagementMember.engagement_id == engagement_id)
            .order_by(NutritionEngagementMember.created_at)
        )
        return list((await self._session.execute(stmt)).scalars().all())

    async def get_active_member_for_user(
        self, engagement_id: uuid.UUID, user_id: uuid.UUID
    ) -> NutritionEngagementMember | None:
        stmt = select(NutritionEngagementMember).where(
            NutritionEngagementMember.engagement_id == engagement_id,
            NutritionEngagementMember.user_id == user_id,
            NutritionEngagementMember.status == "ACTIVE",
        )
        return (await self._session.execute(stmt)).scalars().first()

    async def list_active_engagement_ids_for_provider_user(self, user_id: uuid.UUID) -> list[uuid.UUID]:
        stmt = select(NutritionEngagementMember.engagement_id).where(
            NutritionEngagementMember.user_id == user_id,
            NutritionEngagementMember.status == "ACTIVE",
        )
        return list((await self._session.execute(stmt)).scalars().all())


class SqlAlchemyNutritionStatusHistoryRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, entry: NutritionStatusHistory) -> None:
        self._session.add(entry)
        await self._session.flush()


class SqlAlchemyNutritionAssessmentRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, assessment: NutritionAssessment) -> None:
        self._session.add(assessment)
        await self._session.flush()

    async def get_by_id(self, assessment_id: uuid.UUID) -> NutritionAssessment | None:
        stmt = select(NutritionAssessment).where(NutritionAssessment.id == assessment_id)
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_by_id_for_update(self, assessment_id: uuid.UUID) -> NutritionAssessment | None:
        stmt = select(NutritionAssessment).where(NutritionAssessment.id == assessment_id).with_for_update()
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def next_number(self, *, now: datetime.datetime) -> str:
        return await numbering.next_assessment_number(self._session, now=now)

    async def list_for_engagement(self, engagement_id: uuid.UUID) -> list[NutritionAssessment]:
        stmt = (
            select(NutritionAssessment)
            .where(NutritionAssessment.engagement_id == engagement_id)
            .order_by(NutritionAssessment.assessment_date.desc())
        )
        return list((await self._session.execute(stmt)).scalars().all())


class SqlAlchemyNutritionAssessmentFactRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def upsert(self, fact: NutritionAssessmentFact) -> NutritionAssessmentFact:
        """Upserts by the natural key `(assessment_id, fact_category,
        fact_code)`, matching the DB's own `ux_nutrition_assessment_fact`
        unique constraint — draft facts are mutated in place (spec 23.5's
        immutability guarantee only applies once the *assessment* is
        `COMPLETED`, enforced by a DB trigger, not per-fact versioning).
        """
        stmt = (
            pg_insert(NutritionAssessmentFact)
            .values(
                # `fact.id` is always `None` here (the service never sets
                # it) — passing it through as an explicit `None` would
                # insert a literal NULL rather than letting the column's
                # `gen_random_uuid()` server_default apply, since defaults
                # only fire when a column is *omitted* from the INSERT,
                # not when given an explicit NULL. On conflict, this value
                # is discarded anyway (`id` isn't in `set_` below).
                id=fact.id or uuid.uuid4(),
                assessment_id=fact.assessment_id,
                fact_category=fact.fact_category,
                fact_code=fact.fact_code,
                value_type=fact.value_type,
                value_json=fact.value_json,
                unit_code=fact.unit_code,
                source_type=fact.source_type,
                source_reference=fact.source_reference,
                verification_status=fact.verification_status,
                safety_critical=fact.safety_critical,
                recorded_by=fact.recorded_by,
            )
            .on_conflict_do_update(
                index_elements=["assessment_id", "fact_category", "fact_code"],
                set_={
                    "value_type": fact.value_type,
                    "value_json": fact.value_json,
                    "unit_code": fact.unit_code,
                    "source_type": fact.source_type,
                    "source_reference": fact.source_reference,
                    "verification_status": fact.verification_status,
                    "safety_critical": fact.safety_critical,
                    "recorded_by": fact.recorded_by,
                    "recorded_at": func.now(),
                    "updated_at": func.now(),
                },
            )
            .returning(NutritionAssessmentFact)
        )
        result = (await self._session.execute(stmt)).scalar_one()
        await self._session.flush()
        return result

    async def get(self, assessment_id: uuid.UUID, fact_category: str, fact_code: str) -> NutritionAssessmentFact | None:
        stmt = select(NutritionAssessmentFact).where(
            NutritionAssessmentFact.assessment_id == assessment_id,
            NutritionAssessmentFact.fact_category == fact_category,
            NutritionAssessmentFact.fact_code == fact_code,
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def list_for_assessment(self, assessment_id: uuid.UUID) -> list[NutritionAssessmentFact]:
        stmt = (
            select(NutritionAssessmentFact)
            .where(NutritionAssessmentFact.assessment_id == assessment_id)
            .order_by(NutritionAssessmentFact.fact_category, NutritionAssessmentFact.fact_code)
        )
        return list((await self._session.execute(stmt)).scalars().all())


class SqlAlchemyNutritionGoalRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, goal: NutritionGoal) -> None:
        self._session.add(goal)
        await self._session.flush()

    async def get_by_id(self, goal_id: uuid.UUID) -> NutritionGoal | None:
        stmt = select(NutritionGoal).where(NutritionGoal.id == goal_id)
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_by_id_for_update(self, goal_id: uuid.UUID) -> NutritionGoal | None:
        stmt = select(NutritionGoal).where(NutritionGoal.id == goal_id).with_for_update()
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def list_for_engagement(self, engagement_id: uuid.UUID, *, status: str | None = None) -> list[NutritionGoal]:
        stmt = select(NutritionGoal).where(NutritionGoal.engagement_id == engagement_id)
        if status is not None:
            stmt = stmt.where(NutritionGoal.status == status)
        stmt = stmt.order_by(NutritionGoal.priority, NutritionGoal.created_at)
        return list((await self._session.execute(stmt)).scalars().all())


class SqlAlchemyNutritionMeasurementRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, measurement: NutritionMeasurement) -> None:
        self._session.add(measurement)
        await self._session.flush()

    async def get_by_id(self, measurement_id: uuid.UUID) -> NutritionMeasurement | None:
        stmt = select(NutritionMeasurement).where(NutritionMeasurement.id == measurement_id)
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def list_for_engagement(
        self,
        engagement_id: uuid.UUID,
        *,
        measurement_type: str | None = None,
        date_from: datetime.datetime | None = None,
        date_to: datetime.datetime | None = None,
        source_type: str | None = None,
    ) -> list[NutritionMeasurement]:
        stmt = select(NutritionMeasurement).where(NutritionMeasurement.engagement_id == engagement_id)
        if measurement_type is not None:
            stmt = stmt.where(NutritionMeasurement.measurement_type == measurement_type)
        if date_from is not None:
            stmt = stmt.where(NutritionMeasurement.measured_at >= date_from)
        if date_to is not None:
            stmt = stmt.where(NutritionMeasurement.measured_at <= date_to)
        if source_type is not None:
            stmt = stmt.where(NutritionMeasurement.source_type == source_type)
        stmt = stmt.order_by(NutritionMeasurement.measured_at.desc())
        return list((await self._session.execute(stmt)).scalars().all())


class SqlAlchemyNutritionAuditRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, entry: NutritionAuditEvent) -> None:
        self._session.add(entry)
        await self._session.flush()


class SqlAlchemyOutboxRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def enqueue(
        self,
        event_type: str,
        payload: dict,
        *,
        aggregate_id: uuid.UUID | None = None,
        aggregate_type: str = "NutritionEngagement",
    ) -> None:
        self._session.add(
            NutritionEventOutbox(
                event_type=event_type, aggregate_type=aggregate_type, aggregate_id=aggregate_id, payload=payload
            )
        )
        await self._session.flush()


class SqlAlchemyNutritionCalculationRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, record: NutritionCalculationRecord) -> None:
        self._session.add(record)
        await self._session.flush()

    async def get_by_id(self, calculation_id: uuid.UUID) -> NutritionCalculationRecord | None:
        stmt = select(NutritionCalculationRecord).where(NutritionCalculationRecord.id == calculation_id)
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_by_id_for_update(self, calculation_id: uuid.UUID) -> NutritionCalculationRecord | None:
        stmt = (
            select(NutritionCalculationRecord).where(NutritionCalculationRecord.id == calculation_id).with_for_update()
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def list_for_engagement(
        self, engagement_id: uuid.UUID, *, calculation_type: str | None = None
    ) -> list[NutritionCalculationRecord]:
        stmt = select(NutritionCalculationRecord).where(NutritionCalculationRecord.engagement_id == engagement_id)
        if calculation_type is not None:
            stmt = stmt.where(NutritionCalculationRecord.calculation_type == calculation_type)
        stmt = stmt.order_by(NutritionCalculationRecord.calculated_at.desc())
        return list((await self._session.execute(stmt)).scalars().all())

    async def get_latest(self, engagement_id: uuid.UUID, *, calculation_type: str) -> NutritionCalculationRecord | None:
        """Most recent usable result of a type for an engagement.

        Excludes `SUPERSEDED`/`FAILED`/`NOT_CALCULABLE` because this is what
        chained calculations consume as an input (TDEE needs a BMR, energy
        target needs a TDEE) — feeding a failed or superseded number into the
        next step is how a bad result would silently propagate. A `REJECTED`
        review is excluded for the same reason; an `OVERRIDDEN` one is not,
        since the override *is* the professional's answer.
        """
        stmt = (
            select(NutritionCalculationRecord)
            .where(
                NutritionCalculationRecord.engagement_id == engagement_id,
                NutritionCalculationRecord.calculation_type == calculation_type,
                NutritionCalculationRecord.calculation_status == "COMPLETED",
                NutritionCalculationRecord.review_status != "REJECTED",
            )
            .order_by(NutritionCalculationRecord.calculated_at.desc())
        )
        return (await self._session.execute(stmt)).scalars().first()

    async def supersede_open_of_type(
        self, engagement_id: uuid.UUID, *, calculation_type: str, except_id: uuid.UUID
    ) -> int:
        """Marks every earlier record of the same type `SUPERSEDED`.

        Keeps "the latest calculation of this type" unambiguous without a
        partial unique index, and preserves the full history rather than
        overwriting: the superseding record points back through
        `supersedes_calculation_id`, so an auditor can walk the chain.
        """
        stmt = select(NutritionCalculationRecord).where(
            NutritionCalculationRecord.engagement_id == engagement_id,
            NutritionCalculationRecord.calculation_type == calculation_type,
            NutritionCalculationRecord.id != except_id,
            NutritionCalculationRecord.calculation_status != "SUPERSEDED",
        )
        rows = list((await self._session.execute(stmt)).scalars().all())
        for row in rows:
            row.calculation_status = "SUPERSEDED"
        await self._session.flush()
        return len(rows)


class SqlAlchemyNutritionRecipeRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, recipe: NutritionRecipeTemplate) -> None:
        self._session.add(recipe)
        await self._session.flush()

    async def get_by_id(self, recipe_id: uuid.UUID) -> NutritionRecipeTemplate | None:
        stmt = select(NutritionRecipeTemplate).where(NutritionRecipeTemplate.id == recipe_id)
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_by_id_for_update(self, recipe_id: uuid.UUID) -> NutritionRecipeTemplate | None:
        stmt = select(NutritionRecipeTemplate).where(NutritionRecipeTemplate.id == recipe_id).with_for_update()
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def next_number(self, *, now: datetime.datetime) -> str:
        return await numbering.next_recipe_number(self._session, now=now)

    async def search(
        self,
        *,
        owner_provider_id: uuid.UUID | None = None,
        status: str | None = None,
        visibility_scope: str | None = None,
        published_only: bool = False,
        page: int = 0,
        size: int = 20,
    ) -> tuple[list[NutritionRecipeTemplate], int]:
        conditions = []
        if owner_provider_id is not None:
            conditions.append(NutritionRecipeTemplate.owner_provider_id == owner_provider_id)
        if status is not None:
            conditions.append(NutritionRecipeTemplate.status == status)
        if visibility_scope is not None:
            conditions.append(NutritionRecipeTemplate.visibility_scope == visibility_scope)
        if published_only:
            conditions.append(NutritionRecipeTemplate.published_version_id.isnot(None))

        count_stmt = select(func.count()).select_from(NutritionRecipeTemplate)
        list_stmt = (
            select(NutritionRecipeTemplate)
            .order_by(NutritionRecipeTemplate.created_at.desc())
            .offset(page * size)
            .limit(size)
        )
        for condition in conditions:
            count_stmt = count_stmt.where(condition)
            list_stmt = list_stmt.where(condition)

        total = (await self._session.execute(count_stmt)).scalar_one()
        rows = list((await self._session.execute(list_stmt)).scalars().all())
        return rows, total


class SqlAlchemyNutritionRecipeVersionRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, version: NutritionRecipeVersion) -> None:
        self._session.add(version)
        await self._session.flush()

    async def get_by_id(self, version_id: uuid.UUID) -> NutritionRecipeVersion | None:
        stmt = select(NutritionRecipeVersion).where(NutritionRecipeVersion.id == version_id)
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_by_id_for_update(self, version_id: uuid.UUID) -> NutritionRecipeVersion | None:
        stmt = select(NutritionRecipeVersion).where(NutritionRecipeVersion.id == version_id).with_for_update()
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def list_for_recipe(self, recipe_id: uuid.UUID) -> list[NutritionRecipeVersion]:
        stmt = (
            select(NutritionRecipeVersion)
            .where(NutritionRecipeVersion.recipe_id == recipe_id)
            .order_by(NutritionRecipeVersion.version_number.desc())
        )
        return list((await self._session.execute(stmt)).scalars().all())

    async def get_open_draft(self, recipe_id: uuid.UUID) -> NutritionRecipeVersion | None:
        """The one mutable version, if any. Backed by the partial unique
        index `ux_nutrition_recipe_open_draft`, so this can never return
        the second of two.
        """
        stmt = select(NutritionRecipeVersion).where(
            NutritionRecipeVersion.recipe_id == recipe_id,
            NutritionRecipeVersion.status.in_(["DRAFT", "PENDING_MODERATION"]),
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def next_version_number(self, recipe_id: uuid.UUID) -> int:
        stmt = select(func.coalesce(func.max(NutritionRecipeVersion.version_number), 0)).where(
            NutritionRecipeVersion.recipe_id == recipe_id
        )
        return (await self._session.execute(stmt)).scalar_one() + 1

    async def list_pending_moderation(
        self, *, page: int = 0, size: int = 20
    ) -> tuple[list[NutritionRecipeVersion], int]:
        condition = NutritionRecipeVersion.status == "PENDING_MODERATION"
        total = (
            await self._session.execute(select(func.count()).select_from(NutritionRecipeVersion).where(condition))
        ).scalar_one()
        rows = list(
            (
                await self._session.execute(
                    select(NutritionRecipeVersion)
                    .where(condition)
                    .order_by(NutritionRecipeVersion.submitted_at)
                    .offset(page * size)
                    .limit(size)
                )
            )
            .scalars()
            .all()
        )
        return rows, total


class SqlAlchemyNutritionRecipeIngredientRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, ingredient: NutritionRecipeIngredient) -> None:
        self._session.add(ingredient)
        await self._session.flush()

    async def add_many(self, ingredients: list[NutritionRecipeIngredient]) -> None:
        self._session.add_all(ingredients)
        await self._session.flush()

    async def get_by_id(self, ingredient_id: uuid.UUID) -> NutritionRecipeIngredient | None:
        stmt = select(NutritionRecipeIngredient).where(NutritionRecipeIngredient.id == ingredient_id)
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def list_for_version(self, recipe_version_id: uuid.UUID) -> list[NutritionRecipeIngredient]:
        stmt = (
            select(NutritionRecipeIngredient)
            .where(NutritionRecipeIngredient.recipe_version_id == recipe_version_id)
            .order_by(NutritionRecipeIngredient.sequence_number)
        )
        return list((await self._session.execute(stmt)).scalars().all())

    async def remove(self, ingredient: NutritionRecipeIngredient) -> None:
        await self._session.delete(ingredient)
        await self._session.flush()

    async def next_sequence_number(self, recipe_version_id: uuid.UUID) -> int:
        stmt = select(func.coalesce(func.max(NutritionRecipeIngredient.sequence_number), 0)).where(
            NutritionRecipeIngredient.recipe_version_id == recipe_version_id
        )
        return (await self._session.execute(stmt)).scalar_one() + 1


class SqlAlchemyNutritionPlanRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, plan: NutritionPlan) -> None:
        self._session.add(plan)
        await self._session.flush()

    async def get_by_id(self, plan_id: uuid.UUID) -> NutritionPlan | None:
        stmt = select(NutritionPlan).where(NutritionPlan.id == plan_id)
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_by_id_for_update(self, plan_id: uuid.UUID) -> NutritionPlan | None:
        stmt = select(NutritionPlan).where(NutritionPlan.id == plan_id).with_for_update()
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def next_number(self, *, now: datetime.datetime) -> str:
        return await numbering.next_plan_number(self._session, now=now)

    async def list_for_engagement(self, engagement_id: uuid.UUID, *, status: str | None = None) -> list[NutritionPlan]:
        conditions = [NutritionPlan.engagement_id == engagement_id]
        if status:
            conditions.append(NutritionPlan.status == status)
        stmt = select(NutritionPlan).where(and_(*conditions)).order_by(NutritionPlan.created_at.desc())
        return list((await self._session.execute(stmt)).scalars().all())


class SqlAlchemyNutritionPlanVersionRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, version: NutritionPlanVersion) -> None:
        self._session.add(version)
        await self._session.flush()

    async def get_by_id(self, version_id: uuid.UUID) -> NutritionPlanVersion | None:
        stmt = select(NutritionPlanVersion).where(NutritionPlanVersion.id == version_id)
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_by_id_for_update(self, version_id: uuid.UUID) -> NutritionPlanVersion | None:
        stmt = select(NutritionPlanVersion).where(NutritionPlanVersion.id == version_id).with_for_update()
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def list_for_plan(self, plan_id: uuid.UUID) -> list[NutritionPlanVersion]:
        stmt = (
            select(NutritionPlanVersion)
            .where(NutritionPlanVersion.plan_id == plan_id)
            .order_by(NutritionPlanVersion.version_number.desc())
        )
        return list((await self._session.execute(stmt)).scalars().all())

    async def get_open_draft(self, plan_id: uuid.UUID) -> NutritionPlanVersion | None:
        """The one mutable version, if any. Backed by the partial unique
        index `ux_nutrition_plan_open_draft`, so this can never return the
        second of two.
        """
        stmt = select(NutritionPlanVersion).where(
            NutritionPlanVersion.plan_id == plan_id,
            NutritionPlanVersion.status.in_(["DRAFT", "PENDING_REVIEW"]),
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def next_version_number(self, plan_id: uuid.UUID) -> int:
        stmt = select(func.coalesce(func.max(NutritionPlanVersion.version_number), 0)).where(
            NutritionPlanVersion.plan_id == plan_id
        )
        return (await self._session.execute(stmt)).scalar_one() + 1

    async def list_pending_review(self, *, page: int = 0, size: int = 20) -> tuple[list[NutritionPlanVersion], int]:
        condition = NutritionPlanVersion.status == "PENDING_REVIEW"
        total = (
            await self._session.execute(select(func.count()).select_from(NutritionPlanVersion).where(condition))
        ).scalar_one()
        rows = list(
            (
                await self._session.execute(
                    select(NutritionPlanVersion)
                    .where(condition)
                    .order_by(NutritionPlanVersion.submitted_at)
                    .offset(page * size)
                    .limit(size)
                )
            )
            .scalars()
            .all()
        )
        return rows, total


class SqlAlchemyNutritionPlanStructureRepository:
    """Days, meals, items and alternatives in one repository.

    They are a single aggregate rooted at the plan version — a meal has no
    meaning outside its day, an item none outside its meal — and every write
    path already holds the version row. Splitting them into four repositories
    would spread one transaction's worth of work across four collaborators
    that are never used apart, for no boundary anybody needs.
    """

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    # --- days ---------------------------------------------------------------

    async def add_day(self, day: NutritionPlanDay) -> None:
        self._session.add(day)
        await self._session.flush()

    async def get_day(self, day_id: uuid.UUID) -> NutritionPlanDay | None:
        stmt = select(NutritionPlanDay).where(NutritionPlanDay.id == day_id)
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def list_days(self, plan_version_id: uuid.UUID) -> list[NutritionPlanDay]:
        stmt = (
            select(NutritionPlanDay)
            .where(NutritionPlanDay.plan_version_id == plan_version_id)
            .order_by(NutritionPlanDay.day_number)
        )
        return list((await self._session.execute(stmt)).scalars().all())

    async def remove_day(self, day: NutritionPlanDay) -> None:
        await self._session.delete(day)
        await self._session.flush()

    # --- meals --------------------------------------------------------------

    async def add_meal(self, meal: NutritionPlanMeal) -> None:
        self._session.add(meal)
        await self._session.flush()

    async def get_meal(self, meal_id: uuid.UUID) -> NutritionPlanMeal | None:
        stmt = select(NutritionPlanMeal).where(NutritionPlanMeal.id == meal_id)
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def list_meals(self, day_ids: list[uuid.UUID]) -> list[NutritionPlanMeal]:
        if not day_ids:
            return []
        stmt = (
            select(NutritionPlanMeal)
            .where(NutritionPlanMeal.plan_day_id.in_(day_ids))
            .order_by(NutritionPlanMeal.plan_day_id, NutritionPlanMeal.sequence_number)
        )
        return list((await self._session.execute(stmt)).scalars().all())

    async def next_meal_sequence(self, plan_day_id: uuid.UUID) -> int:
        stmt = select(func.coalesce(func.max(NutritionPlanMeal.sequence_number), 0)).where(
            NutritionPlanMeal.plan_day_id == plan_day_id
        )
        return (await self._session.execute(stmt)).scalar_one() + 1

    async def remove_meal(self, meal: NutritionPlanMeal) -> None:
        await self._session.delete(meal)
        await self._session.flush()

    # --- items --------------------------------------------------------------

    async def add_item(self, item: NutritionPlanItem) -> None:
        self._session.add(item)
        await self._session.flush()

    async def get_item(self, item_id: uuid.UUID) -> NutritionPlanItem | None:
        stmt = select(NutritionPlanItem).where(NutritionPlanItem.id == item_id)
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def list_items(self, meal_ids: list[uuid.UUID]) -> list[NutritionPlanItem]:
        if not meal_ids:
            return []
        stmt = (
            select(NutritionPlanItem)
            .where(NutritionPlanItem.plan_meal_id.in_(meal_ids))
            .order_by(NutritionPlanItem.plan_meal_id, NutritionPlanItem.sequence_number)
        )
        return list((await self._session.execute(stmt)).scalars().all())

    async def next_item_sequence(self, plan_meal_id: uuid.UUID) -> int:
        stmt = select(func.coalesce(func.max(NutritionPlanItem.sequence_number), 0)).where(
            NutritionPlanItem.plan_meal_id == plan_meal_id
        )
        return (await self._session.execute(stmt)).scalar_one() + 1

    async def remove_item(self, item: NutritionPlanItem) -> None:
        await self._session.delete(item)
        await self._session.flush()

    # --- alternatives -------------------------------------------------------

    async def add_alternative(self, alternative: NutritionPlanItemAlternative) -> None:
        self._session.add(alternative)
        await self._session.flush()

    async def list_alternatives(self, item_ids: list[uuid.UUID]) -> list[NutritionPlanItemAlternative]:
        if not item_ids:
            return []
        stmt = (
            select(NutritionPlanItemAlternative)
            .where(NutritionPlanItemAlternative.plan_item_id.in_(item_ids))
            .order_by(NutritionPlanItemAlternative.plan_item_id, NutritionPlanItemAlternative.sequence_number)
        )
        return list((await self._session.execute(stmt)).scalars().all())

    async def next_alternative_sequence(self, plan_item_id: uuid.UUID) -> int:
        stmt = select(func.coalesce(func.max(NutritionPlanItemAlternative.sequence_number), 0)).where(
            NutritionPlanItemAlternative.plan_item_id == plan_item_id
        )
        return (await self._session.execute(stmt)).scalar_one() + 1


class SqlAlchemyNutritionPlanTargetRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, target: NutritionPlanTarget) -> None:
        self._session.add(target)
        await self._session.flush()

    async def get_by_id(self, target_id: uuid.UUID) -> NutritionPlanTarget | None:
        stmt = select(NutritionPlanTarget).where(NutritionPlanTarget.id == target_id)
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_by_code(self, plan_version_id: uuid.UUID, target_code: str) -> NutritionPlanTarget | None:
        stmt = select(NutritionPlanTarget).where(
            NutritionPlanTarget.plan_version_id == plan_version_id,
            NutritionPlanTarget.target_code == target_code,
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def list_for_version(self, plan_version_id: uuid.UUID) -> list[NutritionPlanTarget]:
        stmt = (
            select(NutritionPlanTarget)
            .where(NutritionPlanTarget.plan_version_id == plan_version_id)
            .order_by(NutritionPlanTarget.target_code)
        )
        return list((await self._session.execute(stmt)).scalars().all())

    async def remove(self, target: NutritionPlanTarget) -> None:
        await self._session.delete(target)
        await self._session.flush()


class SqlAlchemyNutritionPlanValidationRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add_run(self, run: NutritionPlanValidationRun) -> None:
        self._session.add(run)
        await self._session.flush()

    async def add_findings(self, findings: list[NutritionPlanValidationFinding]) -> None:
        if not findings:
            return
        self._session.add_all(findings)
        await self._session.flush()

    async def next_run_number(self, plan_version_id: uuid.UUID) -> int:
        stmt = select(func.coalesce(func.max(NutritionPlanValidationRun.run_number), 0)).where(
            NutritionPlanValidationRun.plan_version_id == plan_version_id
        )
        return (await self._session.execute(stmt)).scalar_one() + 1

    async def get_run(self, run_id: uuid.UUID) -> NutritionPlanValidationRun | None:
        stmt = select(NutritionPlanValidationRun).where(NutritionPlanValidationRun.id == run_id)
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def list_findings(self, run_id: uuid.UUID) -> list[NutritionPlanValidationFinding]:
        stmt = (
            select(NutritionPlanValidationFinding)
            .where(NutritionPlanValidationFinding.validation_run_id == run_id)
            .order_by(NutritionPlanValidationFinding.severity, NutritionPlanValidationFinding.finding_code)
        )
        return list((await self._session.execute(stmt)).scalars().all())

    async def list_runs(self, plan_version_id: uuid.UUID) -> list[NutritionPlanValidationRun]:
        stmt = (
            select(NutritionPlanValidationRun)
            .where(NutritionPlanValidationRun.plan_version_id == plan_version_id)
            .order_by(NutritionPlanValidationRun.run_number.desc())
        )
        return list((await self._session.execute(stmt)).scalars().all())
