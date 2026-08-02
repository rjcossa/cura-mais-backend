"""Real activation port for Onboarding to call on `PHARMACY` applicant-type
approval/suspension/reinstatement — constructed fresh per call site, same
idiom as `app.modules.providers.infrastructure.provider_port_adapter.ProviderPortAdapter`,
which this mirrors.

Unlike `ProviderPortAdapter` (where Identity creates the `Provider` row at
*registration* time, so the adapter only ever activates/suspends/reinstates
an existing record), a `PHARMACY` applicant has no equivalent early
creation point — institutional applicants don't "register" as a user the
way a doctor/nutritionist does. So `create_and_activate_pharmacy` does both
steps: it creates the operational `Pharmacy` row (idempotent on
`onboarding_application_id`, same guard `PharmacyProfileService` already
provides) from the application's submitted section data, then activates
it, in one call triggered by Onboarding's `ACTIVATE` post-approval action.

Field extraction reads the `INSTITUTION_INFORMATION` and
`REGULATORY_LICENCES` sections (spec's own required sections for
`PHARMACY`, see `onboarding/application/section_definitions.py`).
`legalName`/`registrationNumber` (`INSTITUTION_INFORMATION`) and
`licenceNumber` (`REGULATORY_LICENCES`) are required fields there, so
Onboarding's own "all required checks successful" approval gate
(`decision_service.py`) guarantees they're present by the time this runs.

`tradingName` and a country code are not on that required-fields list, and
there's no dedicated country column anywhere in Onboarding's schema — the
existing `PERSONAL_INFORMATION.address` convention (see
`tests.conftest.DOCTOR_SECTION_PAYLOADS`) is a free-text string, not a
structured object, so a country can't reliably be parsed out of it either.
This reads a top-level `countryCode` key from `INSTITUTION_INFORMATION`
(a field pharmacy-application submitters need to additionally provide,
since a real Pharmacy record cannot exist without one) and raises a clear,
retryable error rather than guessing a jurisdiction if it's absent — an
outbox delivery exception here is caught and retried per-row by
`app.core.outbox.OutboxDispatcher`, not fatal to the poller, so failing
loud on genuinely missing data is safe.
"""

from __future__ import annotations

import datetime
import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.onboarding.infrastructure.repositories import SqlAlchemyApplicationRepository
from app.modules.pharmacies.application.pharmacy_profile_service import PharmacyProfileService
from app.modules.pharmacies.domain.exceptions import PharmacyError
from app.modules.pharmacies.domain.models import Pharmacy
from app.modules.pharmacies.infrastructure.repositories import (
    SqlAlchemyOutboxRepository,
    SqlAlchemyPharmacyRepository,
)

_INSTITUTION_INFORMATION_SECTION = "INSTITUTION_INFORMATION"
_REGULATORY_LICENCES_SECTION = "REGULATORY_LICENCES"


class PharmacyPortAdapter:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._applications = SqlAlchemyApplicationRepository(session)
        self._pharmacy_repo = SqlAlchemyPharmacyRepository(session)
        self._profile = PharmacyProfileService(self._pharmacy_repo, SqlAlchemyOutboxRepository(session))

    async def create_and_activate_pharmacy(self, application_id: uuid.UUID, *, approval_reference: str) -> Pharmacy:
        application = await self._applications.get_by_id(application_id)
        if application is None:
            raise PharmacyError.for_code("PHARMACY_NOT_FOUND", f"No onboarding application {application_id} exists.")

        institution_section = await self._applications.get_section(application_id, _INSTITUTION_INFORMATION_SECTION)
        institution_data = (institution_section.data if institution_section else None) or {}
        licence_section = await self._applications.get_section(application_id, _REGULATORY_LICENCES_SECTION)
        licence_data = (licence_section.data if licence_section else None) or {}

        legal_name = institution_data.get("legalName")
        if not legal_name:
            raise PharmacyError.for_code(
                "PHARMACY_ONBOARDING_DATA_INCOMPLETE",
                f"Application {application_id}'s INSTITUTION_INFORMATION section is missing legalName.",
            )
        country_code = institution_data.get("countryCode")
        if not country_code:
            raise PharmacyError.for_code(
                "PHARMACY_ONBOARDING_DATA_INCOMPLETE",
                f"Application {application_id} has no derivable country code for the pharmacy.",
            )

        pharmacy = await self._profile.create_operational_pharmacy(
            onboarding_application_id=application_id,
            onboarding_approval_reference=approval_reference,
            legal_name=legal_name,
            trading_name=institution_data.get("tradingName") or legal_name,
            country_code=country_code,
            registration_number=institution_data.get("registrationNumber"),
            licence_number=licence_data.get("licenceNumber"),
            regulatory_snapshot={
                "applicationNumber": application.application_number,
                "institutionInformation": institution_data,
                "regulatoryLicences": licence_data,
            },
            approval_valid_until=application.approval_valid_until,
        )
        if pharmacy.operational_status != "ACTIVE":
            await self._profile.activate_pharmacy(
                pharmacy, approval_reference=approval_reference, now=datetime.datetime.now(datetime.UTC)
            )
        return pharmacy

    async def suspend_pharmacy(self, application_id: uuid.UUID, *, reason: str) -> None:
        pharmacy = await self._require_by_application_id(application_id)
        await self._profile.suspend_pharmacy(pharmacy, reason_code=reason, now=datetime.datetime.now(datetime.UTC))

    async def reinstate_pharmacy(self, application_id: uuid.UUID, *, approval_reference: str) -> None:
        pharmacy = await self._require_by_application_id(application_id)
        await self._profile.reinstate_pharmacy(pharmacy, approval_reference=approval_reference)

    async def _require_by_application_id(self, application_id: uuid.UUID) -> Pharmacy:
        pharmacy = await self._pharmacy_repo.get_by_onboarding_application_id(application_id)
        if pharmacy is None:
            raise PharmacyError.for_code(
                "PHARMACY_NOT_FOUND", f"No pharmacy record exists for application {application_id}."
            )
        return pharmacy
