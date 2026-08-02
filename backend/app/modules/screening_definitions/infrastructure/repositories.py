"""SQLAlchemy implementations of the repository ports declared in
`domain/repositories.py`. Same conventions as
`app.modules.appointments.infrastructure.repositories`.
"""

from __future__ import annotations

import uuid

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.screening_definitions.domain.models import (
    EventOutbox,
    ScreeningEvaluationRule,
    ScreeningQuestion,
    ScreeningQuestionOption,
    ScreeningRuleAction,
    ScreeningRuleCondition,
    ScreeningScoringDimension,
    ScreeningScoringRule,
    ScreeningSection,
    ScreeningTemplate,
    ScreeningTemplateApproval,
    ScreeningTemplateStatusHistory,
    ScreeningTemplateVersion,
    ScreeningVisibilityRule,
)

_TEMPLATE_SORT_COLUMNS = {
    "name": ScreeningTemplate.name,
    "code": ScreeningTemplate.code,
    "createdAt": ScreeningTemplate.created_at,
}


class SqlAlchemyTemplateRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, template: ScreeningTemplate) -> None:
        self._session.add(template)
        await self._session.flush()

    async def get_by_id(self, template_id: uuid.UUID) -> ScreeningTemplate | None:
        stmt = select(ScreeningTemplate).where(
            ScreeningTemplate.id == template_id, ScreeningTemplate.deleted_at.is_(None)
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_by_id_for_update(self, template_id: uuid.UUID) -> ScreeningTemplate | None:
        stmt = (
            select(ScreeningTemplate)
            .where(ScreeningTemplate.id == template_id, ScreeningTemplate.deleted_at.is_(None))
            .with_for_update()
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_by_code(self, code: str) -> ScreeningTemplate | None:
        stmt = select(ScreeningTemplate).where(ScreeningTemplate.code == code, ScreeningTemplate.deleted_at.is_(None))
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def search(
        self,
        *,
        owner_type: str | None = None,
        owner_provider_id: uuid.UUID | None = None,
        template_type: str | None = None,
        active: bool | None = None,
        published: bool | None = None,
        applicable_provider_type: str | None = None,
        page: int = 0,
        size: int = 20,
        sort: str | None = None,
    ) -> tuple[list[ScreeningTemplate], int]:
        conditions = [ScreeningTemplate.deleted_at.is_(None)]
        if owner_type:
            conditions.append(ScreeningTemplate.owner_type == owner_type)
        if owner_provider_id:
            conditions.append(ScreeningTemplate.owner_provider_id == owner_provider_id)
        if template_type:
            conditions.append(ScreeningTemplate.template_type == template_type)
        if active is not None:
            conditions.append(ScreeningTemplate.active == active)
        if published is not None:
            if published:
                conditions.append(ScreeningTemplate.current_published_version_id.isnot(None))
            else:
                conditions.append(ScreeningTemplate.current_published_version_id.is_(None))
        if applicable_provider_type:
            conditions.append(ScreeningTemplate.applicable_provider_types.contains([applicable_provider_type]))

        count_stmt = select(func.count()).select_from(ScreeningTemplate).where(*conditions)
        total = (await self._session.execute(count_stmt)).scalar_one()

        field_name, _, direction = (sort or "name,asc").partition(",")
        column = _TEMPLATE_SORT_COLUMNS.get(field_name, ScreeningTemplate.name)
        order = column.asc() if direction != "desc" else column.desc()

        stmt = select(ScreeningTemplate).where(*conditions).order_by(order).offset(page * size).limit(size)
        rows = list((await self._session.execute(stmt)).scalars().all())
        return rows, total

    async def flush(self) -> None:
        await self._session.flush()


class SqlAlchemyVersionRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, version: ScreeningTemplateVersion) -> None:
        self._session.add(version)
        await self._session.flush()

    async def get_by_id(self, version_id: uuid.UUID) -> ScreeningTemplateVersion | None:
        stmt = select(ScreeningTemplateVersion).where(ScreeningTemplateVersion.id == version_id)
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_by_id_for_update(self, version_id: uuid.UUID) -> ScreeningTemplateVersion | None:
        stmt = select(ScreeningTemplateVersion).where(ScreeningTemplateVersion.id == version_id).with_for_update()
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def list_for_template(self, template_id: uuid.UUID) -> list[ScreeningTemplateVersion]:
        stmt = (
            select(ScreeningTemplateVersion)
            .where(ScreeningTemplateVersion.template_id == template_id)
            .order_by(ScreeningTemplateVersion.version_number.desc())
        )
        return list((await self._session.execute(stmt)).scalars().all())

    async def get_max_version_number(self, template_id: uuid.UUID) -> int:
        stmt = select(func.max(ScreeningTemplateVersion.version_number)).where(
            ScreeningTemplateVersion.template_id == template_id
        )
        result = (await self._session.execute(stmt)).scalar_one()
        return result or 0

    async def get_current_published(self, template_id: uuid.UUID) -> ScreeningTemplateVersion | None:
        stmt = select(ScreeningTemplateVersion).where(
            ScreeningTemplateVersion.template_id == template_id, ScreeningTemplateVersion.status == "PUBLISHED"
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def flush(self) -> None:
        await self._session.flush()


class SqlAlchemySectionRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, section: ScreeningSection) -> None:
        self._session.add(section)
        await self._session.flush()

    async def get_by_id(self, section_id: uuid.UUID) -> ScreeningSection | None:
        stmt = select(ScreeningSection).where(ScreeningSection.id == section_id)
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def list_for_version(self, version_id: uuid.UUID) -> list[ScreeningSection]:
        stmt = (
            select(ScreeningSection)
            .where(ScreeningSection.version_id == version_id)
            .order_by(ScreeningSection.display_order)
        )
        return list((await self._session.execute(stmt)).scalars().all())

    async def delete(self, section: ScreeningSection) -> None:
        await self._session.delete(section)
        await self._session.flush()

    async def flush(self) -> None:
        await self._session.flush()


class SqlAlchemyQuestionRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, question: ScreeningQuestion) -> None:
        self._session.add(question)
        await self._session.flush()

    async def get_by_id(self, question_id: uuid.UUID) -> ScreeningQuestion | None:
        stmt = select(ScreeningQuestion).where(ScreeningQuestion.id == question_id)
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_by_code(self, version_id: uuid.UUID, code: str) -> ScreeningQuestion | None:
        stmt = select(ScreeningQuestion).where(
            ScreeningQuestion.version_id == version_id, ScreeningQuestion.code == code
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def list_for_version(self, version_id: uuid.UUID) -> list[ScreeningQuestion]:
        stmt = (
            select(ScreeningQuestion)
            .where(ScreeningQuestion.version_id == version_id)
            .order_by(ScreeningQuestion.display_order)
        )
        return list((await self._session.execute(stmt)).scalars().all())

    async def list_for_section(self, section_id: uuid.UUID) -> list[ScreeningQuestion]:
        stmt = (
            select(ScreeningQuestion)
            .where(ScreeningQuestion.section_id == section_id)
            .order_by(ScreeningQuestion.display_order)
        )
        return list((await self._session.execute(stmt)).scalars().all())

    async def delete(self, question: ScreeningQuestion) -> None:
        await self._session.delete(question)
        await self._session.flush()

    async def flush(self) -> None:
        await self._session.flush()


class SqlAlchemyOptionRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, option: ScreeningQuestionOption) -> None:
        self._session.add(option)
        await self._session.flush()

    async def get_by_id(self, option_id: uuid.UUID) -> ScreeningQuestionOption | None:
        stmt = select(ScreeningQuestionOption).where(ScreeningQuestionOption.id == option_id)
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def list_for_question(self, question_id: uuid.UUID) -> list[ScreeningQuestionOption]:
        stmt = (
            select(ScreeningQuestionOption)
            .where(ScreeningQuestionOption.question_id == question_id)
            .order_by(ScreeningQuestionOption.display_order)
        )
        return list((await self._session.execute(stmt)).scalars().all())

    async def list_for_questions(self, question_ids: list[uuid.UUID]) -> list[ScreeningQuestionOption]:
        if not question_ids:
            return []
        stmt = (
            select(ScreeningQuestionOption)
            .where(ScreeningQuestionOption.question_id.in_(question_ids))
            .order_by(ScreeningQuestionOption.display_order)
        )
        return list((await self._session.execute(stmt)).scalars().all())

    async def flush(self) -> None:
        await self._session.flush()


class SqlAlchemyVisibilityRuleRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, rule: ScreeningVisibilityRule) -> None:
        self._session.add(rule)
        await self._session.flush()

    async def get_by_id(self, rule_id: uuid.UUID) -> ScreeningVisibilityRule | None:
        stmt = select(ScreeningVisibilityRule).where(ScreeningVisibilityRule.id == rule_id)
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def list_for_version(self, version_id: uuid.UUID) -> list[ScreeningVisibilityRule]:
        stmt = select(ScreeningVisibilityRule).where(ScreeningVisibilityRule.version_id == version_id)
        return list((await self._session.execute(stmt)).scalars().all())


class SqlAlchemyScoringDimensionRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, dimension: ScreeningScoringDimension) -> None:
        self._session.add(dimension)
        await self._session.flush()

    async def get_by_id(self, dimension_id: uuid.UUID) -> ScreeningScoringDimension | None:
        stmt = select(ScreeningScoringDimension).where(ScreeningScoringDimension.id == dimension_id)
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def list_for_version(self, version_id: uuid.UUID) -> list[ScreeningScoringDimension]:
        stmt = select(ScreeningScoringDimension).where(ScreeningScoringDimension.version_id == version_id)
        return list((await self._session.execute(stmt)).scalars().all())


class SqlAlchemyScoringRuleRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, rule: ScreeningScoringRule) -> None:
        self._session.add(rule)
        await self._session.flush()

    async def list_for_dimension(self, dimension_id: uuid.UUID) -> list[ScreeningScoringRule]:
        stmt = select(ScreeningScoringRule).where(ScreeningScoringRule.dimension_id == dimension_id)
        return list((await self._session.execute(stmt)).scalars().all())

    async def list_for_dimensions(self, dimension_ids: list[uuid.UUID]) -> list[ScreeningScoringRule]:
        if not dimension_ids:
            return []
        stmt = select(ScreeningScoringRule).where(ScreeningScoringRule.dimension_id.in_(dimension_ids))
        return list((await self._session.execute(stmt)).scalars().all())


class SqlAlchemyEvaluationRuleRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, rule: ScreeningEvaluationRule) -> None:
        self._session.add(rule)
        await self._session.flush()

    async def get_by_id(self, rule_id: uuid.UUID) -> ScreeningEvaluationRule | None:
        stmt = select(ScreeningEvaluationRule).where(ScreeningEvaluationRule.id == rule_id)
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def list_for_version(self, version_id: uuid.UUID) -> list[ScreeningEvaluationRule]:
        stmt = (
            select(ScreeningEvaluationRule)
            .where(ScreeningEvaluationRule.version_id == version_id)
            .order_by(ScreeningEvaluationRule.priority.desc())
        )
        return list((await self._session.execute(stmt)).scalars().all())


class SqlAlchemyRuleConditionRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, condition: ScreeningRuleCondition) -> None:
        self._session.add(condition)
        await self._session.flush()

    async def list_for_rules(self, rule_ids: list[uuid.UUID]) -> list[ScreeningRuleCondition]:
        if not rule_ids:
            return []
        stmt = select(ScreeningRuleCondition).where(ScreeningRuleCondition.rule_id.in_(rule_ids))
        return list((await self._session.execute(stmt)).scalars().all())


class SqlAlchemyRuleActionRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, action: ScreeningRuleAction) -> None:
        self._session.add(action)
        await self._session.flush()

    async def list_for_rule(self, rule_id: uuid.UUID) -> list[ScreeningRuleAction]:
        stmt = (
            select(ScreeningRuleAction)
            .where(ScreeningRuleAction.rule_id == rule_id)
            .order_by(ScreeningRuleAction.display_order)
        )
        return list((await self._session.execute(stmt)).scalars().all())

    async def list_for_rules(self, rule_ids: list[uuid.UUID]) -> list[ScreeningRuleAction]:
        if not rule_ids:
            return []
        stmt = (
            select(ScreeningRuleAction)
            .where(ScreeningRuleAction.rule_id.in_(rule_ids))
            .order_by(ScreeningRuleAction.display_order)
        )
        return list((await self._session.execute(stmt)).scalars().all())


class SqlAlchemyApprovalRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, approval: ScreeningTemplateApproval) -> None:
        self._session.add(approval)
        await self._session.flush()

    async def get_by_id(self, approval_id: uuid.UUID) -> ScreeningTemplateApproval | None:
        stmt = select(ScreeningTemplateApproval).where(ScreeningTemplateApproval.id == approval_id)
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def list_for_version(self, version_id: uuid.UUID) -> list[ScreeningTemplateApproval]:
        stmt = (
            select(ScreeningTemplateApproval)
            .where(ScreeningTemplateApproval.version_id == version_id)
            .order_by(ScreeningTemplateApproval.assigned_at)
        )
        return list((await self._session.execute(stmt)).scalars().all())

    async def get_latest_for_version(self, version_id: uuid.UUID) -> ScreeningTemplateApproval | None:
        stmt = (
            select(ScreeningTemplateApproval)
            .where(ScreeningTemplateApproval.version_id == version_id)
            .order_by(ScreeningTemplateApproval.assigned_at.desc())
            .limit(1)
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()


class SqlAlchemyStatusHistoryRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, entry: ScreeningTemplateStatusHistory) -> None:
        self._session.add(entry)
        await self._session.flush()

    async def list_for_version(self, version_id: uuid.UUID) -> list[ScreeningTemplateStatusHistory]:
        stmt = (
            select(ScreeningTemplateStatusHistory)
            .where(ScreeningTemplateStatusHistory.version_id == version_id)
            .order_by(ScreeningTemplateStatusHistory.created_at)
        )
        return list((await self._session.execute(stmt)).scalars().all())


class SqlAlchemyOutboxRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def enqueue(self, event_type: str, payload: dict, *, aggregate_id: uuid.UUID | None = None) -> None:
        self._session.add(EventOutbox(event_type=event_type, aggregate_id=aggregate_id, payload=payload))
        await self._session.flush()
