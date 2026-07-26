"""Domain events published by the Screening Definitions module (spec
section 17).

Same transactional-outbox pattern as every other module: written to this
module's own `screening_definitions_event_outbox` table in the same
transaction as the business change, delivered by
`app.core.outbox.OutboxDispatcher` outside any request transaction. See
`application/outbox_dispatcher.py`.

No consumer exists yet — Agent 2/3 (the future `screening_runtime` and
`screening_evaluation` modules) are the intended readers of
`ScreeningTemplateVersionPublished` in particular, per spec acceptance
criteria #13/#14, but neither is built in this session. Events are still
written for real (never skipped) so nothing has to change when a real
consumer arrives.
"""

from __future__ import annotations


class ScreeningDefinitionEvent:
    TEMPLATE_CREATED = "ScreeningTemplateCreated"
    TEMPLATE_METADATA_UPDATED = "ScreeningTemplateMetadataUpdated"
    TEMPLATE_DEACTIVATED = "ScreeningTemplateDeactivated"

    VERSION_CREATED = "ScreeningTemplateVersionCreated"
    VERSION_CLONED = "ScreeningTemplateVersionCloned"
    DEFINITION_CHANGED = "ScreeningDefinitionChanged"
    VALIDATION_FAILED = "ScreeningTemplateValidationFailed"
    SUBMITTED_FOR_REVIEW = "ScreeningTemplateSubmittedForReview"
    APPROVED = "ScreeningTemplateApproved"
    REJECTED = "ScreeningTemplateRejected"
    VERSION_PUBLISHED = "ScreeningTemplateVersionPublished"
    VERSION_RETIRED = "ScreeningTemplateVersionRetired"
