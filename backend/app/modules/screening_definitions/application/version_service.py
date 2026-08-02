"""Version lifecycle: listing, the complete-definition read model,
read-only validation, cloning, review submission, approval/rejection and
publication/retirement (spec sections 5, 8).

Approve/reject write their own `screening_template_approvals` row
directly (decision + comments + decided_at) rather than requiring the
separate assign-reviewer step (spec 14.2) to have happened first —
`approval_service.py` owns that supporting workflow (assignment,
checklist) as an independent, optional trail a human reviewer may use
before deciding; the decision itself always produces its own definitive
record here.
"""

from __future__ import annotations

import datetime
import uuid

from app.modules.screening_definitions.application.definition_assembly import (
    assemble_definition_dict,
    load_definition_graph,
)
from app.modules.screening_definitions.application.guards import ensure_version_editable
from app.modules.screening_definitions.domain.enums import (
    ApprovalDecision,
    VersionStatus,
    VisibilityTargetType,
)
from app.modules.screening_definitions.domain.events import ScreeningDefinitionEvent
from app.modules.screening_definitions.domain.exceptions import ScreeningDefinitionError
from app.modules.screening_definitions.domain.models import (
    ScreeningEvaluationRule,
    ScreeningQuestion,
    ScreeningQuestionOption,
    ScreeningRuleAction,
    ScreeningRuleCondition,
    ScreeningScoringDimension,
    ScreeningScoringRule,
    ScreeningSection,
    ScreeningTemplateApproval,
    ScreeningTemplateStatusHistory,
    ScreeningTemplateVersion,
    ScreeningVisibilityRule,
)
from app.modules.screening_definitions.domain.repositories import (
    ApprovalRepository,
    EvaluationRuleRepository,
    OptionRepository,
    OutboxRepository,
    QuestionRepository,
    RuleActionRepository,
    RuleConditionRepository,
    ScoringDimensionRepository,
    ScoringRuleRepository,
    SectionRepository,
    StatusHistoryRepository,
    TemplateRepository,
    VersionRepository,
    VisibilityRuleRepository,
)
from app.modules.screening_definitions.domain.rule import ValidationIssue, full_validate_version


def _validation_result(issues: list[ValidationIssue]) -> dict:
    # No warning-level checks are implemented yet (spec 8.4's own example
    # shows one, "NO_STANDARD_OUTCOME_RULE") — every issue found today is
    # treated as blocking. Documented simplification, not an oversight.
    return {
        "valid": not issues,
        "errors": [{"code": i.code, "message": i.message, "path": i.path} for i in issues],
        "warnings": [],
    }


class VersionService:
    def __init__(
        self,
        template_repo: TemplateRepository,
        version_repo: VersionRepository,
        section_repo: SectionRepository,
        question_repo: QuestionRepository,
        option_repo: OptionRepository,
        visibility_repo: VisibilityRuleRepository,
        dimension_repo: ScoringDimensionRepository,
        scoring_rule_repo: ScoringRuleRepository,
        evaluation_repo: EvaluationRuleRepository,
        condition_repo: RuleConditionRepository,
        action_repo: RuleActionRepository,
        approval_repo: ApprovalRepository,
        status_history_repo: StatusHistoryRepository,
        outbox_repo: OutboxRepository,
    ) -> None:
        self._templates = template_repo
        self._versions = version_repo
        self._sections = section_repo
        self._questions = question_repo
        self._options = option_repo
        self._visibility = visibility_repo
        self._dimensions = dimension_repo
        self._scoring_rules = scoring_rule_repo
        self._evaluation = evaluation_repo
        self._conditions = condition_repo
        self._actions = action_repo
        self._approvals = approval_repo
        self._status_history = status_history_repo
        self._outbox = outbox_repo

    async def list_versions(self, template_id: uuid.UUID) -> list[ScreeningTemplateVersion]:
        return await self._versions.list_for_template(template_id)

    async def get_version(self, version_id: uuid.UUID) -> ScreeningTemplateVersion:
        version = await self._versions.get_by_id(version_id)
        if version is None:
            raise ScreeningDefinitionError.for_code("SCREENING_VERSION_NOT_FOUND")
        return version

    async def update_content(
        self, version: ScreeningTemplateVersion, *, updates: dict, expected_version: int
    ) -> ScreeningTemplateVersion:
        ensure_version_editable(version)
        if version.version != expected_version:
            raise ScreeningDefinitionError.for_code("SCREENING_VERSION_CONFLICT")
        for field, value in updates.items():
            if value is not None:
                setattr(version, field, value)
        await self._outbox.enqueue(
            ScreeningDefinitionEvent.DEFINITION_CHANGED,
            {"versionId": str(version.id)},
            aggregate_id=version.template_id,
        )
        return version

    async def _load_graph(self, version: ScreeningTemplateVersion) -> dict:
        return await load_definition_graph(
            version,
            sections_repo=self._sections,
            questions_repo=self._questions,
            options_repo=self._options,
            visibility_repo=self._visibility,
            dimensions_repo=self._dimensions,
            scoring_rules_repo=self._scoring_rules,
            evaluation_repo=self._evaluation,
            conditions_repo=self._conditions,
            actions_repo=self._actions,
        )

    def _validate_graph(self, version: ScreeningTemplateVersion, graph: dict) -> list[ValidationIssue]:
        return full_validate_version(
            version,
            sections=graph["sections"],
            questions=graph["questions"],
            options=graph["options"],
            visibility_rules=graph["visibility_rules"],
            scoring_dimensions=graph["scoring_dimensions"],
            scoring_rules=graph["scoring_rules"],
            evaluation_rules=graph["evaluation_rules"],
            rule_conditions=graph["rule_conditions"],
            rule_actions=graph["rule_actions"],
        )

    async def get_complete_definition(self, version: ScreeningTemplateVersion) -> dict:
        graph = await self._load_graph(version)
        definition = assemble_definition_dict(version, graph)
        definition["validation_status"] = _validation_result(self._validate_graph(version, graph))
        return definition

    async def validate_version(self, version: ScreeningTemplateVersion) -> dict:
        graph = await self._load_graph(version)
        return _validation_result(self._validate_graph(version, graph))

    async def clone_version(
        self, source: ScreeningTemplateVersion, *, actor_id: uuid.UUID, change_summary: str | None
    ) -> ScreeningTemplateVersion:
        next_number = await self._versions.get_max_version_number(source.template_id) + 1
        new_version = ScreeningTemplateVersion(
            template_id=source.template_id,
            version_number=next_number,
            status=VersionStatus.DRAFT.value,
            change_summary=change_summary,
            clinical_rationale=source.clinical_rationale,
            introduction_content=source.introduction_content,
            completion_content=source.completion_content,
            emergency_disclaimer_content=source.emergency_disclaimer_content,
            estimated_completion_minutes=source.estimated_completion_minutes,
            created_by=actor_id,
        )
        await self._versions.add(new_version)

        graph = await self._load_graph(source)

        section_id_map: dict[uuid.UUID, uuid.UUID] = {}
        for section in graph["sections"]:
            clone = ScreeningSection(
                version_id=new_version.id,
                code=section.code,
                title=section.title,
                description=section.description,
                display_order=section.display_order,
                optional=section.optional,
            )
            await self._sections.add(clone)
            section_id_map[section.id] = clone.id

        question_id_map: dict[uuid.UUID, uuid.UUID] = {}
        for question in graph["questions"]:
            clone = ScreeningQuestion(
                version_id=new_version.id,
                section_id=section_id_map[question.section_id],
                code=question.code,
                question_type=question.question_type,
                prompt=question.prompt,
                help_text=question.help_text,
                required=question.required,
                display_order=question.display_order,
                clinical_data_code=question.clinical_data_code,
                answer_configuration=question.answer_configuration,
                active=question.active,
            )
            await self._questions.add(clone)
            question_id_map[question.id] = clone.id

        for option in graph["options"]:
            await self._options.add(
                ScreeningQuestionOption(
                    question_id=question_id_map[option.question_id],
                    value_code=option.value_code,
                    label=option.label,
                    display_order=option.display_order,
                    score_value=option.score_value,
                    metadata_=option.metadata_,
                    active=option.active,
                )
            )

        # The one genuine UUID cross-reference in the model — every other
        # rule type below references a question/dimension by its stable
        # `code`, which is preserved verbatim, so nothing else needs
        # remapping (see module docstring in `domain/models.py`).
        for rule in graph["visibility_rules"]:
            if rule.target_type == VisibilityTargetType.QUESTION.value:
                new_target_id = question_id_map.get(rule.target_id)
            else:
                new_target_id = section_id_map.get(rule.target_id)
            if new_target_id is None:
                continue
            await self._visibility.add(
                ScreeningVisibilityRule(
                    version_id=new_version.id,
                    target_type=rule.target_type,
                    target_id=new_target_id,
                    expression=rule.expression,
                )
            )

        dimension_id_map: dict[uuid.UUID, uuid.UUID] = {}
        for dimension in graph["scoring_dimensions"]:
            clone = ScreeningScoringDimension(
                version_id=new_version.id,
                code=dimension.code,
                name=dimension.name,
                description=dimension.description,
                minimum_score=dimension.minimum_score,
                maximum_score=dimension.maximum_score,
                aggregation_method=dimension.aggregation_method,
            )
            await self._dimensions.add(clone)
            dimension_id_map[dimension.id] = clone.id

        for rule in graph["scoring_rules"]:
            await self._scoring_rules.add(
                ScreeningScoringRule(
                    dimension_id=dimension_id_map[rule.dimension_id],
                    question_code=rule.question_code,
                    answer_matcher=rule.answer_matcher,
                    score=rule.score,
                )
            )

        conditions_by_rule = {c.rule_id: c for c in graph["rule_conditions"]}
        actions_by_rule: dict[uuid.UUID, list] = {}
        for action in graph["rule_actions"]:
            actions_by_rule.setdefault(action.rule_id, []).append(action)

        for rule in graph["evaluation_rules"]:
            clone = ScreeningEvaluationRule(
                version_id=new_version.id,
                code=rule.code,
                name=rule.name,
                priority=rule.priority,
                rule_category=rule.rule_category,
                stop_processing_on_match=rule.stop_processing_on_match,
                enabled=rule.enabled,
            )
            await self._evaluation.add(clone)
            condition = conditions_by_rule.get(rule.id)
            if condition is not None:
                await self._conditions.add(
                    ScreeningRuleCondition(rule_id=clone.id, condition_expression=condition.condition_expression)
                )
            for action in actions_by_rule.get(rule.id, []):
                await self._actions.add(
                    ScreeningRuleAction(
                        rule_id=clone.id,
                        action_type=action.action_type,
                        configuration=action.configuration,
                        display_order=action.display_order,
                    )
                )

        await self._status_history.add(
            ScreeningTemplateStatusHistory(
                version_id=new_version.id,
                previous_status=None,
                new_status=VersionStatus.DRAFT.value,
                changed_by=actor_id,
                reason_code="CLONED",
                comments=f"Cloned from version {source.version_number}",
            )
        )
        await self._outbox.enqueue(
            ScreeningDefinitionEvent.VERSION_CLONED,
            {
                "templateId": str(source.template_id),
                "sourceVersionId": str(source.id),
                "newVersionId": str(new_version.id),
                "versionNumber": next_number,
            },
            aggregate_id=source.template_id,
        )
        return new_version

    async def submit_for_review(
        self,
        version: ScreeningTemplateVersion,
        *,
        actor_id: uuid.UUID,
        change_summary: str | None,
        clinical_rationale: str | None,
        now: datetime.datetime,
    ) -> tuple[ScreeningTemplateVersion, dict]:
        ensure_version_editable(version)
        graph = await self._load_graph(version)
        issues = self._validate_graph(version, graph)
        if issues:
            await self._outbox.enqueue(
                ScreeningDefinitionEvent.VALIDATION_FAILED,
                {"versionId": str(version.id), "issueCount": len(issues)},
                aggregate_id=version.template_id,
            )
            return version, _validation_result(issues)

        previous_status = version.status
        version.status = VersionStatus.IN_REVIEW.value
        version.submitted_at = now
        if change_summary is not None:
            version.change_summary = change_summary
        if clinical_rationale is not None:
            version.clinical_rationale = clinical_rationale

        await self._status_history.add(
            ScreeningTemplateStatusHistory(
                version_id=version.id,
                previous_status=previous_status,
                new_status=VersionStatus.IN_REVIEW.value,
                changed_by=actor_id,
            )
        )
        await self._outbox.enqueue(
            ScreeningDefinitionEvent.SUBMITTED_FOR_REVIEW,
            {"templateId": str(version.template_id), "versionId": str(version.id)},
            aggregate_id=version.template_id,
        )
        return version, _validation_result([])

    async def approve_version(
        self, version: ScreeningTemplateVersion, *, actor_id: uuid.UUID, comments: str | None, now: datetime.datetime
    ) -> ScreeningTemplateVersion:
        if version.status != VersionStatus.IN_REVIEW.value:
            raise ScreeningDefinitionError.for_code(
                "SCREENING_PUBLICATION_NOT_ALLOWED", "Only a version in review may be approved."
            )
        if actor_id == version.created_by:
            raise ScreeningDefinitionError.for_code("SCREENING_MAKER_CHECKER_VIOLATION")

        previous_status = version.status
        version.status = VersionStatus.APPROVED.value
        version.approved_at = now

        await self._approvals.add(
            ScreeningTemplateApproval(
                version_id=version.id,
                reviewer_id=actor_id,
                decision=ApprovalDecision.APPROVED.value,
                comments=comments,
                decided_at=now,
            )
        )
        await self._status_history.add(
            ScreeningTemplateStatusHistory(
                version_id=version.id,
                previous_status=previous_status,
                new_status=VersionStatus.APPROVED.value,
                changed_by=actor_id,
                comments=comments,
            )
        )
        await self._outbox.enqueue(
            ScreeningDefinitionEvent.APPROVED,
            {"templateId": str(version.template_id), "versionId": str(version.id)},
            aggregate_id=version.template_id,
        )
        return version

    async def reject_version(
        self,
        version: ScreeningTemplateVersion,
        *,
        actor_id: uuid.UUID,
        reason_code: str,
        comments: str | None,
        now: datetime.datetime,
    ) -> ScreeningTemplateVersion:
        if version.status != VersionStatus.IN_REVIEW.value:
            raise ScreeningDefinitionError.for_code(
                "SCREENING_PUBLICATION_NOT_ALLOWED", "Only a version in review may be rejected."
            )

        previous_status = version.status
        version.status = VersionStatus.REJECTED.value

        await self._approvals.add(
            ScreeningTemplateApproval(
                version_id=version.id,
                reviewer_id=actor_id,
                decision=ApprovalDecision.REJECTED.value,
                comments=comments,
                decided_at=now,
            )
        )
        await self._status_history.add(
            ScreeningTemplateStatusHistory(
                version_id=version.id,
                previous_status=previous_status,
                new_status=VersionStatus.REJECTED.value,
                changed_by=actor_id,
                reason_code=reason_code,
                comments=comments,
            )
        )
        await self._outbox.enqueue(
            ScreeningDefinitionEvent.REJECTED,
            {"templateId": str(version.template_id), "versionId": str(version.id), "reasonCode": reason_code},
            aggregate_id=version.template_id,
        )
        return version

    async def publish_version(
        self,
        version: ScreeningTemplateVersion,
        *,
        actor_id: uuid.UUID,
        effective_from: datetime.datetime | None,
        effective_until: datetime.datetime | None,
        now: datetime.datetime,
    ) -> ScreeningTemplateVersion:
        template = await self._templates.get_by_id(version.template_id)
        if template is None:
            raise ScreeningDefinitionError.for_code("SCREENING_TEMPLATE_NOT_FOUND")

        if version.status == VersionStatus.APPROVED.value:
            pass
        elif version.status == VersionStatus.DRAFT.value and not template.requires_clinical_approval:
            pass  # spec 5.5 fast path — no approval required for this template
        elif version.status in (VersionStatus.DRAFT.value, VersionStatus.IN_REVIEW.value):
            # DRAFT-requiring-approval, or already submitted but not yet
            # decided — either way, the missing ingredient is approval.
            raise ScreeningDefinitionError.for_code("SCREENING_APPROVAL_REQUIRED")
        elif version.status == VersionStatus.PUBLISHED.value:
            raise ScreeningDefinitionError.for_code("SCREENING_VERSION_ALREADY_PUBLISHED")
        else:
            raise ScreeningDefinitionError.for_code("SCREENING_PUBLICATION_NOT_ALLOWED")

        graph = await self._load_graph(version)
        issues = self._validate_graph(version, graph)
        if issues:
            raise ScreeningDefinitionError.for_code(
                "SCREENING_TEMPLATE_INVALID",
                details={"errors": [{"path": i.path, "message": i.message} for i in issues]},
            )

        previous_published = await self._versions.get_current_published(version.template_id)
        if previous_published is not None and previous_published.id != version.id:
            previous_published.status = VersionStatus.RETIRED.value
            previous_published.retired_at = now
            await self._status_history.add(
                ScreeningTemplateStatusHistory(
                    version_id=previous_published.id,
                    previous_status=VersionStatus.PUBLISHED.value,
                    new_status=VersionStatus.RETIRED.value,
                    changed_by=actor_id,
                    reason_code="SUPERSEDED",
                )
            )
            await self._outbox.enqueue(
                ScreeningDefinitionEvent.VERSION_RETIRED,
                {"versionId": str(previous_published.id), "reasonCode": "SUPERSEDED"},
                aggregate_id=version.template_id,
            )

        previous_status = version.status
        version.status = VersionStatus.PUBLISHED.value
        version.immutable = True
        version.published_at = now
        version.effective_from = effective_from or now
        version.effective_until = effective_until

        template.current_published_version_id = version.id

        await self._status_history.add(
            ScreeningTemplateStatusHistory(
                version_id=version.id,
                previous_status=previous_status,
                new_status=VersionStatus.PUBLISHED.value,
                changed_by=actor_id,
            )
        )
        await self._outbox.enqueue(
            ScreeningDefinitionEvent.VERSION_PUBLISHED,
            {
                "templateId": str(version.template_id),
                "versionId": str(version.id),
                "versionNumber": version.version_number,
            },
            aggregate_id=version.template_id,
        )
        return version

    async def retire_version(
        self, version: ScreeningTemplateVersion, *, actor_id: uuid.UUID, now: datetime.datetime
    ) -> ScreeningTemplateVersion:
        if version.status != VersionStatus.PUBLISHED.value:
            raise ScreeningDefinitionError.for_code(
                "SCREENING_PUBLICATION_NOT_ALLOWED", "Only a published version may be retired."
            )

        previous_status = version.status
        version.status = VersionStatus.RETIRED.value
        version.retired_at = now

        template = await self._templates.get_by_id(version.template_id)
        if template is not None and template.current_published_version_id == version.id:
            template.current_published_version_id = None

        await self._status_history.add(
            ScreeningTemplateStatusHistory(
                version_id=version.id,
                previous_status=previous_status,
                new_status=VersionStatus.RETIRED.value,
                changed_by=actor_id,
            )
        )
        await self._outbox.enqueue(
            ScreeningDefinitionEvent.VERSION_RETIRED,
            {"templateId": str(version.template_id), "versionId": str(version.id), "reasonCode": "MANUAL"},
            aggregate_id=version.template_id,
        )
        return version
