"""Progress calculation (spec section 12.1: "Progress should be calculated
from currently visible questions, not all definition questions").
"""

from __future__ import annotations

from dataclasses import dataclass, field

from app.shared.screening_definitions.port import PublishedDefinition


@dataclass(slots=True)
class ProgressSnapshot:
    visible_question_count: int
    answered_visible_question_count: int
    required_visible_question_count: int
    answered_required_question_count: int
    missing_required_question_codes: list[str] = field(default_factory=list)
    progress_percentage: int = 0
    ready_to_submit: bool = False


def compute_progress(
    definition: PublishedDefinition, question_visible: dict[str, bool], answered_codes: set[str]
) -> ProgressSnapshot:
    visible_questions = [q for q in definition.questions if question_visible.get(q.code, False)]
    answered_visible = [q for q in visible_questions if q.code in answered_codes]
    required_visible = [q for q in visible_questions if q.required]
    answered_required = [q for q in required_visible if q.code in answered_codes]
    missing_required = [q.code for q in required_visible if q.code not in answered_codes]

    visible_count = len(visible_questions)
    percentage = round((len(answered_visible) / visible_count) * 100) if visible_count else 100

    return ProgressSnapshot(
        visible_question_count=visible_count,
        answered_visible_question_count=len(answered_visible),
        required_visible_question_count=len(required_visible),
        answered_required_question_count=len(answered_required),
        missing_required_question_codes=missing_required,
        progress_percentage=percentage,
        ready_to_submit=not missing_required,
    )
