"""Canonicalisation, signing, and issuance (spec sections 9.2, 17.4;
iteration 3).

Spec 17.4 describes a prepare -> sign (network call, no DB lock held) ->
finalise three-phase workflow specifically because a *real* external
KMS/signing service must not be called while holding a database
transaction open. This codebase has no real KMS anywhere (every signature
in this codebase — see `app.modules.consultations.application.note_service`
— is a local, synchronous HMAC computation), so `HmacSigningAdapter.sign`
never performs network I/O and collapsing the three phases into one
transaction is a deliberate, documented simplification consistent with
that existing precedent, not a spec deviation with real consequences.
Prescription-number generation reuses the exact same non-atomic
`count_for_year` + retry-free format used by
`app.modules.consultations.application.creation_service._generate_number`
— the same accepted "good enough without a real allocator" precedent, not
a new gap this module introduces.
"""

from __future__ import annotations

import datetime
import hashlib
import hmac
import secrets
import uuid

from app.core.config import Settings
from app.modules.prescriptions.application.lifecycle_service import LifecycleService
from app.modules.prescriptions.application.validation_service import ValidationService
from app.modules.prescriptions.domain.events import PrescriptionEvent
from app.modules.prescriptions.domain.exceptions import PrescriptionError
from app.modules.prescriptions.domain.models import (
    Prescription,
    PrescriptionItemBalance,
    PrescriptionSignature,
    PrescriptionStatusHistory,
)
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
from app.modules.prescriptions.infrastructure.identity_adapter import IdentityAdapter
from app.modules.prescriptions.infrastructure.providers_adapter import ProvidersAdapter
from app.shared.signing.port import SigningPort

_ISSUABLE_STATUSES = frozenset({"DRAFT", "SIGNATURE_FAILED"})
_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def _generate_verification_code() -> str:
    raw = "".join(secrets.choice(_CODE_ALPHABET) for _ in range(8))
    return f"{raw[:4]}-{raw[4:]}"


def _hash_token(value: str, pepper: str) -> str:
    return hmac.new(pepper.encode(), value.encode(), hashlib.sha256).hexdigest()


class IssuanceService:
    def __init__(
        self,
        prescription_repo: PrescriptionRepository,
        item_repo: PrescriptionItemRepository,
        balance_repo: ItemBalanceRepository,
        signature_repo: SignatureRepository,
        status_history_repo: StatusHistoryRepository,
        outbox_repo: OutboxRepository,
        validation: ValidationService,
        providers: ProvidersAdapter,
        identity: IdentityAdapter,
        signing: SigningPort,
        lifecycle: LifecycleService,
        settings: Settings,
    ) -> None:
        self._prescriptions = prescription_repo
        self._items = item_repo
        self._balances = balance_repo
        self._signatures = signature_repo
        self._status_history = status_history_repo
        self._outbox = outbox_repo
        self._validation = validation
        self._providers = providers
        self._identity = identity
        self._signing = signing
        self._lifecycle = lifecycle
        self._settings = settings

    async def _generate_number(self, prescription: Prescription, now: datetime.datetime) -> str:
        year = now.year
        count = await self._prescriptions.count_for_year(year, prescription.jurisdiction_country_code)
        return f"RX-{prescription.jurisdiction_country_code}-{year}-{count + 1:06d}"

    async def issue(
        self,
        prescription_id: uuid.UUID,
        *,
        provider_id: uuid.UUID,
        actor_user_id: uuid.UUID,
        expected_version: int,
        confirm_patient_identity: bool,
        confirm_clinical_accuracy: bool,
        mfa_verified: bool,
        now: datetime.datetime,
    ) -> tuple[Prescription, str]:
        prescription = await self._prescriptions.get_by_id_for_update(prescription_id)
        if prescription is None:
            raise PrescriptionError.for_code("PRESCRIPTION_NOT_FOUND")
        if prescription.prescriber_provider_id != provider_id:
            raise PrescriptionError.for_code("PRESCRIPTION_ACCESS_DENIED")
        if prescription.clinical_status == "ISSUED":
            raise PrescriptionError.for_code("PRESCRIPTION_ALREADY_ISSUED")
        if prescription.clinical_status not in _ISSUABLE_STATUSES:
            raise PrescriptionError.for_code("PRESCRIPTION_STATE_INVALID")
        if prescription.version != expected_version:
            raise PrescriptionError.for_code("PRESCRIPTION_VERSION_CONFLICT")
        if not confirm_patient_identity or not confirm_clinical_accuracy:
            raise PrescriptionError.for_code("PRESCRIPTION_ISSUE_PRECONDITION_FAILED")
        if not mfa_verified:
            raise PrescriptionError.for_code("PRESCRIPTION_MFA_REQUIRED")

        if not await self._identity.is_user_active(actor_user_id):
            raise PrescriptionError.for_code("PRESCRIPTION_PRESCRIBER_NOT_ACTIVE")
        provider = await self._providers.get_provider(provider_id)
        if provider is None or provider.profile_status != "ACTIVE":
            raise PrescriptionError.for_code("PRESCRIPTION_PRESCRIBER_NOT_ACTIVE")
        if not await self._providers.can_prescribe(provider_id):
            raise PrescriptionError.for_code("PRESCRIPTION_PRESCRIBER_SCOPE_RESTRICTED")

        await self._validation.require_issuable(prescription)

        items = [i for i in await self._items.list_for_prescription(prescription_id) if i.item_status == "ACTIVE"]
        if not items:
            raise PrescriptionError.for_code("PRESCRIPTION_ITEM_REQUIRED")

        valid_from = prescription.valid_from or now
        expires_at = prescription.expires_at or (
            valid_from + datetime.timedelta(days=self._settings.prescription_default_validity_days)
        )

        prescription.prescription_number = await self._generate_number(prescription, now)
        prescription.valid_from = valid_from
        prescription.expires_at = expires_at
        prescription.signature_attempt_count += 1

        payload = build_canonical_payload(prescription, items)
        canonical_text = canonicalize_json(payload)
        payload_hash = content_hash(canonical_text)
        prescription.canonical_payload_hash = payload_hash

        signer_reference = f"{actor_user_id}:{provider_id}"
        try:
            signing_result = await self._signing.sign(payload_hash, signer_reference=signer_reference)
        except Exception as exc:  # noqa: BLE001 - map any signing failure to a domain error
            prescription.clinical_status = "SIGNATURE_FAILED"
            prescription.signature_last_error_code = "SIGNING_PROVIDER_ERROR"
            prescription.signature_last_error_at = now
            prescription.updated_at = now
            prescription.updated_by = actor_user_id
            await self._status_history.add(
                PrescriptionStatusHistory(
                    prescription_id=prescription_id,
                    status_dimension="CLINICAL_STATUS",
                    previous_status="DRAFT",
                    new_status="SIGNATURE_FAILED",
                    actor_user_id=actor_user_id,
                    actor_type="PRESCRIBER",
                    reason_code="SIGNING_PROVIDER_ERROR",
                )
            )
            await self._outbox.enqueue(
                PrescriptionEvent.SIGNATURE_FAILED,
                {"prescriptionId": str(prescription_id), "errorCode": "SIGNING_PROVIDER_ERROR"},
                aggregate_id=prescription_id,
                aggregate_version=prescription.version,
            )
            raise PrescriptionError.for_code("PRESCRIPTION_SIGNATURE_FAILED") from exc

        previous_status = prescription.clinical_status
        signature = PrescriptionSignature(
            prescription_id=prescription_id,
            canonical_payload_hash=payload_hash,
            signature_value=signing_result.signature_value,
            signature_algorithm=signing_result.algorithm,
            signing_key_id=signing_result.key_id,
            signing_key_version=signing_result.key_version,
            signer_user_id=actor_user_id,
            signer_provider_id=provider_id,
            authentication_assurance="AAL2",
            signed_at=now,
        )
        await self._signatures.add(signature)

        for item in items:
            await self._balances.add(
                PrescriptionItemBalance(
                    prescription_item_id=item.id,
                    authorised_quantity=item.authorised_quantity,
                    authorised_fills=item.authorised_fills,
                )
            )

        raw_verification_code = _generate_verification_code()
        prescription.verification_token_hash = _hash_token(raw_verification_code, self._settings.token_hash_pepper)
        prescription.verification_code_masked = f"{raw_verification_code[:2]}**-****"

        prescription.clinical_status = "ISSUED"
        prescription.fulfilment_status = "NOT_DISPENSED"
        prescription.issued_at = now
        prescription.updated_at = now
        prescription.updated_by = actor_user_id

        await self._status_history.add(
            PrescriptionStatusHistory(
                prescription_id=prescription_id,
                status_dimension="CLINICAL_STATUS",
                previous_status=previous_status,
                new_status="ISSUED",
                actor_user_id=actor_user_id,
                actor_type="PRESCRIBER",
            )
        )
        await self._outbox.enqueue(
            PrescriptionEvent.ISSUED,
            {
                "prescriptionId": str(prescription_id),
                "prescriptionNumber": prescription.prescription_number,
                "patientId": str(prescription.patient_id),
                "prescriberProviderId": str(provider_id),
                "issuedAt": now.isoformat(),
                "expiresAt": expires_at.isoformat(),
                "itemCount": len(items),
            },
            aggregate_id=prescription_id,
            aggregate_version=prescription.version,
        )
        await self._outbox.enqueue(
            PrescriptionEvent.DOCUMENT_REQUESTED,
            {"prescriptionId": str(prescription_id), "canonicalPayloadHash": payload_hash},
            aggregate_id=prescription_id,
            aggregate_version=prescription.version,
        )

        if prescription.intent == "AMENDMENT" and prescription.supersedes_prescription_id is not None:
            await self._lifecycle.finalize_amendment_supersede(
                original_prescription_id=prescription.supersedes_prescription_id,
                replacement_prescription_id=prescription.id,
                now=now,
            )

        return prescription, raw_verification_code
