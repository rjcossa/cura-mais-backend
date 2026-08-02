"""Onboarding module integration (spec section 25.3) — constructed fresh
per call site, same idiom as every other cross-module adapter in this
codebase (`app.modules.appointments.infrastructure.providers_adapter` is
the precedent this follows).

Wraps `app.modules.onboarding.application.onboarding_ports.OnboardingQueryService`
for read-only status checks (used wherever this module needs to confirm an
application is approved without duplicating Onboarding's state machine).

The write path — actually creating/activating/suspending/reinstating a
`Pharmacy` record in response to Onboarding's approval decision — is
`app.modules.pharmacies.infrastructure.pharmacy_port_adapter.PharmacyPortAdapter`,
wired into `app.modules.onboarding.application.outbox_dispatcher` so
`applicant_type == "PHARMACY"` approvals reach this module automatically
instead of the `app.shared.institution.port` mock (which HOSPITAL/CLINIC
still use, since neither has a real module yet).
"""

from __future__ import annotations

import uuid

from app.modules.onboarding.application.onboarding_ports import OnboardingQueryService


class OnboardingAdapter:
    def __init__(self, query_service: OnboardingQueryService) -> None:
        self._query = query_service

    async def is_pharmacy_application_approved(self, application_id: uuid.UUID) -> bool:
        application = await self._query.get_application(application_id)
        return (
            application is not None
            and application.applicant_type == "PHARMACY"
            and application.status
            in {
                "APPROVED",
                "CONDITIONALLY_APPROVED",
            }
        )

    async def get_approval_validity(self, application_id: uuid.UUID):
        application = await self._query.get_application(application_id)
        return application.approval_valid_until if application else None
