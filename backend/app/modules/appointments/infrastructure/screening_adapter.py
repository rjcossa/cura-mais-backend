"""Real Screening integration for the booking eligibility gate
(Appointments spec section 22), replacing `app.shared.screening.port`'s
`MockScreeningAdapter`.

Why this exists
---------------
The mock defaulted **every** unregistered `screening_response_id` to
"complete and eligible". Because `BookingService` only consults the port when
`service.requires_pre_screening` is true, that made the pre-screening gate a
no-op in production: any caller who supplied an arbitrary UUID — or one
belonging to a different patient — passed the check. This adapter answers the
same question from real evaluation state instead.

What backs each field
---------------------
`screening_response_id` is a `screening_runtime` response-snapshot id. The
Screening (evaluation) module writes exactly one `current` evaluation per
snapshot (`ux_screening_current_evaluation`), and that row already carries the
verdict this port needs:

- `exists`            — a current evaluation exists for the snapshot **and**
                        belongs to this patient.
- `completed`         — `status == 'COMPLETED'`. `PENDING`/`PROCESSING` mean
                        the engine has not finished; `FAILED` and
                        `REQUIRES_MANUAL_REVIEW` are explicitly not "done".
- `eligible`          — `booking_eligibility == 'ALLOWED'`. `REVIEW_REQUIRED`
                        blocks booking until a provider review resolves it to
                        `ALLOWED` (the review service rewrites this column);
                        `BLOCKED` and `UNDETERMINED` block outright.
- `emergency_flagged` — `overall_priority == 'EMERGENCY'`.

Ownership and scope checks
--------------------------
Two mismatches are deliberately reported as `exists=False` rather than as a
distinct error, so the caller raises `APPOINTMENT_SCREENING_REQUIRED` and
reveals nothing about screenings the booker cannot see (the same
404-not-403 enumeration-resistance rule the API layer follows):

- the evaluation belongs to another patient;
- the evaluation was scoped to a *different* service. A `NULL` `service_id`
  means the screening was not service-scoped, which stays acceptable for any
  service — this is the common case for general pre-consultation screenings.

Constructed fresh per call site with the caller's `AsyncSession`, never as a
module-level singleton — same rule as `providers_adapter.py` next to it.
"""

from __future__ import annotations

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.screening.infrastructure.repositories import SqlAlchemyEvaluationRepository
from app.shared.screening.port import ScreeningEligibility

_NOT_FOUND = ScreeningEligibility(exists=False, completed=False, eligible=False)


class AppointmentsScreeningAdapter:
    def __init__(self, session: AsyncSession) -> None:
        self._evaluations = SqlAlchemyEvaluationRepository(session)

    async def validate_screening_eligibility(
        self, *, patient_id: uuid.UUID, service_id: uuid.UUID, screening_response_id: uuid.UUID | None
    ) -> ScreeningEligibility:
        if screening_response_id is None:
            return _NOT_FOUND

        evaluation = await self._evaluations.get_current_by_snapshot(screening_response_id)
        if evaluation is None:
            return _NOT_FOUND
        if evaluation.patient_id != patient_id:
            return _NOT_FOUND
        if evaluation.service_id is not None and evaluation.service_id != service_id:
            return _NOT_FOUND

        return ScreeningEligibility(
            exists=True,
            completed=evaluation.status == "COMPLETED",
            eligible=evaluation.booking_eligibility == "ALLOWED",
            emergency_flagged=evaluation.overall_priority == "EMERGENCY",
        )
