"""Screening module port (Appointments spec section 22) and a mock
adapter standing in for it.

Whether a *service* requires pre-screening at all is already real data —
`provider_services.requires_pre_screening`, owned by the Providers module
— so Appointments reads that through
`app.modules.appointments.infrastructure.providers_adapter`, not through
this port. What's genuinely missing is the Screening module's own
questionnaire-response evaluation: whether a *specific* patient's
screening response is complete and clinically eligible for a *specific*
service. This port stands in for that one piece, the same way
`app.shared.documents` stands in for real malware scanning.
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


class MockScreeningAdapter:
    """No real questionnaire engine exists yet — every response defaults
    to "complete and eligible" unless a test explicitly registers a
    different outcome for a given `screening_response_id`, so the booking
    flow can be exercised end-to-end (including the rejection path)
    without a real Screening module.
    """

    def __init__(self) -> None:
        self._overrides: dict[uuid.UUID, ScreeningEligibility] = {}

    def register_response(self, screening_response_id: uuid.UUID, eligibility: ScreeningEligibility) -> None:
        self._overrides[screening_response_id] = eligibility

    async def validate_screening_eligibility(
        self, *, patient_id: uuid.UUID, service_id: uuid.UUID, screening_response_id: uuid.UUID | None
    ) -> ScreeningEligibility:
        if screening_response_id is None:
            return ScreeningEligibility(exists=False, completed=False, eligible=False)
        if screening_response_id in self._overrides:
            return self._overrides[screening_response_id]
        return ScreeningEligibility(exists=True, completed=True, eligible=True)


_adapter: MockScreeningAdapter | None = None


def get_screening_adapter() -> MockScreeningAdapter:
    global _adapter
    if _adapter is None:
        _adapter = MockScreeningAdapter()
    return _adapter
