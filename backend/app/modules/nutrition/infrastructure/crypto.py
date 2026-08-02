"""At-rest content encryption for the Nutrition module's clinical
free-text (spec 23.2/23.3/23.5 `*_encrypted` columns).

Three columns carried the `_encrypted` suffix while storing plaintext
`Text`, because no key was provisioned for this module:
`nutrition_engagements.closure_comments_encrypted`,
`nutrition_assessments.interpreted_summary_encrypted`, and
`nutrition_goals.description_encrypted`. The name promised protection the
data did not have, which is worse than an honestly-named plaintext
column — a reader auditing the schema would have concluded these were
safe. Closed 2026-08-01: the columns are now `BYTEA` and genuinely
encrypted, keyed by `settings.nutrition_content_encryption_key`.

Deliberately a self-contained copy of the same Fernet technique
`app.modules.consultations.infrastructure.crypto.ContentCipher` uses,
rather than a cross-module import — this codebase's modules never share
security primitives directly (Consultations' own docstring explains the
same choice relative to Identity's `MfaSecretCipher`).

Same MVP caveat as Consultations: this is real, working, reversible
encryption, but **not** KMS/envelope encryption. One static key from
application config, with no rotation path — re-keying existing rows has
no migration today. `CONTENT_KEY_REFERENCE` is the scheme identifier a
future KMS integration would use to tell old rows from new.
"""

from __future__ import annotations

from cryptography.fernet import Fernet, InvalidToken

from app.core.config import get_settings

CONTENT_KEY_REFERENCE = "fernet-v1"


class NutritionContentCipher:
    def __init__(self, fernet_key: str) -> None:
        self._fernet = Fernet(fernet_key.encode("utf-8"))

    def encrypt(self, plaintext: str | None) -> bytes | None:
        """`None` in, `None` out — every one of these columns is nullable,
        and an absent comment must stay absent rather than become the
        ciphertext of an empty string.
        """
        if plaintext is None:
            return None
        return self._fernet.encrypt(plaintext.encode("utf-8"))

    def decrypt(self, ciphertext: bytes | None) -> str | None:
        if ciphertext is None:
            return None
        try:
            return self._fernet.decrypt(bytes(ciphertext)).decode("utf-8")
        except InvalidToken as exc:
            raise ValueError("Unable to decrypt nutrition content; key may have changed.") from exc


_cipher: NutritionContentCipher | None = None


def get_content_cipher() -> NutritionContentCipher:
    """Process-wide cipher, built once from settings.

    A module-level accessor rather than a per-call-site construction (the
    rule this codebase follows for *session-bound* adapters like
    `screening_adapter.ScreeningAdapter`): a cipher holds no session and no
    request state, only the key, so it is the same shape as
    `app.core.notifications.get_email_adapter`. Rebuilding a `Fernet` per
    request would also re-derive the key on every serialization.
    """
    global _cipher
    if _cipher is None:
        _cipher = NutritionContentCipher(get_settings().nutrition_content_encryption_key)
    return _cipher
