"""SQLAlchemy implementations of the repository ports declared in
`domain/repositories.py`. Same conventions as
`app.modules.consultations.infrastructure.repositories`.
"""

from __future__ import annotations

import datetime
import uuid

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.prescriptions.domain.models import (
    EventOutbox,
    Prescription,
    PrescriptionAccessGrant,
    PrescriptionClarificationCase,
    PrescriptionDispensation,
    PrescriptionDispensationItem,
    PrescriptionDispensationReversal,
    PrescriptionDispenseClaim,
    PrescriptionDispenseClaimItem,
    PrescriptionDocument,
    PrescriptionItem,
    PrescriptionItemBalance,
    PrescriptionPharmacyReview,
    PrescriptionProcessedEvent,
    PrescriptionSafetyAcknowledgement,
    PrescriptionSignature,
    PrescriptionStatusHistory,
    PrescriptionSubstitutionRequest,
    PrescriptionValidationFinding,
    PrescriptionValidationRun,
)


class SqlAlchemyPrescriptionRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, prescription: Prescription) -> None:
        self._session.add(prescription)
        await self._session.flush()

    async def get_by_id(self, prescription_id: uuid.UUID) -> Prescription | None:
        stmt = select(Prescription).where(Prescription.id == prescription_id, Prescription.deleted_at.is_(None))
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_by_id_for_update(self, prescription_id: uuid.UUID) -> Prescription | None:
        stmt = (
            select(Prescription)
            .where(Prescription.id == prescription_id, Prescription.deleted_at.is_(None))
            .with_for_update()
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_by_number(self, prescription_number: str) -> Prescription | None:
        stmt = select(Prescription).where(Prescription.prescription_number == prescription_number)
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def count_for_year(self, year: int, jurisdiction_country_code: str) -> int:
        prefix = f"RX-{jurisdiction_country_code}-{year}-%"
        stmt = select(func.count()).select_from(Prescription).where(Prescription.prescription_number.like(prefix))
        return (await self._session.execute(stmt)).scalar_one()

    async def list_for_patient(
        self, patient_id: uuid.UUID, *, status: list[str] | None = None, page: int = 0, size: int = 20
    ) -> tuple[list[Prescription], int]:
        conditions = [Prescription.patient_id == patient_id, Prescription.deleted_at.is_(None)]
        if status:
            conditions.append(Prescription.clinical_status.in_(status))
        total = (
            await self._session.execute(select(func.count()).select_from(Prescription).where(*conditions))
        ).scalar_one()
        stmt = (
            select(Prescription)
            .where(*conditions)
            .order_by(Prescription.created_at.desc())
            .offset(page * size)
            .limit(size)
        )
        rows = list((await self._session.execute(stmt)).scalars().all())
        return rows, total

    async def list_for_provider(
        self, provider_id: uuid.UUID, *, status: list[str] | None = None, page: int = 0, size: int = 20
    ) -> tuple[list[Prescription], int]:
        conditions = [Prescription.prescriber_provider_id == provider_id, Prescription.deleted_at.is_(None)]
        if status:
            conditions.append(Prescription.clinical_status.in_(status))
        total = (
            await self._session.execute(select(func.count()).select_from(Prescription).where(*conditions))
        ).scalar_one()
        stmt = (
            select(Prescription)
            .where(*conditions)
            .order_by(Prescription.created_at.desc())
            .offset(page * size)
            .limit(size)
        )
        rows = list((await self._session.execute(stmt)).scalars().all())
        return rows, total

    async def search(
        self,
        *,
        prescription_number: str | None = None,
        patient_id: uuid.UUID | None = None,
        prescriber_provider_id: uuid.UUID | None = None,
        status: str | None = None,
        fulfilment_status: str | None = None,
        page: int = 0,
        size: int = 20,
    ) -> tuple[list[Prescription], int]:
        conditions = [Prescription.deleted_at.is_(None)]
        if prescription_number:
            conditions.append(Prescription.prescription_number == prescription_number)
        if patient_id:
            conditions.append(Prescription.patient_id == patient_id)
        if prescriber_provider_id:
            conditions.append(Prescription.prescriber_provider_id == prescriber_provider_id)
        if status:
            conditions.append(Prescription.clinical_status == status)
        if fulfilment_status:
            conditions.append(Prescription.fulfilment_status == fulfilment_status)
        total = (
            await self._session.execute(select(func.count()).select_from(Prescription).where(*conditions))
        ).scalar_one()
        stmt = (
            select(Prescription)
            .where(*conditions)
            .order_by(Prescription.created_at.desc())
            .offset(page * size)
            .limit(size)
        )
        rows = list((await self._session.execute(stmt)).scalars().all())
        return rows, total

    async def list_lineage(self, root_prescription_id: uuid.UUID) -> list[Prescription]:
        stmt = (
            select(Prescription)
            .where(Prescription.root_prescription_id == root_prescription_id)
            .order_by(Prescription.created_at)
        )
        return list((await self._session.execute(stmt)).scalars().all())

    async def list_expiry_candidates(self, *, now: datetime.datetime, limit: int = 500) -> list[Prescription]:
        stmt = (
            select(Prescription)
            .where(
                Prescription.clinical_status == "ISSUED",
                Prescription.expires_at.is_not(None),
                Prescription.expires_at <= now,
            )
            .order_by(Prescription.expires_at)
            .limit(limit)
        )
        return list((await self._session.execute(stmt)).scalars().all())

    async def flush(self) -> None:
        await self._session.flush()


class SqlAlchemyPrescriptionItemRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, item: PrescriptionItem) -> None:
        self._session.add(item)
        await self._session.flush()

    async def get_by_id(self, item_id: uuid.UUID) -> PrescriptionItem | None:
        return await self._session.get(PrescriptionItem, item_id)

    async def get_by_id_for_update(self, item_id: uuid.UUID) -> PrescriptionItem | None:
        stmt = select(PrescriptionItem).where(PrescriptionItem.id == item_id).with_for_update()
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def list_for_prescription(self, prescription_id: uuid.UUID) -> list[PrescriptionItem]:
        stmt = (
            select(PrescriptionItem)
            .where(PrescriptionItem.prescription_id == prescription_id)
            .order_by(PrescriptionItem.sequence_number)
        )
        return list((await self._session.execute(stmt)).scalars().all())

    async def next_sequence_number(self, prescription_id: uuid.UUID) -> int:
        stmt = select(func.coalesce(func.max(PrescriptionItem.sequence_number), 0)).where(
            PrescriptionItem.prescription_id == prescription_id
        )
        current_max = (await self._session.execute(stmt)).scalar_one()
        return current_max + 1

    async def remove(self, item: PrescriptionItem) -> None:
        await self._session.delete(item)
        await self._session.flush()

    async def list_active_prescription_ids_for_catalogue_item(self, catalogue_item_id: uuid.UUID) -> list[uuid.UUID]:
        stmt = (
            select(PrescriptionItem.prescription_id)
            .where(
                PrescriptionItem.medication_catalogue_item_id == catalogue_item_id,
                PrescriptionItem.item_status == "ACTIVE",
            )
            .distinct()
        )
        return list((await self._session.execute(stmt)).scalars().all())

    async def flush(self) -> None:
        await self._session.flush()


class SqlAlchemyItemBalanceRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, balance: PrescriptionItemBalance) -> None:
        self._session.add(balance)
        await self._session.flush()

    async def get_for_item(self, prescription_item_id: uuid.UUID) -> PrescriptionItemBalance | None:
        return await self._session.get(PrescriptionItemBalance, prescription_item_id)

    async def get_for_item_for_update(self, prescription_item_id: uuid.UUID) -> PrescriptionItemBalance | None:
        stmt = (
            select(PrescriptionItemBalance)
            .where(PrescriptionItemBalance.prescription_item_id == prescription_item_id)
            .with_for_update()
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def flush(self) -> None:
        await self._session.flush()


class SqlAlchemyValidationRunRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, run: PrescriptionValidationRun) -> None:
        self._session.add(run)
        await self._session.flush()

    async def get_by_id(self, run_id: uuid.UUID) -> PrescriptionValidationRun | None:
        return await self._session.get(PrescriptionValidationRun, run_id)

    async def list_for_prescription(self, prescription_id: uuid.UUID) -> list[PrescriptionValidationRun]:
        stmt = (
            select(PrescriptionValidationRun)
            .where(PrescriptionValidationRun.prescription_id == prescription_id)
            .order_by(PrescriptionValidationRun.initiated_at.desc())
        )
        return list((await self._session.execute(stmt)).scalars().all())

    async def flush(self) -> None:
        await self._session.flush()


class SqlAlchemyValidationFindingRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, finding: PrescriptionValidationFinding) -> None:
        self._session.add(finding)
        await self._session.flush()

    async def get_by_id(self, finding_id: uuid.UUID) -> PrescriptionValidationFinding | None:
        return await self._session.get(PrescriptionValidationFinding, finding_id)

    async def get_by_id_for_update(self, finding_id: uuid.UUID) -> PrescriptionValidationFinding | None:
        stmt = (
            select(PrescriptionValidationFinding)
            .where(PrescriptionValidationFinding.id == finding_id)
            .with_for_update()
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def list_for_run(self, validation_run_id: uuid.UUID) -> list[PrescriptionValidationFinding]:
        stmt = select(PrescriptionValidationFinding).where(
            PrescriptionValidationFinding.validation_run_id == validation_run_id
        )
        return list((await self._session.execute(stmt)).scalars().all())

    async def flush(self) -> None:
        await self._session.flush()


class SqlAlchemySafetyAcknowledgementRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, ack: PrescriptionSafetyAcknowledgement) -> None:
        self._session.add(ack)
        await self._session.flush()

    async def list_for_finding(self, finding_id: uuid.UUID) -> list[PrescriptionSafetyAcknowledgement]:
        stmt = (
            select(PrescriptionSafetyAcknowledgement)
            .where(PrescriptionSafetyAcknowledgement.finding_id == finding_id)
            .order_by(PrescriptionSafetyAcknowledgement.created_at.desc())
        )
        return list((await self._session.execute(stmt)).scalars().all())


class SqlAlchemySignatureRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, signature: PrescriptionSignature) -> None:
        self._session.add(signature)
        await self._session.flush()

    async def get_for_prescription(self, prescription_id: uuid.UUID) -> PrescriptionSignature | None:
        stmt = select(PrescriptionSignature).where(PrescriptionSignature.prescription_id == prescription_id)
        return (await self._session.execute(stmt)).scalar_one_or_none()


class SqlAlchemyDocumentRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, document: PrescriptionDocument) -> None:
        self._session.add(document)
        await self._session.flush()

    async def get_by_id(self, document_id: uuid.UUID) -> PrescriptionDocument | None:
        return await self._session.get(PrescriptionDocument, document_id)

    async def get_active_for_prescription(
        self, prescription_id: uuid.UUID, *, document_type: str = "PRESCRIPTION_PDF"
    ) -> PrescriptionDocument | None:
        stmt = select(PrescriptionDocument).where(
            PrescriptionDocument.prescription_id == prescription_id,
            PrescriptionDocument.document_type == document_type,
            PrescriptionDocument.invalidated_at.is_(None),
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def flush(self) -> None:
        await self._session.flush()


class SqlAlchemyAccessGrantRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, grant: PrescriptionAccessGrant) -> None:
        self._session.add(grant)
        await self._session.flush()

    async def get_by_id(self, grant_id: uuid.UUID) -> PrescriptionAccessGrant | None:
        return await self._session.get(PrescriptionAccessGrant, grant_id)

    async def get_by_id_for_update(self, grant_id: uuid.UUID) -> PrescriptionAccessGrant | None:
        stmt = select(PrescriptionAccessGrant).where(PrescriptionAccessGrant.id == grant_id).with_for_update()
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_by_token_hash(self, token_hash: str) -> PrescriptionAccessGrant | None:
        stmt = select(PrescriptionAccessGrant).where(PrescriptionAccessGrant.access_token_hash == token_hash)
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def list_for_prescription(self, prescription_id: uuid.UUID) -> list[PrescriptionAccessGrant]:
        stmt = (
            select(PrescriptionAccessGrant)
            .where(PrescriptionAccessGrant.prescription_id == prescription_id)
            .order_by(PrescriptionAccessGrant.created_at.desc())
        )
        return list((await self._session.execute(stmt)).scalars().all())

    async def list_expired_active(self, *, now: datetime.datetime, limit: int = 500) -> list[PrescriptionAccessGrant]:
        stmt = (
            select(PrescriptionAccessGrant)
            .where(PrescriptionAccessGrant.status == "ACTIVE", PrescriptionAccessGrant.expires_at <= now)
            .limit(limit)
        )
        return list((await self._session.execute(stmt)).scalars().all())

    async def flush(self) -> None:
        await self._session.flush()


class SqlAlchemyPharmacyReviewRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, review: PrescriptionPharmacyReview) -> None:
        self._session.add(review)
        await self._session.flush()

    async def get_by_id(self, review_id: uuid.UUID) -> PrescriptionPharmacyReview | None:
        return await self._session.get(PrescriptionPharmacyReview, review_id)

    async def get_by_id_for_update(self, review_id: uuid.UUID) -> PrescriptionPharmacyReview | None:
        stmt = select(PrescriptionPharmacyReview).where(PrescriptionPharmacyReview.id == review_id).with_for_update()
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def list_for_prescription(self, prescription_id: uuid.UUID) -> list[PrescriptionPharmacyReview]:
        stmt = (
            select(PrescriptionPharmacyReview)
            .where(PrescriptionPharmacyReview.prescription_id == prescription_id)
            .order_by(PrescriptionPharmacyReview.created_at.desc())
        )
        return list((await self._session.execute(stmt)).scalars().all())

    async def flush(self) -> None:
        await self._session.flush()


class SqlAlchemyClarificationRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, case: PrescriptionClarificationCase) -> None:
        self._session.add(case)
        await self._session.flush()

    async def get_by_id(self, case_id: uuid.UUID) -> PrescriptionClarificationCase | None:
        return await self._session.get(PrescriptionClarificationCase, case_id)

    async def get_by_id_for_update(self, case_id: uuid.UUID) -> PrescriptionClarificationCase | None:
        stmt = (
            select(PrescriptionClarificationCase).where(PrescriptionClarificationCase.id == case_id).with_for_update()
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def list_for_prescription(self, prescription_id: uuid.UUID) -> list[PrescriptionClarificationCase]:
        stmt = (
            select(PrescriptionClarificationCase)
            .where(PrescriptionClarificationCase.prescription_id == prescription_id)
            .order_by(PrescriptionClarificationCase.opened_at.desc())
        )
        return list((await self._session.execute(stmt)).scalars().all())

    async def flush(self) -> None:
        await self._session.flush()


class SqlAlchemySubstitutionRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, request: PrescriptionSubstitutionRequest) -> None:
        self._session.add(request)
        await self._session.flush()

    async def get_by_id(self, request_id: uuid.UUID) -> PrescriptionSubstitutionRequest | None:
        return await self._session.get(PrescriptionSubstitutionRequest, request_id)

    async def get_by_id_for_update(self, request_id: uuid.UUID) -> PrescriptionSubstitutionRequest | None:
        stmt = (
            select(PrescriptionSubstitutionRequest)
            .where(PrescriptionSubstitutionRequest.id == request_id)
            .with_for_update()
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def list_for_item(self, prescription_item_id: uuid.UUID) -> list[PrescriptionSubstitutionRequest]:
        stmt = (
            select(PrescriptionSubstitutionRequest)
            .where(PrescriptionSubstitutionRequest.prescription_item_id == prescription_item_id)
            .order_by(PrescriptionSubstitutionRequest.created_at.desc())
        )
        return list((await self._session.execute(stmt)).scalars().all())

    async def flush(self) -> None:
        await self._session.flush()


class SqlAlchemyDispenseClaimRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, claim: PrescriptionDispenseClaim) -> None:
        self._session.add(claim)
        await self._session.flush()

    async def get_by_id(self, claim_id: uuid.UUID) -> PrescriptionDispenseClaim | None:
        return await self._session.get(PrescriptionDispenseClaim, claim_id)

    async def get_by_id_for_update(self, claim_id: uuid.UUID) -> PrescriptionDispenseClaim | None:
        stmt = select(PrescriptionDispenseClaim).where(PrescriptionDispenseClaim.id == claim_id).with_for_update()
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_by_idempotency_key(
        self, pharmacist_user_id: uuid.UUID, idempotency_key: str
    ) -> PrescriptionDispenseClaim | None:
        stmt = select(PrescriptionDispenseClaim).where(
            PrescriptionDispenseClaim.pharmacist_user_id == pharmacist_user_id,
            PrescriptionDispenseClaim.idempotency_key == idempotency_key,
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def list_active_for_prescription(self, prescription_id: uuid.UUID) -> list[PrescriptionDispenseClaim]:
        stmt = select(PrescriptionDispenseClaim).where(
            PrescriptionDispenseClaim.prescription_id == prescription_id, PrescriptionDispenseClaim.status == "ACTIVE"
        )
        return list((await self._session.execute(stmt)).scalars().all())

    async def list_expired_active(self, *, now: datetime.datetime, limit: int = 500) -> list[PrescriptionDispenseClaim]:
        stmt = (
            select(PrescriptionDispenseClaim)
            .where(PrescriptionDispenseClaim.status == "ACTIVE", PrescriptionDispenseClaim.expires_at <= now)
            .limit(limit)
        )
        return list((await self._session.execute(stmt)).scalars().all())

    async def flush(self) -> None:
        await self._session.flush()


class SqlAlchemyDispenseClaimItemRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, item: PrescriptionDispenseClaimItem) -> None:
        self._session.add(item)
        await self._session.flush()

    async def list_for_claim(self, dispense_claim_id: uuid.UUID) -> list[PrescriptionDispenseClaimItem]:
        stmt = select(PrescriptionDispenseClaimItem).where(
            PrescriptionDispenseClaimItem.dispense_claim_id == dispense_claim_id
        )
        return list((await self._session.execute(stmt)).scalars().all())


class SqlAlchemyDispensationRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, dispensation: PrescriptionDispensation) -> None:
        self._session.add(dispensation)
        await self._session.flush()

    async def get_by_id(self, dispensation_id: uuid.UUID) -> PrescriptionDispensation | None:
        return await self._session.get(PrescriptionDispensation, dispensation_id)

    async def get_by_idempotency_key(
        self, pharmacist_user_id: uuid.UUID, idempotency_key: str
    ) -> PrescriptionDispensation | None:
        stmt = select(PrescriptionDispensation).where(
            PrescriptionDispensation.pharmacist_user_id == pharmacist_user_id,
            PrescriptionDispensation.idempotency_key == idempotency_key,
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_by_claim_id(self, dispense_claim_id: uuid.UUID) -> PrescriptionDispensation | None:
        stmt = select(PrescriptionDispensation).where(PrescriptionDispensation.dispense_claim_id == dispense_claim_id)
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def list_for_prescription(self, prescription_id: uuid.UUID) -> list[PrescriptionDispensation]:
        stmt = (
            select(PrescriptionDispensation)
            .where(PrescriptionDispensation.prescription_id == prescription_id)
            .order_by(PrescriptionDispensation.dispensed_at.desc())
        )
        return list((await self._session.execute(stmt)).scalars().all())

    async def count_for_year(self, year: int) -> int:
        prefix = f"DISP-{year}-%"
        stmt = (
            select(func.count())
            .select_from(PrescriptionDispensation)
            .where(PrescriptionDispensation.dispensation_number.like(prefix))
        )
        return (await self._session.execute(stmt)).scalar_one()

    async def flush(self) -> None:
        await self._session.flush()


class SqlAlchemyDispensationItemRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, item: PrescriptionDispensationItem) -> None:
        self._session.add(item)
        await self._session.flush()

    async def get_by_id(self, item_id: uuid.UUID) -> PrescriptionDispensationItem | None:
        return await self._session.get(PrescriptionDispensationItem, item_id)

    async def get_by_id_for_update(self, item_id: uuid.UUID) -> PrescriptionDispensationItem | None:
        stmt = select(PrescriptionDispensationItem).where(PrescriptionDispensationItem.id == item_id).with_for_update()
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def list_for_dispensation(self, dispensation_id: uuid.UUID) -> list[PrescriptionDispensationItem]:
        stmt = select(PrescriptionDispensationItem).where(
            PrescriptionDispensationItem.dispensation_id == dispensation_id
        )
        return list((await self._session.execute(stmt)).scalars().all())


class SqlAlchemyDispensationReversalRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, reversal: PrescriptionDispensationReversal) -> None:
        self._session.add(reversal)
        await self._session.flush()

    async def get_by_idempotency_key(
        self, reversed_by_user_id: uuid.UUID, idempotency_key: str
    ) -> PrescriptionDispensationReversal | None:
        stmt = select(PrescriptionDispensationReversal).where(
            PrescriptionDispensationReversal.reversed_by_user_id == reversed_by_user_id,
            PrescriptionDispensationReversal.idempotency_key == idempotency_key,
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def list_for_item(self, dispensation_item_id: uuid.UUID) -> list[PrescriptionDispensationReversal]:
        stmt = select(PrescriptionDispensationReversal).where(
            PrescriptionDispensationReversal.dispensation_item_id == dispensation_item_id
        )
        return list((await self._session.execute(stmt)).scalars().all())


class SqlAlchemyStatusHistoryRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, entry: PrescriptionStatusHistory) -> None:
        self._session.add(entry)
        await self._session.flush()

    async def list_for_prescription(self, prescription_id: uuid.UUID) -> list[PrescriptionStatusHistory]:
        stmt = (
            select(PrescriptionStatusHistory)
            .where(PrescriptionStatusHistory.prescription_id == prescription_id)
            .order_by(PrescriptionStatusHistory.created_at)
        )
        return list((await self._session.execute(stmt)).scalars().all())


class SqlAlchemyProcessedEventRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def has_processed(self, event_id: uuid.UUID) -> bool:
        stmt = select(PrescriptionProcessedEvent.event_id).where(PrescriptionProcessedEvent.event_id == event_id)
        return (await self._session.execute(stmt)).scalar_one_or_none() is not None

    async def mark_processed(
        self, event_id: uuid.UUID, event_type: str, *, aggregate_id: uuid.UUID | None = None
    ) -> None:
        self._session.add(
            PrescriptionProcessedEvent(event_id=event_id, event_type=event_type, aggregate_id=aggregate_id)
        )
        await self._session.flush()


class SqlAlchemyOutboxRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def enqueue(
        self,
        event_type: str,
        payload: dict,
        *,
        aggregate_id: uuid.UUID | None = None,
        aggregate_type: str = "Prescription",
        aggregate_version: int | None = None,
        correlation_id: uuid.UUID | None = None,
    ) -> None:
        self._session.add(
            EventOutbox(
                event_type=event_type,
                aggregate_type=aggregate_type,
                aggregate_id=aggregate_id,
                aggregate_version=aggregate_version,
                payload=payload,
                correlation_id=correlation_id,
            )
        )
        await self._session.flush()
