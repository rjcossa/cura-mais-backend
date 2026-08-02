"""Scoring dimension and scoring rule authoring (spec section 12).

Whether an aggregated score ultimately fits within a dimension's
configured min/max ("Scores must fit within configured dimension limits
after aggregation, or the aggregation policy must define clamping" —
spec 12.2) is an evaluation-time concern over *all* of a dimension's
rules together, which is Agent 3's responsibility, not something a single
rule addition here can meaningfully check in isolation.
"""

from __future__ import annotations

import uuid

from app.modules.screening_definitions.application.guards import ensure_version_editable
from app.modules.screening_definitions.domain.enums import ScoringAggregationMethod
from app.modules.screening_definitions.domain.events import ScreeningDefinitionEvent
from app.modules.screening_definitions.domain.exceptions import ScreeningDefinitionError
from app.modules.screening_definitions.domain.models import (
    ScreeningScoringDimension,
    ScreeningScoringRule,
    ScreeningTemplateVersion,
)
from app.modules.screening_definitions.domain.repositories import (
    OutboxRepository,
    QuestionRepository,
    ScoringDimensionRepository,
    ScoringRuleRepository,
    VersionRepository,
)

_AGGREGATION_METHODS = frozenset(m.value for m in ScoringAggregationMethod)


class ScoringService:
    def __init__(
        self,
        dimension_repo: ScoringDimensionRepository,
        scoring_rule_repo: ScoringRuleRepository,
        question_repo: QuestionRepository,
        version_repo: VersionRepository,
        outbox_repo: OutboxRepository,
    ) -> None:
        self._dimensions = dimension_repo
        self._scoring_rules = scoring_rule_repo
        self._questions = question_repo
        self._versions = version_repo
        self._outbox = outbox_repo

    async def _get_editable_version(self, version_id: uuid.UUID) -> ScreeningTemplateVersion:
        version = await self._versions.get_by_id(version_id)
        if version is None:
            raise ScreeningDefinitionError.for_code("SCREENING_VERSION_NOT_FOUND")
        ensure_version_editable(version)
        return version

    async def create_dimension(
        self,
        version_id: uuid.UUID,
        *,
        code: str,
        name: str,
        description: str | None,
        minimum_score: float | None,
        maximum_score: float | None,
        aggregation_method: str,
    ) -> ScreeningScoringDimension:
        version = await self._get_editable_version(version_id)
        if aggregation_method not in _AGGREGATION_METHODS:
            raise ScreeningDefinitionError.for_code(
                "SCREENING_TEMPLATE_INVALID", f"Unknown aggregation method '{aggregation_method}'."
            )
        if minimum_score is not None and maximum_score is not None and maximum_score < minimum_score:
            raise ScreeningDefinitionError.for_code(
                "SCREENING_TEMPLATE_INVALID", "The maximum score cannot be lower than the minimum score."
            )

        existing = await self._dimensions.list_for_version(version.id)
        if any(d.code == code for d in existing):
            raise ScreeningDefinitionError.for_code(
                "SCREENING_TEMPLATE_INVALID", f"A scoring dimension with code '{code}' already exists."
            )

        dimension = ScreeningScoringDimension(
            version_id=version.id,
            code=code,
            name=name,
            description=description,
            minimum_score=minimum_score,
            maximum_score=maximum_score,
            aggregation_method=aggregation_method,
        )
        await self._dimensions.add(dimension)
        await self._outbox.enqueue(
            ScreeningDefinitionEvent.DEFINITION_CHANGED,
            {"versionId": str(version.id), "scoringDimensionId": str(dimension.id)},
            aggregate_id=version.template_id,
        )
        return dimension

    async def get_dimension(self, dimension_id: uuid.UUID) -> ScreeningScoringDimension:
        dimension = await self._dimensions.get_by_id(dimension_id)
        if dimension is None:
            raise ScreeningDefinitionError.for_code(
                "SCREENING_SCORING_RULE_INVALID", "The scoring dimension was not found."
            )
        return dimension

    async def add_scoring_rule(
        self, dimension_id: uuid.UUID, *, question_code: str, answer_matcher: dict, score: float
    ) -> ScreeningScoringRule:
        dimension = await self.get_dimension(dimension_id)
        await self._get_editable_version(dimension.version_id)

        question = await self._questions.get_by_code(dimension.version_id, question_code)
        if question is None:
            raise ScreeningDefinitionError.for_code(
                "SCREENING_SCORING_RULE_INVALID", f"Unknown question code '{question_code}'."
            )

        rule = ScreeningScoringRule(
            dimension_id=dimension.id, question_code=question_code, answer_matcher=answer_matcher, score=score
        )
        await self._scoring_rules.add(rule)
        return rule
