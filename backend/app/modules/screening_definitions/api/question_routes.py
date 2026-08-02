"""Question and question-option authoring within a version (spec section
10).
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends

from app.core.envelope import ErrorEnvelope, success
from app.modules.screening_definitions.api.access import require_template_write_access
from app.modules.screening_definitions.api.deps import (
    CurrentAuth,
    DbSession,
    flush_and_refresh,
    get_question_service,
    get_section_service,
    get_template_service,
    get_version_service,
)
from app.modules.screening_definitions.application.question_service import QuestionService
from app.modules.screening_definitions.application.schemas import (
    AddOptionRequest,
    CreateQuestionRequest,
    OptionOut,
    QuestionOut,
    ReorderQuestionsRequest,
    UpdateQuestionRequest,
)
from app.modules.screening_definitions.application.section_service import SectionService
from app.modules.screening_definitions.application.template_service import TemplateService
from app.modules.screening_definitions.application.version_service import VersionService

router = APIRouter(
    prefix="/screening-definitions",
    tags=["Screening Definitions — Questions"],
    responses={401: {"model": ErrorEnvelope}, 403: {"model": ErrorEnvelope}},
)


def _out(question) -> dict:
    return QuestionOut.model_validate(question, from_attributes=True).model_dump(by_alias=True, mode="json")


def _option_out(option) -> dict:
    return OptionOut.model_validate(option, from_attributes=True).model_dump(by_alias=True, mode="json")


async def _require_write_for_version(
    auth: CurrentAuth,
    db: DbSession,
    template_service: TemplateService,
    version_service: VersionService,
    version_id: uuid.UUID,
) -> None:
    version = await version_service.get_version(version_id)
    template = await template_service.get_template(version.template_id)
    await require_template_write_access(auth, db, template)


@router.post("/sections/{section_id}/questions", summary="Add a question to a section")
async def add_question(
    section_id: uuid.UUID,
    body: CreateQuestionRequest,
    auth: CurrentAuth,
    db: DbSession,
    template_service: Annotated[TemplateService, Depends(get_template_service)],
    version_service: Annotated[VersionService, Depends(get_version_service)],
    section_service: Annotated[SectionService, Depends(get_section_service)],
    service: Annotated[QuestionService, Depends(get_question_service)],
):
    section = await section_service.get_section(section_id)
    await _require_write_for_version(auth, db, template_service, version_service, section.version_id)
    question = await service.add_question(
        section_id,
        code=body.code,
        question_type=body.question_type,
        prompt=body.prompt,
        help_text=body.help_text,
        required=body.required,
        display_order=body.display_order,
        clinical_data_code=body.clinical_data_code,
        answer_configuration=body.answer_configuration,
    )
    await flush_and_refresh(db, question)
    return success(_out(question))


@router.patch("/questions/{question_id}", summary="Update a question")
async def update_question(
    question_id: uuid.UUID,
    body: UpdateQuestionRequest,
    auth: CurrentAuth,
    db: DbSession,
    template_service: Annotated[TemplateService, Depends(get_template_service)],
    version_service: Annotated[VersionService, Depends(get_version_service)],
    service: Annotated[QuestionService, Depends(get_question_service)],
):
    question = await service.get_question(question_id)
    await _require_write_for_version(auth, db, template_service, version_service, question.version_id)
    updates = body.model_dump(exclude={"version"}, exclude_unset=True)
    question = await service.update_question(question_id, updates=updates, expected_version=body.version)
    await flush_and_refresh(db, question)
    return success(_out(question))


@router.put("/sections/{section_id}/questions/order", summary="Reorder questions within a section")
async def reorder_questions(
    section_id: uuid.UUID,
    body: ReorderQuestionsRequest,
    auth: CurrentAuth,
    db: DbSession,
    template_service: Annotated[TemplateService, Depends(get_template_service)],
    version_service: Annotated[VersionService, Depends(get_version_service)],
    section_service: Annotated[SectionService, Depends(get_section_service)],
    service: Annotated[QuestionService, Depends(get_question_service)],
):
    section = await section_service.get_section(section_id)
    await _require_write_for_version(auth, db, template_service, version_service, section.version_id)
    questions = await service.reorder_questions(section_id, ordered_question_ids=body.ordered_question_ids)
    await flush_and_refresh(db, *questions)
    return success([_out(q) for q in questions])


@router.delete("/questions/{question_id}", summary="Delete a question")
async def delete_question(
    question_id: uuid.UUID,
    auth: CurrentAuth,
    db: DbSession,
    template_service: Annotated[TemplateService, Depends(get_template_service)],
    version_service: Annotated[VersionService, Depends(get_version_service)],
    service: Annotated[QuestionService, Depends(get_question_service)],
):
    question = await service.get_question(question_id)
    await _require_write_for_version(auth, db, template_service, version_service, question.version_id)
    await service.delete_question(question_id)
    return success({"deleted": True})


@router.post("/questions/{question_id}/options", summary="Add an option to a question")
async def add_option(
    question_id: uuid.UUID,
    body: AddOptionRequest,
    auth: CurrentAuth,
    db: DbSession,
    template_service: Annotated[TemplateService, Depends(get_template_service)],
    version_service: Annotated[VersionService, Depends(get_version_service)],
    service: Annotated[QuestionService, Depends(get_question_service)],
):
    question = await service.get_question(question_id)
    await _require_write_for_version(auth, db, template_service, version_service, question.version_id)
    option = await service.add_option(
        question_id,
        value_code=body.value_code,
        label=body.label,
        display_order=body.display_order,
        score_value=body.score_value,
        metadata=body.metadata,
    )
    await flush_and_refresh(db, option)
    return success(_option_out(option))
