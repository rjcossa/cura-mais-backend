"""Pydantic request/response DTOs for every Screening Definitions
endpoint. All subclass `CamelModel` (`app.core.schema_base`) for
automatic camelCase aliasing, same convention as every other module's
`schemas.py`.
"""

from __future__ import annotations

import datetime
import uuid
from typing import Any

from pydantic import AliasChoices, Field

from app.core.schema_base import CamelModel

# --- Shared: declarative condition tree (spec 11.1, 13.1) -----------------------


class RuleConditionNode(CamelModel):
    """A boolean group (`operator` + `conditions`) or a leaf comparison
    (`comparison` + a source reference + `value`) — never both. Visibility
    rules (11.1) use `source_question_code`; evaluation-rule conditions
    (13.1) use `source_type` + `source_code`. Both fields are accepted on
    one shared schema since the tree shape is otherwise identical and
    `domain/rule.py`'s validators inspect whichever is populated.
    """

    operator: str | None = None
    conditions: list[RuleConditionNode] | None = None

    source_type: str | None = None
    source_question_code: str | None = None
    source_code: str | None = None
    comparison: str | None = None
    value: Any = None


RuleConditionNode.model_rebuild()


class ValidationIssueOut(CamelModel):
    code: str
    message: str
    path: str | None = None


class ValidationResultOut(CamelModel):
    valid: bool
    errors: list[ValidationIssueOut] = Field(default_factory=list)
    warnings: list[ValidationIssueOut] = Field(default_factory=list)


# --- Templates (spec 7) ----------------------------------------------------------


class CreateTemplateRequest(CamelModel):
    code: str = Field(min_length=1, max_length=120)
    name: str = Field(min_length=1, max_length=255)
    description: str | None = None
    template_type: str
    owner_type: str
    owner_provider_id: uuid.UUID | None = None
    owner_institution_id: uuid.UUID | None = None
    applicable_provider_types: list[str] = Field(default_factory=list)
    applicable_speciality_ids: list[uuid.UUID] = Field(default_factory=list)
    default_language: str
    supported_languages: list[str] = Field(min_length=1)
    requires_clinical_approval: bool = True


class CreateTemplateResultOut(CamelModel):
    template_id: uuid.UUID
    version_id: uuid.UUID
    version_number: int
    status: str


class UpdateTemplateRequest(CamelModel):
    name: str | None = None
    description: str | None = None
    applicable_provider_types: list[str] | None = None
    applicable_speciality_ids: list[uuid.UUID] | None = None
    supported_languages: list[str] | None = None
    requires_clinical_approval: bool | None = None
    version: int


class TemplateOut(CamelModel):
    id: uuid.UUID
    code: str
    name: str
    description: str | None
    template_type: str
    owner_type: str
    owner_provider_id: uuid.UUID | None
    owner_institution_id: uuid.UUID | None
    applicable_provider_types: list[str]
    applicable_speciality_ids: list[uuid.UUID]
    default_language: str
    supported_languages: list[str]
    requires_clinical_approval: bool
    active: bool
    current_published_version_id: uuid.UUID | None
    created_by: uuid.UUID
    created_at: datetime.datetime
    updated_at: datetime.datetime
    version: int


class PagedTemplatesOut(CamelModel):
    content: list[TemplateOut]
    page: int
    size: int
    total_elements: int
    total_pages: int


# --- Sections (spec 9) ------------------------------------------------------------


class OptionOut(CamelModel):
    id: uuid.UUID
    value_code: str
    label: dict[str, str]
    display_order: int
    score_value: float | None
    # `metadata` collides with SQLAlchemy declarative models' inherited
    # `Base.metadata` (the MetaData registry) — `ScreeningQuestionOption`'s
    # own attribute is `metadata_` (see domain/models.py) to dodge that at
    # the ORM layer, so `from_attributes=True` here must be told to read
    # `metadata_` off the ORM object while still accepting a plain
    # `metadata` key when validating from an already-assembled dict (as
    # `definition_assembly.py` produces).
    metadata: dict = Field(validation_alias=AliasChoices("metadata_", "metadata"))
    active: bool


class QuestionOut(CamelModel):
    id: uuid.UUID
    section_id: uuid.UUID
    code: str
    question_type: str
    prompt: dict[str, str]
    help_text: dict[str, str] | None
    required: bool
    display_order: int
    clinical_data_code: str | None
    answer_configuration: dict
    active: bool
    version: int
    options: list[OptionOut] = Field(default_factory=list)


class SectionOut(CamelModel):
    id: uuid.UUID
    code: str
    title: dict[str, str]
    description: dict[str, str] | None
    display_order: int
    optional: bool
    version: int
    questions: list[QuestionOut] = Field(default_factory=list)


class CreateSectionRequest(CamelModel):
    code: str = Field(min_length=1, max_length=120)
    title: dict[str, str] = Field(min_length=1)
    description: dict[str, str] | None = None
    display_order: int
    optional: bool = False


class UpdateSectionRequest(CamelModel):
    title: dict[str, str] | None = None
    description: dict[str, str] | None = None
    optional: bool | None = None
    version: int


class ReorderSectionsRequest(CamelModel):
    ordered_section_ids: list[uuid.UUID] = Field(min_length=1)


# --- Questions (spec 10) -----------------------------------------------------------


class CreateQuestionRequest(CamelModel):
    code: str = Field(min_length=1, max_length=120)
    question_type: str
    prompt: dict[str, str] = Field(min_length=1)
    help_text: dict[str, str] | None = None
    required: bool = False
    display_order: int
    clinical_data_code: str | None = None
    answer_configuration: dict = Field(default_factory=dict)


class UpdateQuestionRequest(CamelModel):
    prompt: dict[str, str] | None = None
    help_text: dict[str, str] | None = None
    required: bool | None = None
    clinical_data_code: str | None = None
    answer_configuration: dict | None = None
    active: bool | None = None
    version: int


class ReorderQuestionsRequest(CamelModel):
    ordered_question_ids: list[uuid.UUID] = Field(min_length=1)


class AddOptionRequest(CamelModel):
    value_code: str = Field(min_length=1, max_length=120)
    label: dict[str, str] = Field(min_length=1)
    display_order: int
    score_value: float | None = None
    metadata: dict = Field(default_factory=dict)


# --- Visibility rules (spec 11) ---------------------------------------------------


class AddVisibilityRuleRequest(CamelModel):
    target_type: str
    target_id: uuid.UUID
    expression: RuleConditionNode


class VisibilityRuleOut(CamelModel):
    id: uuid.UUID
    target_type: str
    target_id: uuid.UUID
    expression: dict


# --- Scoring (spec 12) -------------------------------------------------------------


class CreateScoringDimensionRequest(CamelModel):
    code: str = Field(min_length=1, max_length=120)
    name: str = Field(min_length=1, max_length=255)
    description: str | None = None
    minimum_score: float | None = None
    maximum_score: float | None = None
    aggregation_method: str = "SUM"


class ScoringAnswerMatcher(CamelModel):
    operator: str
    value: Any = None


class AddScoringRuleRequest(CamelModel):
    question_code: str
    answer_matcher: ScoringAnswerMatcher
    score: float


class ScoringRuleOut(CamelModel):
    id: uuid.UUID
    question_code: str
    answer_matcher: dict
    score: float


class ScoringDimensionOut(CamelModel):
    id: uuid.UUID
    code: str
    name: str
    description: str | None
    minimum_score: float | None
    maximum_score: float | None
    aggregation_method: str
    rules: list[ScoringRuleOut] = Field(default_factory=list)


# --- Evaluation rules (spec 13) ----------------------------------------------------


class RuleActionSchema(CamelModel):
    action_type: str
    configuration: dict = Field(default_factory=dict)


class CreateEvaluationRuleRequest(CamelModel):
    code: str = Field(min_length=1, max_length=120)
    name: str = Field(min_length=1, max_length=255)
    priority: int = 0
    rule_category: str
    stop_processing_on_match: bool = False
    conditions: RuleConditionNode
    actions: list[RuleActionSchema] = Field(min_length=1)


class RuleActionOut(CamelModel):
    id: uuid.UUID
    action_type: str
    configuration: dict
    display_order: int


class EvaluationRuleOut(CamelModel):
    id: uuid.UUID
    code: str
    name: str
    priority: int
    rule_category: str
    stop_processing_on_match: bool
    enabled: bool
    conditions: dict
    actions: list[RuleActionOut] = Field(default_factory=list)


# --- Versions (spec 8) --------------------------------------------------------------


class CloneVersionRequest(CamelModel):
    change_summary: str | None = None


class UpdateVersionContentRequest(CamelModel):
    """Not a dedicated endpoint in spec section 8 (only sections/questions/
    rules get authoring endpoints there) — added because
    `emergency_disclaimer_content` (spec 15.2's own DDL) is otherwise
    unreachable, yet full-version validation requires it non-empty
    whenever the version defines an EMERGENCY evaluation rule (spec 13.3).
    Without this, the emergency-rule feature could never actually reach
    PUBLISHED. `introduction_content`/`completion_content`/
    `estimated_completion_minutes` are exposed here too since they are
    the same kind of version-level authored content with nowhere else to
    be set.
    """

    introduction_content: dict | None = None
    completion_content: dict | None = None
    emergency_disclaimer_content: dict | None = None
    estimated_completion_minutes: int | None = None
    version: int


class SubmitReviewRequest(CamelModel):
    change_summary: str | None = None
    clinical_rationale: str | None = None


class ApproveVersionRequest(CamelModel):
    comments: str | None = None


class RejectVersionRequest(CamelModel):
    reason_code: str
    comments: str | None = None


class PublishVersionRequest(CamelModel):
    effective_from: datetime.datetime | None = None
    effective_until: datetime.datetime | None = None


class VersionSummaryOut(CamelModel):
    id: uuid.UUID
    template_id: uuid.UUID
    version_number: int
    status: str
    change_summary: str | None
    clinical_rationale: str | None
    immutable: bool
    submitted_at: datetime.datetime | None
    approved_at: datetime.datetime | None
    published_at: datetime.datetime | None
    retired_at: datetime.datetime | None
    created_by: uuid.UUID
    created_at: datetime.datetime
    updated_at: datetime.datetime
    version: int


class VersionDetailOut(CamelModel):
    id: uuid.UUID
    template_id: uuid.UUID
    version_number: int
    status: str
    change_summary: str | None
    clinical_rationale: str | None
    introduction_content: dict | None
    completion_content: dict | None
    emergency_disclaimer_content: dict | None
    estimated_completion_minutes: int | None
    effective_from: datetime.datetime | None
    effective_until: datetime.datetime | None
    immutable: bool
    created_by: uuid.UUID
    created_at: datetime.datetime
    updated_at: datetime.datetime
    version: int
    sections: list[SectionOut] = Field(default_factory=list)
    visibility_rules: list[VisibilityRuleOut] = Field(default_factory=list)
    scoring_dimensions: list[ScoringDimensionOut] = Field(default_factory=list)
    evaluation_rules: list[EvaluationRuleOut] = Field(default_factory=list)
    validation_status: ValidationResultOut


# --- Approval (spec 14) --------------------------------------------------------------


class AssignReviewerRequest(CamelModel):
    reviewer_id: uuid.UUID


class ChecklistUpdateRequest(CamelModel):
    checklist_results: dict = Field(default_factory=dict)
    comments: str | None = None


class ApprovalOut(CamelModel):
    id: uuid.UUID
    version_id: uuid.UUID
    reviewer_id: uuid.UUID
    decision: str | None
    checklist_results: dict | None
    comments: str | None
    assigned_at: datetime.datetime
    decided_at: datetime.datetime | None


class ApprovalStatusOut(CamelModel):
    version_id: uuid.UUID
    latest: ApprovalOut | None
    history: list[ApprovalOut] = Field(default_factory=list)
