"""Pharmacy operational profile lifecycle: creation after onboarding
approval (module responsibility list, spec section 1), self-service
update (11.2), and status transitions (7.1-7.3) driven by suspension/
reinstatement or back-office action (16.3).

`create_operational_pharmacy` is idempotent on `onboarding_application_id`
(spec's own uniqueness constraint on that column), same "return the
existing record rather than duplicate" pattern as
`app.modules.providers.application.profile_service.ProfileService.create_provider`.
There is no dedicated public API for this in spec section 11 — see
`infrastructure/onboarding_adapter.py`'s docstring for why the trigger
(Onboarding's outbox dispatcher) isn't wired to call it automatically yet.
"""

from __future__ import annotations

import datetime
import uuid

from app.modules.pharmacies.domain.events import PharmacyEvent
from app.modules.pharmacies.domain.exceptions import PharmacyError
from app.modules.pharmacies.domain.models import Pharmacy
from app.modules.pharmacies.domain.repositories import OutboxRepository, PharmacyRepository

_EDITABLE_SELF_FIELDS = {
    "trading_name",
    "customer_support_email",
    "customer_support_number",
    "marketplace_description",
}

_ACTIVE_OPERATIONAL_STATUSES = {"ACTIVE"}


class PharmacyProfileService:
    def __init__(self, pharmacy_repo: PharmacyRepository, outbox_repo: OutboxRepository) -> None:
        self._pharmacies = pharmacy_repo
        self._outbox = outbox_repo

    async def create_operational_pharmacy(
        self,
        *,
        onboarding_application_id: uuid.UUID,
        onboarding_approval_reference: str,
        legal_name: str,
        trading_name: str,
        country_code: str,
        registration_number: str | None,
        licence_number: str | None,
        regulatory_snapshot: dict,
        verification_status: str = "VERIFIED",
        approval_valid_until: datetime.datetime | None = None,
    ) -> Pharmacy:
        existing = await self._pharmacies.get_by_onboarding_application_id(onboarding_application_id)
        if existing is not None:
            return existing

        pharmacy = Pharmacy(
            onboarding_application_id=onboarding_application_id,
            onboarding_approval_reference=onboarding_approval_reference,
            legal_name=legal_name,
            trading_name=trading_name,
            country_code=country_code,
            registration_number=registration_number,
            licence_number=licence_number,
            verification_status=verification_status,
            operational_status="DRAFT",
            marketplace_status="UNPUBLISHED",
            regulatory_snapshot=regulatory_snapshot,
        )
        await self._pharmacies.add(pharmacy)
        await self._outbox.enqueue(
            PharmacyEvent.PROFILE_CREATED,
            {"pharmacyId": str(pharmacy.id), "onboardingApplicationId": str(onboarding_application_id)},
            aggregate_id=pharmacy.id,
            aggregate_type="Pharmacy",
        )
        return pharmacy

    async def get_pharmacy(self, pharmacy_id: uuid.UUID) -> Pharmacy:
        pharmacy = await self._pharmacies.get_by_id(pharmacy_id)
        if pharmacy is None:
            raise PharmacyError.for_code("PHARMACY_NOT_FOUND")
        return pharmacy

    async def update_profile(
        self, pharmacy: Pharmacy, *, updates: dict, expected_version: int
    ) -> tuple[Pharmacy, bool]:
        if pharmacy.version != expected_version:
            raise PharmacyError.for_code("PHARMACY_VERSION_CONFLICT")

        changed = False
        for field, value in updates.items():
            if field not in _EDITABLE_SELF_FIELDS or value is None:
                continue
            if getattr(pharmacy, field) != value:
                setattr(pharmacy, field, value)
                changed = True
        return pharmacy, changed

    async def activate_pharmacy(
        self, pharmacy: Pharmacy, *, approval_reference: str, now: datetime.datetime
    ) -> Pharmacy:
        pharmacy.operational_status = "ACTIVE"
        pharmacy.verification_status = "VERIFIED"
        pharmacy.onboarding_approval_reference = approval_reference or pharmacy.onboarding_approval_reference
        pharmacy.activated_at = now
        await self._outbox.enqueue(
            PharmacyEvent.ACTIVATED,
            {"pharmacyId": str(pharmacy.id)},
            aggregate_id=pharmacy.id,
            aggregate_type="Pharmacy",
        )
        return pharmacy

    async def suspend_pharmacy(
        self, pharmacy: Pharmacy, *, reason_code: str, now: datetime.datetime, comments: str | None = None
    ) -> Pharmacy:
        pharmacy.operational_status = "SUSPENDED"
        pharmacy.verification_status = "SUSPENDED"
        pharmacy.suspended_at = now
        await self._outbox.enqueue(
            PharmacyEvent.SUSPENDED,
            {"pharmacyId": str(pharmacy.id), "reasonCode": reason_code, "comments": comments},
            aggregate_id=pharmacy.id,
            aggregate_type="Pharmacy",
        )
        return pharmacy

    async def reinstate_pharmacy(
        self, pharmacy: Pharmacy, *, approval_reference: str, comments: str | None = None
    ) -> Pharmacy:
        pharmacy.operational_status = "ACTIVE"
        pharmacy.verification_status = "VERIFIED"
        pharmacy.suspended_at = None
        pharmacy.onboarding_approval_reference = approval_reference or pharmacy.onboarding_approval_reference
        await self._outbox.enqueue(
            PharmacyEvent.REINSTATED,
            {"pharmacyId": str(pharmacy.id), "comments": comments},
            aggregate_id=pharmacy.id,
            aggregate_type="Pharmacy",
        )
        return pharmacy

    async def publish_marketplace(self, pharmacy: Pharmacy) -> Pharmacy:
        if pharmacy.operational_status not in _ACTIVE_OPERATIONAL_STATUSES:
            raise PharmacyError.for_code("PHARMACY_NOT_ACTIVE")
        pharmacy.marketplace_status = "PUBLISHED"
        await self._outbox.enqueue(
            PharmacyEvent.MARKETPLACE_PUBLISHED,
            {"pharmacyId": str(pharmacy.id)},
            aggregate_id=pharmacy.id,
            aggregate_type="Pharmacy",
        )
        return pharmacy

    async def hide_marketplace(self, pharmacy: Pharmacy, *, reason_code: str | None = None) -> Pharmacy:
        pharmacy.marketplace_status = "HIDDEN"
        await self._outbox.enqueue(
            PharmacyEvent.MARKETPLACE_HIDDEN,
            {"pharmacyId": str(pharmacy.id), "reasonCode": reason_code},
            aggregate_id=pharmacy.id,
            aggregate_type="Pharmacy",
        )
        return pharmacy

    async def is_pharmacy_tradeable(self, pharmacy: Pharmacy) -> bool:
        return pharmacy.operational_status == "ACTIVE" and pharmacy.verification_status in {
            "VERIFIED",
            "CONDITIONALLY_VERIFIED",
        }

    async def search(self, **kwargs) -> tuple[list[Pharmacy], int]:
        return await self._pharmacies.search(**kwargs)
