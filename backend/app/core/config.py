"""Centralised application configuration.

All configuration is sourced from environment variables (optionally via a
`.env` file for local development). See `.env.example` at the repository
root for the full list of supported variables and their defaults.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Annotated

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parent.parent.parent

# Marker carried by every security-critical secret's dev-only default. A
# value still starting with this must never be used in production.
_INSECURE_DEFAULT_MARKER = "CHANGE_ME"

# Security-critical secrets that must be overridden (via environment
# variables) before the application may run in production.
_PRODUCTION_REQUIRED_SECRETS = (
    "token_hash_pepper",
    "mfa_encryption_key",
    "consultation_content_encryption_key",
    "nutrition_content_encryption_key",
    "internal_service_token",
)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # --- General -----------------------------------------------------
    environment: str = "development"
    app_name: str = "Health Platform Backend"
    api_v1_prefix: str = "/api/v1"
    log_level: str = "INFO"
    log_json: bool = False

    # --- Database ------------------------------------------------------
    # Async DSN used by the application at runtime, e.g.:
    # postgresql+asyncpg://user:password@localhost:5432/health_platform
    database_url: str = "postgresql+asyncpg://health_platform:health_platform_dev@localhost:5432/health_platform"
    database_echo: bool = False
    database_pool_size: int = 10
    database_max_overflow: int = 10

    # --- CORS ------------------------------------------------------------
    cors_origins: Annotated[list[str], NoDecode] = Field(default_factory=lambda: ["http://localhost:3000"])

    @field_validator("cors_origins", mode="before")
    @classmethod
    def _split_cors(cls, value: str | list[str]) -> list[str]:
        if isinstance(value, str):
            return [origin.strip() for origin in value.split(",") if origin.strip()]
        return value

    # --- JWT access tokens (RS256) ---------------------------------------
    jwt_private_key_path: Path = BASE_DIR / "keys" / "jwt_private.pem"
    jwt_public_key_path: Path = BASE_DIR / "keys" / "jwt_public.pem"
    jwt_algorithm: str = "RS256"
    jwt_issuer: str = "health-platform-identity"
    jwt_audience: str = "health-platform-api"
    access_token_expire_minutes: int = 15

    # --- Refresh tokens ----------------------------------------------------
    refresh_token_expire_days: int = 30
    refresh_token_remember_expire_days: int = 90

    # --- Secrets used for hashing high-entropy opaque tokens --------------
    # Refresh tokens, OTPs, verification tokens, and recovery codes are all
    # high-entropy random values. They are hashed with HMAC-SHA256 using this
    # server-side pepper rather than Argon2/bcrypt, which are deliberately
    # slow and intended for low-entropy secrets such as passwords.
    token_hash_pepper: str = "CHANGE_ME_dev_only_token_hash_pepper"

    # Fernet key (32 url-safe base64-encoded bytes) used to encrypt MFA
    # TOTP secrets at rest. Generate with `scripts/generate_jwt_keys.py`
    # or `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`.
    mfa_encryption_key: str = "CHANGE_ME_dev_only_fernet_key_44_chars_______="

    # --- Password policy ---------------------------------------------------
    password_min_length: int = 10
    password_max_length: int = 128
    password_history_size: int = 5

    # --- Account lockout -----------------------------------------------
    failed_login_attempts_before_lock: int = 5
    account_lock_duration_minutes: int = 15
    failed_login_attempt_window_minutes: int = 15

    # Per spec section 5.1, PENDING_VERIFICATION accounts may "log in with
    # limited access where explicitly supported" — so this defaults to
    # False (login allowed pre-verification; downstream actions such as
    # purchasing prescription medicine are expected to gate on
    # `email_verified`/`mobile_verified` themselves). Set True for a
    # stricter "must verify email before any login" policy.
    require_email_verification_to_login: bool = False

    # --- Verification tokens / OTP ----------------------------------------
    email_verification_token_expire_hours: int = 24
    mobile_otp_length: int = 6
    mobile_otp_expire_minutes: int = 5
    mobile_otp_max_attempts: int = 5
    password_reset_token_expire_minutes: int = 60
    mfa_challenge_expire_minutes: int = 5
    mfa_enrolment_expire_minutes: int = 15
    recovery_codes_count: int = 10

    # --- Social login ------------------------------------------------------
    google_client_id: str | None = None
    apple_client_id: str | None = None  # Services ID / audience
    facebook_app_id: str | None = None
    facebook_app_secret: str | None = None

    # --- Notifications -------------------------------------------------
    # SMS has no real provider wired up yet (mock-only for now, per product
    # decision — swap in a real adapter such as Twilio/Vonage behind
    # `SmsAdapter` in app/core/notifications.py when one is chosen).
    sms_provider: str = "mock"

    # Email supports "mock" (console/in-memory, zero config) or "smtp"
    # (real delivery via any SMTP server, e.g. Mailhog locally or a real
    # provider's SMTP endpoint in production).
    email_provider: str = "mock"
    smtp_host: str = "localhost"
    smtp_port: int = 1025
    smtp_username: str | None = None
    smtp_password: str | None = None
    smtp_use_tls: bool = False
    email_from_address: str = "no-reply@health-platform.example"

    frontend_base_url: str = "http://localhost:3000"

    # --- Appointments --------------------------------------------------
    # Operationally-tunable defaults (spec sections 12.3, 18.2, 19.5,
    # 21.1-21.2, 35) — deliberately deployment-configurable since none of
    # these have a real per-service/per-provider policy source yet (no
    # such columns exist on `provider_services`; see
    # `appointments/domain/rules.py`'s module docstring for why this
    # module falls back to one platform-wide policy).
    appointment_hold_duration_minutes: int = 10
    appointment_max_active_holds_per_user: int = 3
    appointment_slot_generation_window_days: int = 60
    appointment_max_reschedule_count: int = 3
    appointment_reschedule_notice_hours: int = 4
    appointment_free_cancellation_hours_before: int = 24
    appointment_late_cancellation_fee_percentage: float = 50.0
    appointment_no_show_fee_percentage: float = 100.0
    appointment_patient_no_show_grace_minutes: int = 15
    appointment_provider_no_show_grace_minutes: int = 15
    appointment_scheduled_task_interval_seconds: float = 60.0

    # --- Screening evaluation ---------------------------------------------
    # Operationally-tunable defaults (spec sections 11.3, 4 principle 12) —
    # no per-service/per-provider policy source exists for these either,
    # same rationale as the Appointments settings above.
    screening_provider_review_due_minutes: int = 240
    # Never "ALLOWED" — a structural failure must never look low-risk
    # (spec section 4 principles 5-6).
    screening_failsafe_booking_eligibility: str = "REVIEW_REQUIRED"
    screening_default_country_code: str = "MZ"

    # --- Screening Runtime (Agent 2) ---------------------------------------
    # Spec section 25.9 requires a session expiry "according to policy" —
    # distinct from an assignment's own `dueAt` (spec 9.1's response
    # includes both). No per-template inactivity policy exists yet (Agent
    # 1 has no such column), so this is one platform-wide default, same
    # posture Appointments' own cancellation-policy config already takes
    # for the equivalent gap.
    screening_session_inactivity_expiry_hours: int = 72
    screening_scheduled_task_interval_seconds: float = 60.0

    # --- Consultations ---------------------------------------------------
    # Fernet key (32 url-safe base64-encoded bytes) used to encrypt clinical
    # note/message/incident content at rest (spec sections 16.2, 15.4,
    # 29.6). Same shape and dev-only-default posture as `mfa_encryption_key`
    # above — a real deployment MUST source this from a managed key service,
    # not this default (see the module handoff's encryption ADR).
    consultation_content_encryption_key: str = "CHANGE_ME_dev_only_fernet_key_44_chars_______="
    # Shared secret required on the trusted presence callbacks
    # (`/presence/joined`, `/presence/left`) and the realtime-provider
    # webhook endpoint, via `X-Internal-Service-Token` — this codebase has
    # no service-to-service auth layer yet (see the module handoff), so a
    # constant-time-compared shared secret is the pragmatic stand-in.
    internal_service_token: str = "CHANGE_ME_dev_only_internal_service_token"
    # Operationally-tunable defaults (spec sections 11.1, 12.3, 16.2,
    # 31.2) — same "no per-service/per-provider policy source yet"
    # rationale already documented for the Appointments settings above.
    consultation_provisioning_lead_minutes: int = 30
    consultation_provisioning_retry_cutoff_minutes: int = 5
    consultation_room_expiry_minutes_after_end: int = 60
    consultation_join_window_before_minutes: int = 15
    consultation_join_window_after_minutes: int = 45
    consultation_join_token_expire_minutes: int = 15
    consultation_documentation_due_hours: int = 24
    consultation_message_max_length: int = 4000
    consultation_scheduled_task_interval_seconds: float = 60.0
    consultation_attachment_max_file_size_bytes: int = 10 * 1024 * 1024

    # --- Prescriptions -----------------------------------------------------
    # Operationally-tunable defaults (spec sections 5.4/17.3's validation
    # freshness window, 6.1's default validity period, 13.9/18.3's claim
    # duration) — same "no per-jurisdiction policy source yet" rationale
    # already documented for the Appointments/Consultations settings above;
    # spec section 35 explicitly defers these exact values to business/
    # clinical/legal approval before production launch.
    prescription_validation_freshness_minutes: int = 5
    prescription_default_validity_days: int = 30
    prescription_access_grant_max_hours: int = 72
    prescription_dispense_claim_max_seconds: int = 3600
    prescription_dispense_claim_default_seconds: int = 900
    prescription_verification_max_attempts: int = 5
    prescription_verification_lockout_minutes: int = 15
    prescription_scheduled_task_interval_seconds: float = 60.0
    # Used when a draft is created without an explicit jurisdiction (e.g.
    # `ConsultationPrescriptionAdapter`, which has no jurisdiction input to
    # forward from `PrescriptionRequestIn`) — same "no per-jurisdiction
    # policy source yet" gap as `screening_default_country_code`.
    prescription_default_jurisdiction_country_code: str = "MZ"

    # --- Orders ------------------------------------------------------------
    # Operationally-tunable defaults (spec sections 8.4's checkout TTL,
    # 7.6's payment deadline, 24.1's scheduled-job cadence). Same "no
    # per-seller/per-jurisdiction policy source yet" rationale as the
    # settings above: the spec expects these to come from a seller or
    # marketplace policy record, and no such record exists in this build.
    order_checkout_ttl_minutes: int = 15
    order_payment_deadline_minutes: int = 30
    # How long a pharmacist has to accept or reject a placed prescription
    # order before the reserved stock is released and the order expires
    # (spec 7.6's action deadline). Generous next to the payment deadline
    # on purpose: this clock runs against a dispensary's working day, not
    # against a customer sitting at a checkout page.
    order_seller_response_deadline_minutes: int = 1440
    order_scheduled_task_interval_seconds: float = 60.0
    order_scheduled_task_batch_size: int = 100

    # --- Nutrition -----------------------------------------------------------
    # Fernet key (32 url-safe base64-encoded bytes) encrypting the module's
    # clinical free-text at rest: engagement closure comments, assessment
    # interpreted summaries, and goal descriptions. Same shape and
    # dev-only-default posture as `consultation_content_encryption_key`.
    #
    # Added 2026-08-01. Those three columns were named `*_encrypted` but
    # stored plaintext, because no key was provisioned for this module — a
    # name that promised protection the data did not have. See
    # `app/modules/nutrition/infrastructure/crypto.py`.
    nutrition_content_encryption_key: str = "CHANGE_ME_dev_only_fernet_key_44_chars_______="

    @property
    def is_production(self) -> bool:
        return self.environment.lower() in {"production", "prod"}

    def insecure_default_secrets(self) -> list[str]:
        """Names of security-critical secrets still set to their dev-only
        placeholder. Empty when every secret has been overridden."""
        return [
            name
            for name in _PRODUCTION_REQUIRED_SECRETS
            if str(getattr(self, name)).startswith(_INSECURE_DEFAULT_MARKER)
        ]

    def validate_for_production(self) -> None:
        """Refuse to run in production while any security-critical secret
        still carries its insecure dev-only default. Shipping the checked-in
        placeholders would let anyone forge access/refresh tokens, decrypt
        MFA secrets and clinical content, and call trusted internal
        endpoints. A no-op outside production."""
        if not self.is_production:
            return
        insecure = self.insecure_default_secrets()
        if insecure:
            raise RuntimeError(
                "Refusing to start in production: the following secrets still use "
                "their insecure dev-only defaults and must be provided via "
                f"environment variables: {', '.join(insecure)}."
            )


@lru_cache
def get_settings() -> Settings:
    return Settings()
