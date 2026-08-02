"""Pharmacy branch lifecycle (spec 11.3-11.8, 16.4)."""

from __future__ import annotations

import datetime
import uuid

from app.modules.pharmacies.domain.events import PharmacyEvent
from app.modules.pharmacies.domain.exceptions import PharmacyError
from app.modules.pharmacies.domain.models import Pharmacy, PharmacyBranch
from app.modules.pharmacies.domain.repositories import (
    OutboxRepository,
    PharmacyBranchRepository,
    PharmacyStaffAssignmentRepository,
)

_EDITABLE_FIELDS = {
    "name",
    "address_line_1",
    "address_line_2",
    "city",
    "province",
    "postal_code",
    "latitude",
    "longitude",
    "contact_number",
    "contact_email",
    "collection_enabled",
    "delivery_enabled",
    "cold_chain_capable",
    "controlled_medicine_capable",
}


class BranchService:
    def __init__(
        self,
        branch_repo: PharmacyBranchRepository,
        staff_repo: PharmacyStaffAssignmentRepository,
        outbox_repo: OutboxRepository,
    ) -> None:
        self._branches = branch_repo
        self._staff = staff_repo
        self._outbox = outbox_repo

    async def create_branch(
        self,
        pharmacy: Pharmacy,
        *,
        branch_code: str,
        name: str,
        country_code: str,
        timezone: str,
        address_line_1: str | None,
        address_line_2: str | None,
        city: str | None,
        province: str | None,
        postal_code: str | None,
        latitude: float | None,
        longitude: float | None,
        contact_number: str | None,
        contact_email: str | None,
        collection_enabled: bool,
        delivery_enabled: bool,
        cold_chain_capable: bool,
        controlled_medicine_capable: bool,
    ) -> PharmacyBranch:
        existing = await self._branches.get_by_code(pharmacy.id, branch_code)
        if existing is not None:
            raise PharmacyError.for_code("PHARMACY_BRANCH_ALREADY_EXISTS")

        existing_branches = await self._branches.list_for_pharmacy(pharmacy.id)
        branch = PharmacyBranch(
            pharmacy_id=pharmacy.id,
            branch_code=branch_code,
            name=name,
            country_code=country_code,
            timezone=timezone,
            address_line_1=address_line_1,
            address_line_2=address_line_2,
            city=city,
            province=province,
            postal_code=postal_code,
            latitude=latitude,
            longitude=longitude,
            contact_number=contact_number,
            contact_email=contact_email,
            collection_enabled=collection_enabled,
            delivery_enabled=delivery_enabled,
            cold_chain_capable=cold_chain_capable,
            controlled_medicine_capable=controlled_medicine_capable,
            status="DRAFT",
            marketplace_status="UNPUBLISHED",
            is_primary=not existing_branches,
        )
        await self._branches.add(branch)
        await self._outbox.enqueue(
            PharmacyEvent.BRANCH_CREATED,
            {"branchId": str(branch.id), "pharmacyId": str(pharmacy.id)},
            aggregate_id=branch.id,
            aggregate_type="PharmacyBranch",
        )
        return branch

    async def get_branch(self, branch_id: uuid.UUID) -> PharmacyBranch:
        branch = await self._branches.get_by_id(branch_id)
        if branch is None:
            raise PharmacyError.for_code("PHARMACY_BRANCH_NOT_FOUND")
        return branch

    async def update_branch(self, branch: PharmacyBranch, *, updates: dict, expected_version: int) -> PharmacyBranch:
        if branch.version != expected_version:
            raise PharmacyError.for_code("PHARMACY_BRANCH_VERSION_CONFLICT")
        for field, value in updates.items():
            if field not in _EDITABLE_FIELDS or value is None:
                continue
            setattr(branch, field, value)
        return branch

    async def set_operating_hours(
        self, branch: PharmacyBranch, *, timezone: str, weekly_hours: list[dict], exceptions: list[dict]
    ) -> PharmacyBranch:
        branch.timezone = timezone
        branch.operating_hours = {"weeklyHours": weekly_hours, "exceptions": exceptions}
        return branch

    async def activate_branch(
        self, branch: PharmacyBranch, pharmacy: Pharmacy, *, now: datetime.datetime
    ) -> PharmacyBranch:
        if pharmacy.operational_status != "ACTIVE" or pharmacy.verification_status not in {
            "VERIFIED",
            "CONDITIONALLY_VERIFIED",
        }:
            raise PharmacyError.for_code(
                "PHARMACY_BRANCH_ACTIVATION_NOT_ALLOWED", "The owning pharmacy is not verified and active."
            )
        if not branch.address_line_1 or not branch.timezone:
            raise PharmacyError.for_code(
                "PHARMACY_BRANCH_ACTIVATION_NOT_ALLOWED", "Branch address and time zone are required."
            )
        assignments = await self._staff.list_for_pharmacy(pharmacy.id, status="ACTIVE")
        has_manager = any(
            a.assignment_role in {"BRANCH_MANAGER", "PHARMACY_OWNER", "PHARMACY_ADMIN"}
            and (a.branch_id in (None, branch.id))
            for a in assignments
        )
        if not has_manager:
            raise PharmacyError.for_code(
                "PHARMACY_BRANCH_ACTIVATION_NOT_ALLOWED", "At least one authorised branch manager must be assigned."
            )

        branch.status = "ACTIVE"
        branch.activated_at = now
        await self._outbox.enqueue(
            PharmacyEvent.BRANCH_ACTIVATED,
            {"branchId": str(branch.id)},
            aggregate_id=branch.id,
            aggregate_type="PharmacyBranch",
        )
        return branch

    async def temporarily_close_branch(self, branch: PharmacyBranch, *, now: datetime.datetime) -> PharmacyBranch:
        branch.status = "TEMPORARILY_CLOSED"
        branch.temporarily_closed_at = now
        await self._outbox.enqueue(
            PharmacyEvent.BRANCH_TEMPORARILY_CLOSED,
            {"branchId": str(branch.id)},
            aggregate_id=branch.id,
            aggregate_type="PharmacyBranch",
        )
        return branch

    async def suspend_branch(
        self, branch: PharmacyBranch, *, reason_code: str, now: datetime.datetime, comments: str | None = None
    ) -> PharmacyBranch:
        branch.status = "SUSPENDED"
        branch.suspended_at = now
        await self._outbox.enqueue(
            PharmacyEvent.BRANCH_SUSPENDED,
            {"branchId": str(branch.id), "reasonCode": reason_code, "comments": comments},
            aggregate_id=branch.id,
            aggregate_type="PharmacyBranch",
        )
        return branch

    async def list_for_pharmacy(self, pharmacy_id: uuid.UUID) -> list[PharmacyBranch]:
        return await self._branches.list_for_pharmacy(pharmacy_id)
