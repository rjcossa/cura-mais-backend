"""Pharmacy staff assignment management (spec 6.3, 11.9, 11.10).

Identity owns platform roles; this module owns operational membership and
branch scope (spec 6.3's closing line) — `assign_staff` validates the
target user is active via the Identity port but does not itself grant an
Identity role. One assignment row is created per requested branch (each
row is single-branch-scoped, matching the `ux_pharmacy_active_staff_assignment`
partial-unique index in `domain/models.py`); an empty `branch_ids` list
creates one pharmacy-wide row (`branch_id IS NULL`).
"""

from __future__ import annotations

import datetime
import uuid

from app.modules.pharmacies.domain.events import PharmacyEvent
from app.modules.pharmacies.domain.exceptions import PharmacyError
from app.modules.pharmacies.domain.models import Pharmacy, PharmacyStaffAssignment
from app.modules.pharmacies.domain.repositories import OutboxRepository, PharmacyStaffAssignmentRepository
from app.modules.pharmacies.infrastructure.identity_adapter import IdentityAdapter

_VALID_ROLES = {
    "PHARMACY_OWNER",
    "PHARMACY_ADMIN",
    "BRANCH_MANAGER",
    "PHARMACIST",
    "INVENTORY_MANAGER",
    "ORDER_FULFILMENT_AGENT",
    "CUSTOMER_SUPPORT",
    "FINANCE_VIEWER",
}


class StaffService:
    def __init__(
        self,
        staff_repo: PharmacyStaffAssignmentRepository,
        identity: IdentityAdapter,
        outbox_repo: OutboxRepository,
    ) -> None:
        self._staff = staff_repo
        self._identity = identity
        self._outbox = outbox_repo

    async def assign_staff(
        self,
        pharmacy: Pharmacy,
        *,
        user_id: uuid.UUID,
        provider_id: uuid.UUID | None,
        assignment_role: str,
        branch_ids: list[uuid.UUID],
        effective_from: datetime.date,
        effective_until: datetime.date | None,
        assigned_by: uuid.UUID,
    ) -> list[PharmacyStaffAssignment]:
        if assignment_role not in _VALID_ROLES:
            raise PharmacyError.for_code("PHARMACY_STAFF_ROLE_INVALID")
        if not await self._identity.is_user_active(user_id):
            raise PharmacyError.for_code("PHARMACY_STAFF_USER_INVALID")

        scopes: list[uuid.UUID | None] = list(branch_ids) if branch_ids else [None]
        created: list[PharmacyStaffAssignment] = []
        for branch_id in scopes:
            existing = await self._staff.get_active_for_branch(user_id, pharmacy_id=pharmacy.id, branch_id=branch_id)
            if existing is not None and existing.assignment_role == assignment_role:
                created.append(existing)
                continue
            assignment = PharmacyStaffAssignment(
                pharmacy_id=pharmacy.id,
                branch_id=branch_id,
                user_id=user_id,
                provider_id=provider_id,
                assignment_role=assignment_role,
                status="ACTIVE",
                effective_from=effective_from,
                effective_until=effective_until,
                assigned_by=assigned_by,
            )
            await self._staff.add(assignment)
            await self._outbox.enqueue(
                PharmacyEvent.STAFF_ASSIGNED,
                {
                    "assignmentId": str(assignment.id),
                    "pharmacyId": str(pharmacy.id),
                    "userId": str(user_id),
                    "role": assignment_role,
                },
                aggregate_id=assignment.id,
                aggregate_type="PharmacyStaffAssignment",
            )
            created.append(assignment)
        return created

    async def get_assignment(self, assignment_id: uuid.UUID) -> PharmacyStaffAssignment:
        assignment = await self._staff.get_by_id(assignment_id)
        if assignment is None:
            raise PharmacyError.for_code("PHARMACY_STAFF_NOT_FOUND")
        return assignment

    async def revoke_assignment(
        self, assignment: PharmacyStaffAssignment, *, ended_by: uuid.UUID, reason: str | None, now: datetime.datetime
    ) -> PharmacyStaffAssignment:
        assignment.status = "REVOKED"
        assignment.ended_by = ended_by
        assignment.ended_at = now
        assignment.end_reason = reason
        await self._outbox.enqueue(
            PharmacyEvent.STAFF_ASSIGNMENT_REVOKED,
            {"assignmentId": str(assignment.id), "pharmacyId": str(assignment.pharmacy_id)},
            aggregate_id=assignment.id,
            aggregate_type="PharmacyStaffAssignment",
        )
        return assignment

    async def list_for_pharmacy(self, pharmacy_id: uuid.UUID) -> list[PharmacyStaffAssignment]:
        return await self._staff.list_for_pharmacy(pharmacy_id)

    async def is_user_authorised_for_branch(
        self, user_id: uuid.UUID, *, pharmacy_id: uuid.UUID, branch_id: uuid.UUID | None
    ) -> bool:
        return (
            await self._staff.get_active_for_branch(user_id, pharmacy_id=pharmacy_id, branch_id=branch_id) is not None
        )
