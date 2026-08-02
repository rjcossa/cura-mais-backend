"""Back-office operational controls (spec section 24; iteration 7).

Back-office users never edit clinical content or issue on a prescriber's
behalf (spec 19.5) — every method here only ever touches
`fulfilment_status`/`clinical_status` administrative fields plus audit
trail, never `prescription_items` or the canonical payload.
"""

from __future__ import annotations

import datetime
import uuid

from app.core.config import Settings
from app.modules.prescriptions.application.fulfilment_status import derive_fulfilment_status
from app.modules.prescriptions.domain.events import PrescriptionEvent
from app.modules.prescriptions.domain.exceptions import PrescriptionError
from app.modules.prescriptions.domain.models import Prescription, PrescriptionStatusHistory
from app.modules.prescriptions.domain.repositories import (
    ItemBalanceRepository,
    OutboxRepository,
    PrescriptionItemRepository,
    PrescriptionRepository,
    SignatureRepository,
    StatusHistoryRepository,
)
from app.modules.prescriptions.infrastructure.canonical import (
    build_canonical_payload,
    canonicalize_json,
    content_hash,
)
from app.shared.signing.port import SigningPort


class IntegrityReport:
    __slots__ = ("prescription_id", "canonical_hash_match", "signature_valid", "key_status")

    def __init__(self, prescription_id: uuid.UUID, canonical_hash_match: bool, signature_valid: bool, key_status: str):
        self.prescription_id = prescription_id
        self.canonical_hash_match = canonical_hash_match
        self.signature_valid = signature_valid
        self.key_status = key_status


class BackOfficeService:
    def __init__(
        self,
        prescription_repo: PrescriptionRepository,
        item_repo: PrescriptionItemRepository,
        balance_repo: ItemBalanceRepository,
        signature_repo: SignatureRepository,
        status_history_repo: StatusHistoryRepository,
        outbox_repo: OutboxRepository,
        signing: SigningPort,
        settings: Settings,
    ) -> None:
        self._prescriptions = prescription_repo
        self._items = item_repo
        self._balances = balance_repo
        self._signatures = signature_repo
        self._status_history = status_history_repo
        self._outbox = outbox_repo
        self._signing = signing
        self._settings = settings

    async def block_dispensing(
        self,
        prescription_id: uuid.UUID,
        *,
        reason_code: str,
        comments: str | None,
        actor_user_id: uuid.UUID,
        now: datetime.datetime,
    ) -> Prescription:
        prescription = await self._prescriptions.get_by_id_for_update(prescription_id)
        if prescription is None:
            raise PrescriptionError.for_code("PRESCRIPTION_NOT_FOUND")
        previous = prescription.fulfilment_status
        prescription.fulfilment_status = "DISPENSING_BLOCKED"
        prescription.updated_at = now
        prescription.updated_by = actor_user_id
        await self._status_history.add(
            PrescriptionStatusHistory(
                prescription_id=prescription_id,
                status_dimension="FULFILMENT_STATUS",
                previous_status=previous,
                new_status="DISPENSING_BLOCKED",
                actor_user_id=actor_user_id,
                actor_type="BACK_OFFICE",
                reason_code=reason_code,
                comments=comments,
            )
        )
        await self._outbox.enqueue(
            PrescriptionEvent.DISPENSING_BLOCKED,
            {"prescriptionId": str(prescription_id), "reasonCode": reason_code},
            aggregate_id=prescription_id,
            aggregate_version=prescription.version,
        )
        return prescription

    async def unblock_dispensing(
        self,
        prescription_id: uuid.UUID,
        *,
        reason_code: str,
        comments: str | None,
        actor_user_id: uuid.UUID,
        now: datetime.datetime,
    ) -> Prescription:
        prescription = await self._prescriptions.get_by_id_for_update(prescription_id)
        if prescription is None:
            raise PrescriptionError.for_code("PRESCRIPTION_NOT_FOUND")
        if prescription.fulfilment_status != "DISPENSING_BLOCKED":
            raise PrescriptionError.for_code("PRESCRIPTION_STATE_INVALID")

        # Unblocking restores whatever the balances say the prescription
        # actually is — a partially-dispensed prescription that was blocked
        # comes back as PARTIALLY_DISPENSED, not NOT_DISPENSED. Blocking is
        # an administrative overlay on the fulfilment dimension; lifting it
        # must not erase dispensing history the balances still record.
        items = [i for i in await self._items.list_for_prescription(prescription_id) if i.item_status == "ACTIVE"]
        balances = [await self._balances.get_for_item(item.id) for item in items]
        new_status = derive_fulfilment_status(balances)
        prescription.fulfilment_status = new_status
        prescription.updated_at = now
        prescription.updated_by = actor_user_id
        await self._status_history.add(
            PrescriptionStatusHistory(
                prescription_id=prescription_id,
                status_dimension="FULFILMENT_STATUS",
                previous_status="DISPENSING_BLOCKED",
                new_status=new_status,
                actor_user_id=actor_user_id,
                actor_type="BACK_OFFICE",
                reason_code=reason_code,
                comments=comments,
            )
        )
        await self._outbox.enqueue(
            PrescriptionEvent.DISPENSING_UNBLOCKED,
            {"prescriptionId": str(prescription_id), "reasonCode": reason_code},
            aggregate_id=prescription_id,
            aggregate_version=prescription.version,
        )
        return prescription

    async def void(
        self,
        prescription_id: uuid.UUID,
        *,
        reason_code: str,
        comments: str,
        expected_version: int,
        actor_user_id: uuid.UUID,
        now: datetime.datetime,
    ) -> Prescription:
        prescription = await self._prescriptions.get_by_id_for_update(prescription_id)
        if prescription is None:
            raise PrescriptionError.for_code("PRESCRIPTION_NOT_FOUND")
        if prescription.clinical_status == "VOIDED":
            raise PrescriptionError.for_code("PRESCRIPTION_VOID_NOT_ALLOWED")
        if prescription.version != expected_version:
            raise PrescriptionError.for_code("PRESCRIPTION_VERSION_CONFLICT")

        previous = prescription.clinical_status
        prescription.clinical_status = "VOIDED"
        prescription.voided_at = now
        prescription.updated_at = now
        prescription.updated_by = actor_user_id
        await self._status_history.add(
            PrescriptionStatusHistory(
                prescription_id=prescription_id,
                status_dimension="CLINICAL_STATUS",
                previous_status=previous,
                new_status="VOIDED",
                actor_user_id=actor_user_id,
                actor_type="BACK_OFFICE",
                reason_code=reason_code,
                comments=comments,
            )
        )
        await self._outbox.enqueue(
            PrescriptionEvent.VOIDED,
            {"prescriptionId": str(prescription_id), "reasonCode": reason_code},
            aggregate_id=prescription_id,
            aggregate_version=prescription.version,
        )
        return prescription

    async def verify_integrity(self, prescription_id: uuid.UUID) -> IntegrityReport:
        prescription = await self._prescriptions.get_by_id(prescription_id)
        if prescription is None:
            raise PrescriptionError.for_code("PRESCRIPTION_NOT_FOUND")
        if prescription.canonical_payload_hash is None:
            return IntegrityReport(prescription_id, canonical_hash_match=False, signature_valid=False, key_status="N/A")

        items = await self._items.list_for_prescription(prescription_id)
        payload = build_canonical_payload(prescription, [i for i in items if i.item_status == "ACTIVE"])
        rebuilt_hash = content_hash(canonicalize_json(payload))
        hash_match = rebuilt_hash == prescription.canonical_payload_hash

        signature = await self._signatures.get_for_prescription(prescription_id)
        if signature is None:
            return IntegrityReport(
                prescription_id, canonical_hash_match=hash_match, signature_valid=False, key_status="N/A"
            )

        signer_reference = f"{signature.signer_user_id}:{signature.signer_provider_id}"
        signature_valid = await self._signing.verify(
            prescription.canonical_payload_hash,
            signature.signature_value,
            signer_reference=signer_reference,
            key_id=signature.signing_key_id,
            key_version=signature.signing_key_version,
        )
        key_status = self._signing.get_signing_key_status(signature.signing_key_id)
        return IntegrityReport(
            prescription_id, canonical_hash_match=hash_match, signature_valid=signature_valid, key_status=key_status
        )
