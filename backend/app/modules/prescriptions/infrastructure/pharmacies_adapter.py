"""Pharmacies module integration (spec section 14.11/25.3). Real adapter
constructed fresh per call site with the caller's session, calling the
Pharmacies module's own repositories directly — a real module-to-real
module call, no port needed, same precedent
`app.modules.prescriptions.infrastructure.consultations_adapter` already
set for calling directly into Consultations.

Replaces `app.shared.pharmacy.port.MockPharmacyAdapter`, which stood in
for this before a real Pharmacies module existed (see that package's git
history / the module handoffs for context — the mock and the
`api/pharmacy_directory_routes.py` HTTP registration shim built around it
have both been removed now that this adapter exists).

`is_pharmacist_authorised` deliberately checks `assignment_role ==
"PHARMACIST"` rather than "any active staff assignment" (which is all the
mock could ever express, having no role model at all) — a warehouse
clerk or cashier assigned to a branch is not a pharmacist, and spec 30.4's
own test list calls this out explicitly ("warehouse staff cannot review a
prescription"). Branch-scope resolution otherwise matches
`app.modules.pharmacies.application.staff_service.StaffService.is_user_authorised_for_branch`'s
own semantics (an assignment with `branch_id IS NULL` authorises every
branch of that pharmacy).
"""

from __future__ import annotations

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.pharmacies.infrastructure.repositories import (
    SqlAlchemyPharmacyBranchRepository,
    SqlAlchemyPharmacyRepository,
    SqlAlchemyPharmacyStaffAssignmentRepository,
)

_PHARMACIST_ROLE = "PHARMACIST"


class PharmaciesAdapter:
    def __init__(self, session: AsyncSession) -> None:
        self._pharmacies = SqlAlchemyPharmacyRepository(session)
        self._branches = SqlAlchemyPharmacyBranchRepository(session)
        self._staff = SqlAlchemyPharmacyStaffAssignmentRepository(session)

    async def is_pharmacy_active(self, pharmacy_id: uuid.UUID) -> bool:
        pharmacy = await self._pharmacies.get_by_id(pharmacy_id)
        return pharmacy is not None and pharmacy.operational_status == "ACTIVE"

    async def is_pharmacy_branch_active(self, branch_id: uuid.UUID) -> bool:
        branch = await self._branches.get_by_id(branch_id)
        if branch is None or branch.status != "ACTIVE":
            return False
        return await self.is_pharmacy_active(branch.pharmacy_id)

    async def is_pharmacist_authorised(
        self, user_id: uuid.UUID, *, pharmacy_id: uuid.UUID, branch_id: uuid.UUID | None
    ) -> bool:
        assignment = await self._staff.get_active_for_branch(user_id, pharmacy_id=pharmacy_id, branch_id=branch_id)
        return assignment is not None and assignment.assignment_role == _PHARMACIST_ROLE
