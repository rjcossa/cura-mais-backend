"""At-rest content encryption and content hashing for the Consultation
module (spec sections 15.4, 16.2, 26.10-26.12, 29.6).

Uses Fernet symmetric encryption keyed by `settings.consultation_content_
encryption_key` — the same technique (and dev-only-default posture)
`app.modules.identity.application.security.MfaSecretCipher` already uses
for TOTP secrets, kept as this module's own self-contained copy rather
than a cross-module import (this codebase's modules never share security
primitives directly — e.g. Appointments' own inline `_hash_token` in
`slot_hold_service.py` re-implements the same HMAC-pepper technique Identity
uses rather than importing Identity's version).

This is a real, working, reversible encryption scheme — not a stub — but
it is **not** KMS/envelope encryption: one static key from application
config, not a managed key service with rotation. `content_key_reference`
is stored as a fixed string identifying which key/scheme version encrypted
a given row, exactly so a future real KMS integration can be introduced
without losing the ability to identify which historical rows used the old
scheme. Flagged as a deliberate MVP simplification in the module handoff.
"""

from __future__ import annotations

import hashlib
import json

from cryptography.fernet import Fernet, InvalidToken

CONTENT_KEY_REFERENCE = "fernet-v1"


def canonicalize_json(data: dict) -> str:
    """Stable, deterministic JSON serialization (sorted keys, fixed
    separators) — the same canonical text is both encrypted (note version
    content) and hashed (`content_hash`/signatures), so a signature always
    verifies against the exact bytes a version was signed from.
    """
    return json.dumps(data, sort_keys=True, separators=(",", ":"), default=str)


class ContentCipher:
    def __init__(self, fernet_key: str) -> None:
        self._fernet = Fernet(fernet_key.encode("utf-8"))

    def encrypt(self, plaintext: str) -> bytes:
        return self._fernet.encrypt(plaintext.encode("utf-8"))

    def decrypt(self, ciphertext: bytes) -> str:
        try:
            return self._fernet.decrypt(ciphertext).decode("utf-8")
        except InvalidToken as exc:
            raise ValueError("Unable to decrypt consultation content; key may have changed.") from exc


def content_hash(canonical_text: str) -> str:
    """SHA-256 hex digest over a canonical (stable, deterministic)
    representation of clinical content — used both as a tamper-evident
    integrity check and as the value referenced by note signatures.
    """
    return hashlib.sha256(canonical_text.encode("utf-8")).hexdigest()
