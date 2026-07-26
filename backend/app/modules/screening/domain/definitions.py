"""Framework-free data contracts for the two internal interfaces Agent 3
depends on but does not implement (spec sections 18.3 "Agent 1 Definition
Interface" and 18.4 "Agent 2 Runtime Interface").

Agent 1 (template/rule authoring) and Agent 2 (patient response capture)
are separate, not-yet-built halves of the same Screening backend module
(see `agent-specs/agent-1-screening-definition-authoring.md` and
`agent-2-screening-runtime-responses.md`) — spec section 3.3 explicitly
tells Agent 3 not to implement either. These dataclasses describe the
*shape* of what those agents would hand Agent 3: a published, checksummed
evaluation definition (scoring dimensions + declarative rules) and an
immutable response snapshot. `infrastructure/definitions_adapter.py` and
`infrastructure/responses_adapter.py` provide in-memory mock
implementations of the two interfaces this module needs, the same
"narrow interface today, real implementation later" approach
`app.shared.payments.port` / `app.shared.consultation.port` already
established for Appointments' own missing dependencies.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any


@dataclass(slots=True, frozen=True)
class RuleCondition:
    """A single leaf comparison (spec section 17's "typed comparisons").

    `source_type` is one of `RuleSourceType` and `reference` names the
    question code / score dimension code / context field being read.
    `value_type` pins the expected Python type (`"number"`, `"string"`,
    `"boolean"`) — see `domain/engine.py::_coerce_and_compare` for why a
    mismatch is treated as an unsupported condition rather than silently
    coerced (spec section 23.3 "Typed comparison" test).
    """

    source_type: str
    reference: str
    operator: str
    value: Any = None
    value_type: str = "string"


@dataclass(slots=True, frozen=True)
class RuleConditionGroup:
    """A boolean AND/OR/NOT group over conditions and/or nested groups
    (spec section 17). `NOT` groups must contain exactly one child.
    """

    operator: str
    conditions: tuple[RuleCondition | RuleConditionGroup, ...] = field(default_factory=tuple)


@dataclass(slots=True, frozen=True)
class RuleAction:
    """One effect a matched rule applies (`RuleActionType`). `parameters`
    is action-specific — e.g. `{"priority": "EMERGENCY"}` for
    `SET_PRIORITY`, `{"code": "POSSIBLE_EMERGENCY", "severity": "CRITICAL"}`
    for `ADD_FLAG`.
    """

    action_type: str
    parameters: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True, frozen=True)
class EvaluationRule:
    """One declarative rule (spec section 5.3 "Rule Match", section 17).

    `priority` is the deterministic evaluation order (lower = evaluated
    earlier — spec section 4 principle 4: "Emergency rules must take
    precedence over lower-priority rules", so emergency rules are always
    authored at the lowest priority numbers). `category` is a free-text
    label persisted onto `screening_rule_matches.rule_category` (e.g.
    "EMERGENCY", "URGENT", "SCORING") for explainability, independent of
    what the rule's actions actually do.
    """

    code: str
    category: str
    priority: int
    condition: RuleConditionGroup
    actions: tuple[RuleAction, ...] = field(default_factory=tuple)
    stop_on_match: bool = False


@dataclass(slots=True, frozen=True)
class ScoringContribution:
    """One answer-to-points mapping contributing to a scoring dimension."""

    question_code: str
    match_value: Any
    points: float


@dataclass(slots=True, frozen=True)
class ScoringDimension:
    """One scoring dimension (spec section 5.2 "Score Result").

    `aggregation` is `"SUM"` (every matching contribution adds up) or
    `"MAX"` (the single highest matching contribution wins) — spec
    section 23.2's "Sum contributions" / "Maximum aggregation" tests.
    `default_score` is used when no contribution matches any answer
    (section 23.2 "No matching rules" test). `min_score`/`max_score`, when
    set, clamp the raw score (section 23.2 "Out-of-bound score" test).
    """

    code: str
    aggregation: str
    contributions: tuple[ScoringContribution, ...]
    default_score: float = 0.0
    min_score: float | None = None
    max_score: float | None = None


@dataclass(slots=True, frozen=True)
class EvaluationDefinition:
    """A published, checksummed evaluation definition (spec section 18.3).

    `default_priority`/`default_booking_eligibility` are applied when no
    rule sets them explicitly, so an evaluation with zero rule matches
    still resolves to a defined, non-arbitrary outcome rather than staying
    `UNDETERMINED` (which is reserved for genuine fail-safe paths).
    """

    version_id: uuid.UUID
    checksum: str
    engine_version: str
    scoring_dimensions: tuple[ScoringDimension, ...] = field(default_factory=tuple)
    rules: tuple[EvaluationRule, ...] = field(default_factory=tuple)
    default_priority: str = "STANDARD"
    default_booking_eligibility: str = "ALLOWED"


@dataclass(slots=True, frozen=True)
class ResponseSnapshot:
    """An immutable submitted response snapshot (spec section 18.4,
    Agent 2's own output). `expected_definition_checksum` is the checksum
    Agent 2 recorded as "in effect" when the patient submitted — compared
    against Agent 1's *current* checksum for the same version at
    evaluation time (spec section 7 "Verify definition checksum/version").
    """

    snapshot_id: uuid.UUID
    template_version_id: uuid.UUID
    patient_id: uuid.UUID
    answers: dict[str, Any]
    expected_definition_checksum: str | None = None
    dependant_id: uuid.UUID | None = None
