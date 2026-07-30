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
    NutritionRecipeIngredient,
    NutritionRecipeTemplate,
    NutritionRecipeVersion,
    NutritionStatusHistory,
)
from app.modules.nutrition.infrastructure import numbering

_OPEN_ENGAGEMENT_STATUSES = tuple(
    s.value for s in EngagementStatus if s not in TERMINAL_ENGAGEMENT_STATUSES
)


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
        list_stmt = select(NutritionEngagement).order_by(NutritionEngagement.updated_at.desc()).offset(page * size).limit(size)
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
            NutritionEventOutbox(event_type=event_type, aggregate_type=aggregate_type, aggregate_id=aggregate_id, payload=payload)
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
            select(NutritionCalculationRecord)
            .where(NutritionCalculationRecord.id == calculation_id)
            .with_for_update()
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

    async def get_latest(
        self, engagement_id: uuid.UUID, *, calculation_type: str
    ) -> NutritionCalculationRecord | None:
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

    async def list_pending_moderation(self, *, page: int = 0, size: int = 20) -> tuple[list[NutritionRecipeVersion], int]:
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
