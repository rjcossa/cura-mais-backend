"""Shared precondition guards used by every mutating application service.

The single mechanism behind "published versions are immutable even for
administrators" (acceptance criterion #6): every section/question/option/
visibility-rule/scoring/evaluation-rule mutation calls
`ensure_version_editable` first, so there is exactly one place that
encodes which version statuses may still be changed.
"""

from __future__ import annotations

from app.modules.screening_definitions.domain.enums import EDITABLE_VERSION_STATUSES
from app.modules.screening_definitions.domain.exceptions import ScreeningDefinitionError
from app.modules.screening_definitions.domain.models import ScreeningTemplateVersion


def ensure_version_editable(version: ScreeningTemplateVersion) -> None:
    if version.status not in EDITABLE_VERSION_STATUSES:
        raise ScreeningDefinitionError.for_code("SCREENING_VERSION_NOT_EDITABLE")
