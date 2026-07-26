"""Observation endpoints (spec section 17.3)."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends

from app.core.envelope import success
from app.core.exceptions import PermissionDeniedError
from app.modules.consultations.api.deps import CurrentAuth, CurrentProviderId, get_observation_service
from app.modules.consultations.application.observation_service import ObservationService
from app.modules.consultations.application.schemas import AddObservationRequest, ObservationOut

router = APIRouter(prefix="/provider/consultations", tags=["Consultations"])


def _to_out(o) -> dict:
    return ObservationOut(
        id=o.id,
        code_system=o.code_system,
        code=o.code,
        display=o.display,
        value_type=o.value_type,
        numeric_value=float(o.numeric_value) if o.numeric_value is not None else None,
        text_value=o.text_value,
        boolean_value=o.boolean_value,
        coded_value=o.coded_value,
        unit_code=o.unit_code,
        source=o.source,
        source_reference=o.source_reference,
        measured_at=o.measured_at,
    ).model_dump(by_alias=True, mode="json")


@router.post("/{consultation_id}/observations", summary="Add observation")
async def add_observation(
    consultation_id: uuid.UUID,
    body: AddObservationRequest,
    provider_id: CurrentProviderId,
    auth: CurrentAuth,
    service: ObservationService = Depends(get_observation_service),
):
    if "CONSULTATION_OBSERVATION_MANAGE_ASSIGNED" not in auth.claims.permissions:
        raise PermissionDeniedError()
    observation = await service.add(
        consultation_id,
        provider_id=provider_id,
        code_system=body.code_system,
        code_system_version=body.code_system_version,
        code=body.code,
        display=body.display,
        value_type=body.value_type,
        numeric_value=body.numeric_value,
        text_value=body.text_value,
        boolean_value=body.boolean_value,
        coded_value=body.coded_value,
        unit_code=body.unit_code,
        source=body.source,
        source_reference=body.source_reference,
        measured_at=body.measured_at,
    )
    return success(_to_out(observation))


@router.get("/{consultation_id}/observations", summary="List structured observations")
async def list_observations(
    consultation_id: uuid.UUID,
    auth: CurrentAuth,
    provider_id: CurrentProviderId,
    service: ObservationService = Depends(get_observation_service),
):
    if "CONSULTATION_OBSERVATION_MANAGE_ASSIGNED" not in auth.claims.permissions:
        raise PermissionDeniedError()
    observations = await service.list_for_consultation(consultation_id)
    return success([_to_out(o) for o in observations])
