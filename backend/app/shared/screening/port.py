"""Screening module port for the booking eligibility gate (Appointments
spec section 22).

Whether a *service* requires pre-screening at all is already real data —
`provider_services.requires_pre_screening`, owned by the Providers module
— so Appointments reads that through
`app.modules.appointments.infrastructure.providers_adapter`, not through
this port. What this port covers is the other half: whether a *specific*
patient's screening response is complete and clinically eligible for a
*specific* service.

**This port is no longer mocked.** The only implementation is
`app.modules.appointments.infrastructure.screening_adapter.AppointmentsScreeningAdapter`,
which answers from the Screening module's real `screening_evaluations`
rows. The former `MockScreeningAdapter` defaulted every unregistered
`screening_response_id` to "complete and eligible", which made the gate a
no-op for any caller that supplied an arbitrary UUID; it was removed
rather than left available, so it cannot be re-wired by accident. Tests
that need a specific verdict create the corresponding evaluation row (see
`tests/conftest.py::make_screening_evaluation`).

Only the dataclass and Protocol live here now, so that
`app.modules.appointments.application.booking_service` depends on a
shared contract rather than importing another module's infrastructure
directly.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Protocol


@dataclass(slots=True)
class ScreeningEligibility:
    exists: bool
    completed: bool
    eligible: bool
    emergency_flagged: bool = False


class ScreeningPort(Protocol):
    async def validate_screening_eligibility(
        self, *, patient_id: uuid.UUID, service_id: uuid.UUID, screening_response_id: uuid.UUID | None
    ) -> ScreeningEligibility: ...
