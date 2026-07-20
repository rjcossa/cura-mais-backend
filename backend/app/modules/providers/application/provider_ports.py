"""The Providers module's public contract for **other** backend modules
(Appointments spec section 29.3), mirroring
`app.modules.identity.application.identity_ports` /
`app.modules.onboarding.application.onboarding_ports` exactly. When the
Appointments module needs to check "is this provider bookable" or read a
service's booking-relevant attributes, it calls `ProviderQueryService`
rather than importing Providers' repositories or ORM models directly.

`get_provider_timezone` is the one method here without a direct backing
column — see its own docstring.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from app.modules.providers.domain.repositories import LocationRepository, ProviderRepository, ServiceRepository


@dataclass(slots=True)
class ProviderSummary:
    id: uuid.UUID
    provider_type: str
    display_name: str | None
    profile_status: str
    verification_status: str
    bookable: bool


@dataclass(slots=True)
class ServiceSummary:
    id: uuid.UUID
    provider_id: uuid.UUID
    name: str
    duration_minutes: int
    price: float | None
    currency: str | None
    pro_bono: bool
    requires_pre_screening: bool
    minimum_patient_age: int | None
    maximum_patient_age: int | None
    booking_notice_minutes: int
    cancellation_notice_minutes: int
    status: str
    delivery_modes: list[str]


@dataclass(slots=True)
class LocationSummary:
    id: uuid.UUID
    provider_id: uuid.UUID
    location_type: str
    name: str
    active: bool


# Last-resort fallback only (spec section 7: "must not be hard-coded for
# all providers") — see `get_provider_timezone`.
_DEFAULT_TIMEZONE = "Africa/Maputo"
_COUNTRY_TIMEZONES: dict[str, str] = {
    "MZ": "Africa/Maputo",
    "ZA": "Africa/Johannesburg",
    "PT": "Europe/Lisbon",
}


class ProviderQueryService:
    def __init__(
        self, provider_repo: ProviderRepository, service_repo: ServiceRepository, location_repo: LocationRepository
    ) -> None:
        self._providers = provider_repo
        self._services = service_repo
        self._locations = location_repo

    async def get_provider_by_user_id(self, user_id: uuid.UUID) -> ProviderSummary | None:
        provider = await self._providers.get_by_user_id(user_id)
        if provider is None:
            return None
        return ProviderSummary(
            id=provider.id,
            provider_type=provider.provider_type,
            display_name=provider.display_name,
            profile_status=provider.profile_status,
            verification_status=provider.verification_status,
            bookable=provider.profile_status == "ACTIVE"
            and provider.verification_status in {"VERIFIED", "CONDITIONALLY_VERIFIED"},
        )

    async def get_provider(self, provider_id: uuid.UUID) -> ProviderSummary | None:
        provider = await self._providers.get_by_id(provider_id)
        if provider is None:
            return None
        return ProviderSummary(
            id=provider.id,
            provider_type=provider.provider_type,
            display_name=provider.display_name,
            profile_status=provider.profile_status,
            verification_status=provider.verification_status,
            bookable=provider.profile_status == "ACTIVE"
            and provider.verification_status in {"VERIFIED", "CONDITIONALLY_VERIFIED"},
        )

    async def is_provider_bookable(self, provider_id: uuid.UUID) -> bool:
        summary = await self.get_provider(provider_id)
        return summary is not None and summary.bookable

    async def get_service(self, service_id: uuid.UUID) -> ServiceSummary | None:
        service = await self._services.get_by_id(service_id)
        if service is None:
            return None
        modes = await self._services.list_modes(service.id)
        return ServiceSummary(
            id=service.id,
            provider_id=service.provider_id,
            name=service.name,
            duration_minutes=service.duration_minutes,
            price=float(service.price) if service.price is not None else None,
            currency=service.currency,
            pro_bono=service.pro_bono,
            requires_pre_screening=service.requires_pre_screening,
            minimum_patient_age=service.minimum_patient_age,
            maximum_patient_age=service.maximum_patient_age,
            booking_notice_minutes=service.booking_notice_minutes,
            cancellation_notice_minutes=service.cancellation_notice_minutes,
            status=service.status,
            delivery_modes=modes,
        )

    async def validate_service_for_booking(
        self, *, provider_id: uuid.UUID, service_id: uuid.UUID, location_id: uuid.UUID | None, delivery_mode: str
    ) -> ServiceSummary | None:
        service = await self.get_service(service_id)
        if service is None or service.provider_id != provider_id or service.status != "ACTIVE":
            return None
        if delivery_mode not in service.delivery_modes:
            return None
        if location_id is not None:
            location = await self._locations.get_by_id(location_id)
            if location is None or location.provider_id != provider_id or not location.active:
                return None
        return service

    async def get_provider_locations(self, provider_id: uuid.UUID) -> list[LocationSummary]:
        locations = await self._locations.list_for_provider(provider_id, active_only=True)
        return [
            LocationSummary(
                id=loc.id, provider_id=loc.provider_id, location_type=loc.location_type, name=loc.name, active=loc.active
            )
            for loc in locations
        ]

    async def get_provider_timezone(self, provider_id: uuid.UUID) -> str:
        """Best-effort default only, never authoritative — `providers` and
        `provider_locations` don't store an explicit timezone column
        (adding one is out of scope here), and every Appointments
        availability-rule/exception request already requires the caller
        to supply `timezone` explicitly (spec 8.1/9.1). This exists purely
        as a fallback for callers that need *some* timezone with no
        client-supplied value to hand (e.g. notification rendering).
        """
        primary = await self._locations.get_primary(provider_id)
        if primary is not None and primary.country_code:
            return _COUNTRY_TIMEZONES.get(primary.country_code, _DEFAULT_TIMEZONE)
        return _DEFAULT_TIMEZONE
