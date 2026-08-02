"""FastAPI dependency wiring for the Prescriptions module. Same rationale
as every other module's `api/deps.py`: each factory builds a fresh set of
repositories/adapters bound to the current request's `AsyncSession`.
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.database import get_db
from app.core.exceptions import PermissionDeniedError
from app.modules.identity.api.deps import CurrentAuth
from app.modules.identity.application.identity_ports import IdentityQueryService
from app.modules.identity.infrastructure.repositories import (
    SqlAlchemyRoleRepository,
    SqlAlchemyUserRepository,
)
from app.modules.prescriptions.application.backoffice_service import BackOfficeService
from app.modules.prescriptions.application.dispensing_service import DispensingService
from app.modules.prescriptions.application.document_access_service import DocumentAccessService
from app.modules.prescriptions.application.draft_service import DraftService
from app.modules.prescriptions.application.fulfilment_query_service import FulfilmentQueryService
from app.modules.prescriptions.application.issuance_service import IssuanceService
from app.modules.prescriptions.application.lifecycle_service import LifecycleService
from app.modules.prescriptions.application.pharmacy_service import PharmacyReviewService
from app.modules.prescriptions.application.query_service import PrescriptionQueryService
from app.modules.prescriptions.application.recall_service import RecallService
from app.modules.prescriptions.application.validation_service import ValidationService
from app.modules.prescriptions.infrastructure.consultations_adapter import ConsultationsAdapter
from app.modules.prescriptions.infrastructure.identity_adapter import IdentityAdapter
from app.modules.prescriptions.infrastructure.pharmacies_adapter import PharmaciesAdapter
from app.modules.prescriptions.infrastructure.providers_adapter import ProvidersAdapter
from app.modules.prescriptions.infrastructure.repositories import (
    SqlAlchemyAccessGrantRepository,
    SqlAlchemyClarificationRepository,
    SqlAlchemyDispensationItemRepository,
    SqlAlchemyDispensationRepository,
    SqlAlchemyDispensationReversalRepository,
    SqlAlchemyDispenseClaimItemRepository,
    SqlAlchemyDispenseClaimRepository,
    SqlAlchemyDocumentRepository,
    SqlAlchemyItemBalanceRepository,
    SqlAlchemyOutboxRepository,
    SqlAlchemyPharmacyReviewRepository,
    SqlAlchemyPrescriptionItemRepository,
    SqlAlchemyPrescriptionRepository,
    SqlAlchemyProcessedEventRepository,
    SqlAlchemySafetyAcknowledgementRepository,
    SqlAlchemySignatureRepository,
    SqlAlchemyStatusHistoryRepository,
    SqlAlchemySubstitutionRepository,
    SqlAlchemyValidationFindingRepository,
    SqlAlchemyValidationRunRepository,
)
from app.modules.prescriptions.infrastructure.safety_context_adapter import get_safety_context_adapter
from app.modules.providers.application.provider_ports import ProviderQueryService
from app.modules.providers.infrastructure.repositories import (
    SqlAlchemyLocationRepository,
    SqlAlchemyProviderRepository,
    SqlAlchemyServiceRepository,
)
from app.shared.clinical_safety.port import get_clinical_safety_adapter
from app.shared.documents.port import get_document_adapter
from app.shared.medication_catalogue.port import get_medication_catalogue_adapter
from app.shared.signing.port import get_signing_adapter

DbSession = Annotated[AsyncSession, Depends(get_db)]
SettingsDep = Annotated[Settings, Depends(get_settings)]


async def flush_and_refresh(db: AsyncSession, *objects) -> None:
    await db.flush()
    for obj in objects:
        await db.refresh(obj)


def _repos(db: AsyncSession) -> dict:
    return {
        "prescription": SqlAlchemyPrescriptionRepository(db),
        "item": SqlAlchemyPrescriptionItemRepository(db),
        "balance": SqlAlchemyItemBalanceRepository(db),
        "validation_run": SqlAlchemyValidationRunRepository(db),
        "finding": SqlAlchemyValidationFindingRepository(db),
        "ack": SqlAlchemySafetyAcknowledgementRepository(db),
        "signature": SqlAlchemySignatureRepository(db),
        "document": SqlAlchemyDocumentRepository(db),
        "access_grant": SqlAlchemyAccessGrantRepository(db),
        "pharmacy_review": SqlAlchemyPharmacyReviewRepository(db),
        "clarification": SqlAlchemyClarificationRepository(db),
        "substitution": SqlAlchemySubstitutionRepository(db),
        "dispense_claim": SqlAlchemyDispenseClaimRepository(db),
        "dispense_claim_item": SqlAlchemyDispenseClaimItemRepository(db),
        "dispensation": SqlAlchemyDispensationRepository(db),
        "dispensation_item": SqlAlchemyDispensationItemRepository(db),
        "dispensation_reversal": SqlAlchemyDispensationReversalRepository(db),
        "status_history": SqlAlchemyStatusHistoryRepository(db),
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


def _consultations_adapter(db: AsyncSession) -> ConsultationsAdapter:
    return ConsultationsAdapter(db)


def _pharmacies_adapter(db: AsyncSession) -> PharmaciesAdapter:
    return PharmaciesAdapter(db)


def get_draft_service(db: DbSession, settings: SettingsDep) -> DraftService:
    r = _repos(db)
    return DraftService(
        r["prescription"],
        r["item"],
        r["status_history"],
        r["outbox"],
        _identity_adapter(db),
        _providers_adapter(db),
        _consultations_adapter(db),
        get_medication_catalogue_adapter(),
        settings,
    )


def get_validation_service(db: DbSession, settings: SettingsDep) -> ValidationService:
    r = _repos(db)
    return ValidationService(
        r["prescription"],
        r["item"],
        r["validation_run"],
        r["finding"],
        r["ack"],
        r["outbox"],
        _providers_adapter(db),
        get_medication_catalogue_adapter(),
        get_clinical_safety_adapter(),
        get_safety_context_adapter(),
        settings,
    )


def get_issuance_service(db: DbSession, settings: SettingsDep) -> IssuanceService:
    r = _repos(db)
    return IssuanceService(
        r["prescription"],
        r["item"],
        r["balance"],
        r["signature"],
        r["status_history"],
        r["outbox"],
        get_validation_service(db, settings),
        _providers_adapter(db),
        _identity_adapter(db),
        get_signing_adapter(settings.token_hash_pepper),
        get_lifecycle_service(db, settings),
        settings,
    )


def get_lifecycle_service(db: DbSession, settings: SettingsDep) -> LifecycleService:
    r = _repos(db)
    return LifecycleService(
        r["prescription"],
        r["item"],
        r["balance"],
        r["dispense_claim"],
        r["dispense_claim_item"],
        r["access_grant"],
        r["status_history"],
        r["outbox"],
        _providers_adapter(db),
        _consultations_adapter(db),
        settings,
    )


def get_query_service(db: DbSession) -> PrescriptionQueryService:
    r = _repos(db)
    return PrescriptionQueryService(r["prescription"], r["item"])


def get_fulfilment_query_service(db: DbSession) -> FulfilmentQueryService:
    r = _repos(db)
    return FulfilmentQueryService(
        r["prescription"],
        r["item"],
        r["balance"],
        r["dispensation"],
        r["dispensation_item"],
        r["dispensation_reversal"],
        r["access_grant"],
        _pharmacies_adapter(db),
    )


def get_document_access_service(db: DbSession, settings: SettingsDep) -> DocumentAccessService:
    r = _repos(db)
    return DocumentAccessService(
        r["prescription"], r["document"], r["access_grant"], r["outbox"], get_document_adapter(), settings
    )


def get_pharmacy_review_service(db: DbSession, settings: SettingsDep) -> PharmacyReviewService:
    r = _repos(db)
    return PharmacyReviewService(
        r["prescription"],
        r["item"],
        r["balance"],
        r["access_grant"],
        r["signature"],
        r["pharmacy_review"],
        r["clarification"],
        r["substitution"],
        get_medication_catalogue_adapter(),
        r["status_history"],
        r["outbox"],
        _pharmacies_adapter(db),
        settings,
    )


def get_dispensing_service(db: DbSession, settings: SettingsDep) -> DispensingService:
    r = _repos(db)
    return DispensingService(
        r["prescription"],
        r["item"],
        r["balance"],
        r["pharmacy_review"],
        r["access_grant"],
        r["substitution"],
        r["dispense_claim"],
        r["dispense_claim_item"],
        r["dispensation"],
        r["dispensation_item"],
        r["dispensation_reversal"],
        r["status_history"],
        r["outbox"],
        _pharmacies_adapter(db),
        settings,
    )


def get_backoffice_service(db: DbSession, settings: SettingsDep) -> BackOfficeService:
    r = _repos(db)
    return BackOfficeService(
        r["prescription"],
        r["item"],
        r["balance"],
        r["signature"],
        r["status_history"],
        r["outbox"],
        get_signing_adapter(settings.token_hash_pepper),
        settings,
    )


def get_recall_service(db: DbSession) -> RecallService:
    r = _repos(db)
    return RecallService(
        r["prescription"],
        r["item"],
        r["balance"],
        r["status_history"],
        r["outbox"],
        get_medication_catalogue_adapter(),
    )


async def require_provider_id(auth: CurrentAuth, db: DbSession) -> uuid.UUID:
    provider = await _providers_adapter(db).get_provider_by_user_id(auth.user.id)
    if provider is None:
        raise PermissionDeniedError("No provider profile exists for this account.")
    return provider.id


CurrentProviderId = Annotated[uuid.UUID, Depends(require_provider_id)]
