"""FastAPI dependency wiring for the Consultation module. Same rationale
as every other module's `api/deps.py`: each factory builds a fresh set of
repositories/adapters bound to the current request's `AsyncSession`.
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import Depends, Header
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.database import get_db
from app.core.exceptions import PermissionDeniedError, UnauthorizedError
from app.modules.consultations.application.appointment_event_service import AppointmentEventService
from app.modules.consultations.application.attachment_service import AttachmentService
from app.modules.consultations.application.consent_service import ConsentService
from app.modules.consultations.application.creation_service import CreationService
from app.modules.consultations.application.diagnosis_service import DiagnosisService
from app.modules.consultations.application.join_access_service import (
    ConnectionCheckService,
    JoinAccessService,
)
from app.modules.consultations.application.lifecycle_service import LifecycleService
from app.modules.consultations.application.message_service import MessageService
from app.modules.consultations.application.note_service import NoteService
from app.modules.consultations.application.observation_service import ObservationService
from app.modules.consultations.application.outcome_orchestration_service import OutcomeOrchestrationService
from app.modules.consultations.application.participant_service import ParticipantService
from app.modules.consultations.application.presence_service import PresenceService
from app.modules.consultations.application.provisioning_service import ProvisioningService
from app.modules.consultations.application.query_service import ConsultationQueryService
from app.modules.consultations.application.recording_service import RecordingService
from app.modules.consultations.application.summary_service import SummaryService
from app.modules.consultations.application.webhook_service import WebhookService
from app.modules.consultations.infrastructure.appointments_adapter import AppointmentsAdapter
from app.modules.consultations.infrastructure.crypto import ContentCipher
from app.modules.consultations.infrastructure.identity_adapter import IdentityAdapter
from app.modules.consultations.infrastructure.providers_adapter import ProvidersAdapter
from app.modules.consultations.infrastructure.realtime_adapter import RealtimePort, get_realtime_adapter
from app.modules.consultations.infrastructure.repositories import (
    SqlAlchemyAccessGrantRepository,
    SqlAlchemyAttachmentRepository,
    SqlAlchemyCommunicationSessionRepository,
    SqlAlchemyConsentRepository,
    SqlAlchemyConsultationRepository,
    SqlAlchemyDiagnosisRepository,
    SqlAlchemyIncidentRepository,
    SqlAlchemyMessageReceiptRepository,
    SqlAlchemyMessageRepository,
    SqlAlchemyNoteRepository,
    SqlAlchemyNoteSignatureRepository,
    SqlAlchemyNoteVersionRepository,
    SqlAlchemyObservationRepository,
    SqlAlchemyOutboxRepository,
    SqlAlchemyOutcomeRepository,
    SqlAlchemyParticipantRepository,
    SqlAlchemyPresenceSessionRepository,
    SqlAlchemyProcessedEventRepository,
    SqlAlchemyRecordingConsentRepository,
    SqlAlchemyRecordingRepository,
    SqlAlchemyStatusHistoryRepository,
)
from app.modules.identity.api.deps import CurrentAuth
from app.modules.identity.application.identity_ports import IdentityQueryService
from app.modules.identity.infrastructure.repositories import (
    SqlAlchemyRoleRepository,
    SqlAlchemyUserRepository,
)
from app.modules.prescriptions.infrastructure.consultation_prescription_adapter import (
    ConsultationPrescriptionAdapter,
)
from app.modules.providers.application.provider_ports import ProviderQueryService
from app.modules.providers.infrastructure.repositories import (
    SqlAlchemyLocationRepository,
    SqlAlchemyProviderRepository,
    SqlAlchemyServiceRepository,
)
from app.shared.documents.port import get_document_adapter
from app.shared.referrals.port import get_referral_adapter

DbSession = Annotated[AsyncSession, Depends(get_db)]
SettingsDep = Annotated[Settings, Depends(get_settings)]


async def flush_and_refresh(db: AsyncSession, *objects) -> None:
    """Call after a route mutates an already-persistent entity and is about
    to serialize it in the response — see
    `app.modules.providers.api.deps.flush_and_refresh`'s docstring for why
    this is a hard requirement under async SQLAlchemy.
    """
    await db.flush()
    for obj in objects:
        await db.refresh(obj)


def _repos(db: AsyncSession) -> dict:
    return {
        "consultation": SqlAlchemyConsultationRepository(db),
        "participant": SqlAlchemyParticipantRepository(db),
        "consent": SqlAlchemyConsentRepository(db),
        "communication_session": SqlAlchemyCommunicationSessionRepository(db),
        "access_grant": SqlAlchemyAccessGrantRepository(db),
        "presence": SqlAlchemyPresenceSessionRepository(db),
        "message": SqlAlchemyMessageRepository(db),
        "message_receipt": SqlAlchemyMessageReceiptRepository(db),
        "note": SqlAlchemyNoteRepository(db),
        "note_version": SqlAlchemyNoteVersionRepository(db),
        "note_signature": SqlAlchemyNoteSignatureRepository(db),
        "diagnosis": SqlAlchemyDiagnosisRepository(db),
        "observation": SqlAlchemyObservationRepository(db),
        "attachment": SqlAlchemyAttachmentRepository(db),
        "outcome": SqlAlchemyOutcomeRepository(db),
        "recording": SqlAlchemyRecordingRepository(db),
        "recording_consent": SqlAlchemyRecordingConsentRepository(db),
        "status_history": SqlAlchemyStatusHistoryRepository(db),
        "incident": SqlAlchemyIncidentRepository(db),
        "processed_event": SqlAlchemyProcessedEventRepository(db),
        "outbox": SqlAlchemyOutboxRepository(db),
    }


def _providers_adapter(db: AsyncSession) -> ProvidersAdapter:
    return ProvidersAdapter(
        ProviderQueryService(
            SqlAlchemyProviderRepository(db), SqlAlchemyServiceRepository(db), SqlAlchemyLocationRepository(db)
        )
    )


def _identity_adapter(db: AsyncSession) -> IdentityAdapter:
    return IdentityAdapter(IdentityQueryService(SqlAlchemyUserRepository(db), SqlAlchemyRoleRepository(db)))


def _appointments_adapter(db: AsyncSession) -> AppointmentsAdapter:
    return AppointmentsAdapter(db)


def _cipher(settings: Settings) -> ContentCipher:
    return ContentCipher(settings.consultation_content_encryption_key)


def get_creation_service(db: DbSession, settings: SettingsDep) -> CreationService:
    r = _repos(db)
    return CreationService(
        r["consultation"],
        r["participant"],
        r["status_history"],
        r["outbox"],
        _appointments_adapter(db),
        _providers_adapter(db),
        _identity_adapter(db),
        settings,
    )


def get_appointment_event_service(db: DbSession, settings: SettingsDep) -> AppointmentEventService:
    r = _repos(db)
    return AppointmentEventService(
        r["consultation"],
        r["participant"],
        r["access_grant"],
        r["communication_session"],
        r["status_history"],
        r["incident"],
        r["outbox"],
        settings,
    )


def get_consultation_query_service(db: DbSession) -> ConsultationQueryService:
    r = _repos(db)
    return ConsultationQueryService(
        r["consultation"], r["participant"], r["consent"], r["status_history"], r["incident"]
    )


def _realtime_adapter() -> RealtimePort:
    return get_realtime_adapter()


def get_provisioning_service(db: DbSession, settings: SettingsDep) -> ProvisioningService:
    r = _repos(db)
    return ProvisioningService(
        r["consultation"], r["communication_session"], r["status_history"], r["outbox"], _realtime_adapter(), settings
    )


def get_join_access_service(db: DbSession, settings: SettingsDep) -> JoinAccessService:
    r = _repos(db)
    return JoinAccessService(
        r["consultation"],
        r["participant"],
        r["communication_session"],
        r["access_grant"],
        _realtime_adapter(),
        settings,
    )


def get_connection_check_service(db: DbSession) -> ConnectionCheckService:
    r = _repos(db)
    return ConnectionCheckService(r["consultation"], r["participant"])


def get_presence_service(db: DbSession) -> PresenceService:
    r = _repos(db)
    return PresenceService(r["consultation"], r["participant"], r["communication_session"], r["presence"])


def get_consent_service(db: DbSession) -> ConsentService:
    r = _repos(db)
    return ConsentService(
        r["consultation"], r["participant"], r["consent"], r["incident"], r["outbox"], _identity_adapter(db)
    )


def get_participant_service(db: DbSession) -> ParticipantService:
    r = _repos(db)
    return ParticipantService(
        r["consultation"], r["participant"], r["access_grant"], r["presence"], r["outbox"], _identity_adapter(db)
    )


def get_message_service(db: DbSession, settings: SettingsDep) -> MessageService:
    r = _repos(db)
    return MessageService(
        r["consultation"], r["participant"], r["message"], r["attachment"], r["outbox"], _cipher(settings), settings
    )


def get_attachment_service(db: DbSession, settings: SettingsDep) -> AttachmentService:
    r = _repos(db)
    return AttachmentService(
        r["consultation"], r["participant"], r["attachment"], r["outbox"], get_document_adapter(), settings
    )


def get_note_service(db: DbSession, settings: SettingsDep) -> NoteService:
    r = _repos(db)
    return NoteService(
        r["consultation"],
        r["note"],
        r["note_version"],
        r["note_signature"],
        r["outbox"],
        _providers_adapter(db),
        _cipher(settings),
        settings,
    )


def get_summary_service(db: DbSession, settings: SettingsDep) -> SummaryService:
    r = _repos(db)
    return SummaryService(
        r["consultation"], r["note"], r["note_version"], r["diagnosis"], r["outcome"], _cipher(settings)
    )


def get_diagnosis_service(db: DbSession) -> DiagnosisService:
    r = _repos(db)
    return DiagnosisService(r["consultation"], r["diagnosis"], r["outbox"])


def get_observation_service(db: DbSession) -> ObservationService:
    r = _repos(db)
    return ObservationService(r["consultation"], r["observation"], r["outbox"])


def get_outcome_orchestration_service(db: DbSession, settings: SettingsDep) -> OutcomeOrchestrationService:
    r = _repos(db)
    return OutcomeOrchestrationService(
        r["consultation"],
        r["outcome"],
        r["note"],
        r["incident"],
        r["outbox"],
        _providers_adapter(db),
        ConsultationPrescriptionAdapter(db, settings),
        get_referral_adapter(),
        _cipher(settings),
    )


def get_lifecycle_service(db: DbSession, settings: SettingsDep) -> LifecycleService:
    r = _repos(db)
    return LifecycleService(
        r["consultation"],
        r["participant"],
        r["communication_session"],
        r["presence"],
        r["outcome"],
        r["incident"],
        r["status_history"],
        r["outbox"],
        _appointments_adapter(db),
        _cipher(settings),
    )


def get_recording_service(db: DbSession) -> RecordingService:
    r = _repos(db)
    return RecordingService(
        r["consultation"],
        r["participant"],
        r["communication_session"],
        r["consent"],
        r["recording"],
        r["recording_consent"],
        r["outbox"],
        _realtime_adapter(),
    )


def get_webhook_service(db: DbSession) -> WebhookService:
    r = _repos(db)
    return WebhookService(
        r["consultation"],
        r["communication_session"],
        r["recording"],
        r["processed_event"],
        r["outbox"],
        _realtime_adapter(),
    )


async def require_provider_id(auth: CurrentAuth, db: DbSession) -> uuid.UUID:
    provider = await _providers_adapter(db).get_provider_by_user_id(auth.user.id)
    if provider is None:
        raise PermissionDeniedError("No provider profile exists for this account.")
    return provider.id


async def require_mfa_verified(auth: CurrentAuth) -> CurrentAuth:
    """Spec 29.1: providers must use MFA for sensitive actions (note
    signing, recording start, participant invitation, forced termination).
    Backed by the `mfaVerified` access-token claim set at login/MFA-
    challenge time — see `app.modules.identity.application.tokens`.
    """
    if not auth.claims.mfa_verified:
        raise UnauthorizedError("MFA_REQUIRED", "Multi-factor authentication is required for this action.")
    return auth


CurrentProviderId = Annotated[uuid.UUID, Depends(require_provider_id)]
MfaVerifiedAuth = Annotated[CurrentAuth, Depends(require_mfa_verified)]


async def require_internal_service_token(
    settings: SettingsDep,
    x_internal_service_token: Annotated[str | None, Header(alias="X-Internal-Service-Token")] = None,
) -> None:
    """Gates the trusted presence callbacks and the realtime webhook
    endpoint (spec 13.2: "MUST require service authentication or a
    validated provider webhook; they are not ordinary client self-report
    endpoints"). This codebase has no service-to-service auth layer for
    any module yet, so a constant-time-compared shared secret is the
    pragmatic stand-in — see the module handoff for what a real deployment
    needs instead (mTLS, a service mesh, or per-caller signed JWTs).
    """
    import hmac

    if not x_internal_service_token or not hmac.compare_digest(
        x_internal_service_token, settings.internal_service_token
    ):
        raise UnauthorizedError("INTERNAL_SERVICE_TOKEN_INVALID", "A valid internal service token is required.")


InternalServiceAuth = Annotated[None, Depends(require_internal_service_token)]
