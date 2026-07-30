"""Advisory-target calculation APIs (Nutrition spec 13.7, 13.8).

Two prefixes, deliberately: creating and listing calculations is
engagement-scoped (`/nutrition/engagements/{id}/calculations`, spec 13.7),
while acting on one is addressed by its own id
(`/nutrition/calculations/{id}`, spec 13.8) — which is the spec's own
shape, and the right one, since a calculation id is globally unique and its
engagement is recoverable from the record.

Object-level authorisation is the calculation's *engagement*, resolved
inside `NutritionCalculationService` (`application/access.py`), not the
permission code — same two-layer model as the rest of this module: the
permission decides whether this role may ever call the endpoint, the
engagement decides whether this particular record is theirs. So a
calculation belonging to another nutritionist's engagement returns 404, not
403, per spec section 26's non-enumeration rule.
"""

from __future__ import annotations

import datetime
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.core.envelope import ErrorEnvelope, success
from app.modules.identity.api.deps import CurrentAuth
from app.modules.identity.domain.enums import PermissionCode
from app.modules.nutrition.api.deps import (
    CurrentProviderId,
    DbSession,
    get_calculation_service,
    require_permission,
)
from app.modules.nutrition.api.dto import calculation_out
from app.modules.nutrition.application.calculation_service import NutritionCalculationService
from app.modules.nutrition.application.schemas import CalculateRequest, ReviewCalculationRequest

engagement_router = APIRouter(
    prefix="/nutrition/engagements", tags=["Nutrition — Calculations"], responses={401: {"model": ErrorEnvelope}}
)
calculation_router = APIRouter(
    prefix="/nutrition/calculations", tags=["Nutrition — Calculations"], responses={401: {"model": ErrorEnvelope}}
)

ServiceDep = Annotated[NutritionCalculationService, Depends(get_calculation_service)]


@engagement_router.post("/{engagement_id}/calculations", summary="Calculate an advisory target")
async def create_calculation(
    engagement_id: uuid.UUID,
    body: CalculateRequest,
    auth: CurrentAuth,
    db: DbSession,
    service: ServiceDep,
):
    """Spec 13.7.

    A calculation that can't complete (a missing weight, an unknown sex for
    a sex-specific formula) still returns 200 with a stored
    `NOT_CALCULABLE` record rather than an error: spec 21.6 requires missing
    inputs to produce `NOT_CALCULABLE` and never zero, and the *attempt* is
    itself auditable information. `result_snapshot.missingInputs` names what
    was absent. Only client-fixable problems — an unapproved method, an
    unsupported calculation type — are errors.
    """
    require_permission(auth, PermissionCode.NUTRITION_ENGAGEMENT_UPDATE_SELF.value)
    record = await service.calculate(
        engagement_id,
        actor_user_id=auth.user.id,
        calculation_type=body.calculation_type,
        method=body.method,
        input_measurement_ids=body.input_measurement_ids,
        age_years=body.age_years,
        biological_sex=body.biological_sex,
        activity_factor=body.activity_factor,
        goal_energy_adjustment_kcal=body.goal_energy_adjustment_kcal,
        grams_per_kg=body.grams_per_kg,
        millilitres_per_kg=body.millilitres_per_kg,
        now=datetime.datetime.now(datetime.UTC),
    )
    await db.flush()
    return success(calculation_out(record).model_dump(by_alias=True, mode="json"))


@engagement_router.get("/{engagement_id}/calculations", summary="List calculations for an engagement")
async def list_calculations(
    engagement_id: uuid.UUID,
    auth: CurrentAuth,
    service: ServiceDep,
    calculation_type: Annotated[str | None, Query(alias="calculationType")] = None,
):
    require_permission(auth, PermissionCode.NUTRITION_ENGAGEMENT_READ_SELF.value)
    rows = await service.list_for_engagement(
        engagement_id, actor_user_id=auth.user.id, calculation_type=calculation_type
    )
    return success({"items": [calculation_out(r).model_dump(by_alias=True, mode="json") for r in rows]})


@engagement_router.get(
    "/{engagement_id}/calculations/macro-reconciliation", summary="Check macro-energy reconciliation"
)
async def macro_reconciliation(engagement_id: uuid.UUID, auth: CurrentAuth, service: ServiceDep):
    """Spec 21.6's "macro-energy reconciliation must meet a configured
    decimal tolerance", as a report rather than a gate.

    The residual is zero by construction — `FAT_TARGET` is derived from the
    energy left after protein and carbohydrate — *unless* the fat safety
    clamp fired, which is exactly the case worth surfacing to the
    nutritionist before they build a plan on these targets.
    """
    require_permission(auth, PermissionCode.NUTRITION_ENGAGEMENT_READ_SELF.value)
    return success(await service.macro_reconciliation(engagement_id, actor_user_id=auth.user.id))


@calculation_router.get("/{calculation_id}", summary="Get a calculation record")
async def get_calculation(calculation_id: uuid.UUID, auth: CurrentAuth, service: ServiceDep):
    require_permission(auth, PermissionCode.NUTRITION_ENGAGEMENT_READ_SELF.value)
    record = await service.get_for_actor(calculation_id, actor_user_id=auth.user.id)
    return success(calculation_out(record).model_dump(by_alias=True, mode="json"))


@calculation_router.post("/{calculation_id}/review", summary="Review or override a calculation")
async def review_calculation(
    calculation_id: uuid.UUID,
    body: ReviewCalculationRequest,
    auth: CurrentAuth,
    provider_id: CurrentProviderId,
    db: DbSession,
    service: ServiceDep,
):
    """Spec 13.8. `ACCEPT`, `ACCEPT_WITH_OVERRIDE`, or `REJECT`.

    An override must still pass the formula's safety range — spec 21.6's
    "manual targets must still pass safety thresholds". An out-of-range
    override is refused (422) rather than clamped: quietly clamping an
    explicit professional instruction would leave them believing a number
    they never chose is in force.
    """
    require_permission(auth, PermissionCode.NUTRITION_CALCULATION_REVIEW_SELF.value)
    record = await service.review(
        calculation_id,
        actor_user_id=auth.user.id,
        reviewer_provider_id=provider_id,
        decision=body.decision,
        override_value=body.override_result.value if body.override_result else None,
        override_unit_code=body.override_result.unit if body.override_result else None,
        override_reason_code=body.reason_code,
        rationale=body.reason,
        now=datetime.datetime.now(datetime.UTC),
    )
    await db.flush()
    return success(calculation_out(record).model_dump(by_alias=True, mode="json"))


@calculation_router.post("/{calculation_id}/reproduce", summary="Reproduce a calculation from its stored inputs")
async def reproduce_calculation(calculation_id: uuid.UUID, auth: CurrentAuth, service: ServiceDep):
    """Spec 19.6's `reproduceCalculation`, and the check behind spec 31.8's
    "reproduction from the stored snapshot yields the same result".

    A `POST` despite writing nothing: it re-executes a formula, which is an
    action rather than a resource, and it needs no body. A mismatch is a 409
    `NUTRITION_CALCULATION_NOT_REPRODUCIBLE` carrying both numbers — that
    means a formula body changed without its version being bumped, which is
    a code defect worth failing loudly on.
    """
    require_permission(auth, PermissionCode.NUTRITION_ENGAGEMENT_READ_SELF.value)
    record, outcome = await service.reproduce(calculation_id, actor_user_id=auth.user.id)
    return success(
        {
            "calculationId": str(record.id),
            "reproducible": True,
            "formulaCode": record.formula_code,
            "formulaVersion": record.formula_version,
            "policyVersion": record.policy_version,
            "recomputed": outcome.result_snapshot(),
        }
    )
