"""Referrals module port (Consultation spec sections 19.2, 23.8) and a
mock adapter standing in for it. Same rationale as
`app.shared.prescriptions.port` — the real Referrals module (directory,
fulfilment, receiving-provider workflow) doesn't exist yet.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Protocol


@dataclass(slots=True)
class ReferralDraftResult:
    referral_id: uuid.UUID
    status: str


class ReferralPort(Protocol):
    async def create_referral_from_consultation(
        self,
        *,
        consultation_id: uuid.UUID,
        patient_id: uuid.UUID,
        provider_id: uuid.UUID,
        target_speciality: str | None,
        urgency: str,
        reason: str,
        signed_summary_reference: uuid.UUID | None,
        idempotency_reference: str,
    ) -> ReferralDraftResult: ...

    async def get_referral_status(self, referral_id: uuid.UUID) -> str | None: ...


class MockReferralAdapter:
    def __init__(self) -> None:
        self._by_reference: dict[str, uuid.UUID] = {}
        self._status: dict[uuid.UUID, str] = {}

    async def create_referral_from_consultation(
        self,
        *,
        consultation_id: uuid.UUID,
        patient_id: uuid.UUID,
        provider_id: uuid.UUID,
        target_speciality: str | None,
        urgency: str,
        reason: str,
        signed_summary_reference: uuid.UUID | None,
        idempotency_reference: str,
    ) -> ReferralDraftResult:
        existing = self._by_reference.get(idempotency_reference)
        if existing is not None:
            return ReferralDraftResult(referral_id=existing, status=self._status[existing])
        referral_id = uuid.uuid4()
        self._by_reference[idempotency_reference] = referral_id
        self._status[referral_id] = "PENDING"
        return ReferralDraftResult(referral_id=referral_id, status="PENDING")

    async def get_referral_status(self, referral_id: uuid.UUID) -> str | None:
        return self._status.get(referral_id)


_adapter: MockReferralAdapter | None = None


def get_referral_adapter() -> MockReferralAdapter:
    global _adapter
    if _adapter is None:
        _adapter = MockReferralAdapter()
    return _adapter
