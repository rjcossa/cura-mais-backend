"""Signing/KMS port (Prescriptions spec sections 14.10, 21.6) and an
HMAC-based adapter standing in for it.

No real KMS/HSM/PKI exists anywhere in this codebase yet — the same
posture `app.modules.consultations.application.note_service` already
documents for clinical-note signatures ("a tamper-evident attestation,
not a real PKI/non-repudiation digital signature"). This port exists so
Prescriptions' issuance workflow calls a real seam rather than inlining
`hmac.new(...)`, which matters here specifically because spec 21.6
requires the raw key to never be reachable from application code and a
future real KMS adapter must be a drop-in replacement with no call-site
changes. `HmacSigningAdapter` is a genuine, verifiable HMAC-SHA256
signature — just not backed by a managed asymmetric key.
"""

from __future__ import annotations

import hashlib
import hmac
from dataclasses import dataclass
from typing import Protocol

_KEY_ID = "mock-hmac-signing-key"
_KEY_VERSION = "v1"
_ALGORITHM = "HMAC-SHA256-MOCK"


@dataclass(slots=True)
class SigningResult:
    signature_value: str
    algorithm: str
    key_id: str
    key_version: str


class SigningPort(Protocol):
    async def sign(self, payload_hash: str, *, signer_reference: str) -> SigningResult: ...
    async def verify(
        self, payload_hash: str, signature_value: str, *, signer_reference: str, key_id: str, key_version: str
    ) -> bool: ...
    def get_signing_key_status(self, key_id: str) -> str: ...


class HmacSigningAdapter:
    def __init__(self, pepper: str) -> None:
        self._pepper = pepper

    def _compute(self, payload_hash: str, signer_reference: str) -> str:
        message = f"{payload_hash}:{signer_reference}:{_KEY_VERSION}".encode()
        return hmac.new(self._pepper.encode(), message, hashlib.sha256).hexdigest()

    async def sign(self, payload_hash: str, *, signer_reference: str) -> SigningResult:
        return SigningResult(
            signature_value=self._compute(payload_hash, signer_reference),
            algorithm=_ALGORITHM,
            key_id=_KEY_ID,
            key_version=_KEY_VERSION,
        )

    async def verify(
        self, payload_hash: str, signature_value: str, *, signer_reference: str, key_id: str, key_version: str
    ) -> bool:
        if key_id != _KEY_ID or key_version != _KEY_VERSION:
            return False
        expected = self._compute(payload_hash, signer_reference)
        return hmac.compare_digest(expected, signature_value)

    def get_signing_key_status(self, key_id: str) -> str:
        return "ACTIVE" if key_id == _KEY_ID else "UNKNOWN"


_adapter: HmacSigningAdapter | None = None


def get_signing_adapter(pepper: str) -> HmacSigningAdapter:
    global _adapter
    if _adapter is None or _adapter._pepper != pepper:  # noqa: SLF001 - simple singleton refresh
        _adapter = HmacSigningAdapter(pepper)
    return _adapter
