"""SQLAlchemy implementations of the repository ports declared in
`domain/repositories.py`. Same conventions as
`app.modules.appointments.infrastructure.repositories`.
"""

from __future__ import annotations

import datetime
import uuid

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.consultations.domain.models import (
    Consultation,
    ConsultationAccessGrant,
    ConsultationAttachment,
    ConsultationCommunicationSession,
    ConsultationConsent,
    ConsultationDiagnosis,
    ConsultationIncident,
    ConsultationMessage,
    ConsultationMessageReceipt,
    ConsultationNote,
    ConsultationNoteSignature,
    ConsultationNoteVersion,
    ConsultationObservation,
    ConsultationOutcome,
    ConsultationParticipant,
    ConsultationPresenceSession,
    ConsultationRecording,
    ConsultationRecordingConsent,
    ConsultationStatusHistory,
    EventOutbox,
)


class SqlAlchemyConsultationRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, consultation: Consultation) -> None:
        self._session.add(consultation)
        await self._session.flush()

    async def get_by_id(self, consultation_id: uuid.UUID) -> Consultation | None:
        stmt = select(Consultation).where(Consultation.id == consultation_id, Consultation.deleted_at.is_(None))
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_by_id_for_update(self, consultation_id: uuid.UUID) -> Consultation | None:
        stmt = (
            select(Consultation)
            .where(Consultation.id == consultation_id, Consultation.deleted_at.is_(None))
            .with_for_update()
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_by_appointment_id(self, appointment_id: uuid.UUID) -> Consultation | None:
        stmt = select(Consultation).where(
            Consultation.appointment_id == appointment_id, Consultation.deleted_at.is_(None)
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_by_number(self, consultation_number: str) -> Consultation | None:
        stmt = select(Consultation).where(Consultation.consultation_number == consultation_number)
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def count_for_year(self, year: int) -> int:
        stmt = (
            select(func.count()).select_from(Consultation).where(Consultation.consultation_number.like(f"CON-{year}-%"))
        )
        return (await self._session.execute(stmt)).scalar_one()

    async def list_for_patient(
        self,
        patient_id: uuid.UUID,
        *,
        status: list[str] | None = None,
        date_from: datetime.datetime | None = None,
        date_to: datetime.datetime | None = None,
        provider_id: uuid.UUID | None = None,
        page: int = 0,
        size: int = 20,
    ) -> tuple[list[Consultation], int]:
        conditions = [Consultation.patient_id == patient_id, Consultation.deleted_at.is_(None)]
        if status:
            conditions.append(Consultation.status.in_(status))
        if date_from:
            conditions.append(Consultation.scheduled_start_at >= date_from)
        if date_to:
            conditions.append(Consultation.scheduled_start_at < date_to)
        if provider_id:
            conditions.append(Consultation.provider_id == provider_id)

        count_stmt = select(func.count()).select_from(Consultation).where(*conditions)
        total = (await self._session.execute(count_stmt)).scalar_one()

        stmt = (
            select(Consultation)
            .where(*conditions)
            .order_by(Consultation.scheduled_start_at.desc())
            .offset(page * size)
            .limit(size)
        )
        rows = list((await self._session.execute(stmt)).scalars().all())
        return rows, total

    async def list_for_provider(
        self,
        provider_id: uuid.UUID,
        *,
        status: list[str] | None = None,
        date_from: datetime.datetime | None = None,
        date_to: datetime.datetime | None = None,
        page: int = 0,
        size: int = 20,
    ) -> tuple[list[Consultation], int]:
        conditions = [Consultation.provider_id == provider_id, Consultation.deleted_at.is_(None)]
        if status:
            conditions.append(Consultation.status.in_(status))
        if date_from:
            conditions.append(Consultation.scheduled_start_at >= date_from)
        if date_to:
            conditions.append(Consultation.scheduled_start_at < date_to)

        count_stmt = select(func.count()).select_from(Consultation).where(*conditions)
        total = (await self._session.execute(count_stmt)).scalar_one()

        stmt = (
            select(Consultation)
            .where(*conditions)
            .order_by(Consultation.scheduled_start_at.asc())
            .offset(page * size)
            .limit(size)
        )
        rows = list((await self._session.execute(stmt)).scalars().all())
        return rows, total

    async def search(
        self,
        *,
        consultation_number: str | None = None,
        appointment_id: uuid.UUID | None = None,
        provider_id: uuid.UUID | None = None,
        patient_id: uuid.UUID | None = None,
        status: str | None = None,
        provisioning_status: str | None = None,
        delivery_mode: str | None = None,
        date_from: datetime.datetime | None = None,
        date_to: datetime.datetime | None = None,
        page: int = 0,
        size: int = 20,
    ) -> tuple[list[Consultation], int]:
        conditions = [Consultation.deleted_at.is_(None)]
        if consultation_number:
            conditions.append(Consultation.consultation_number == consultation_number)
        if appointment_id:
            conditions.append(Consultation.appointment_id == appointment_id)
        if provider_id:
            conditions.append(Consultation.provider_id == provider_id)
        if patient_id:
            conditions.append(Consultation.patient_id == patient_id)
        if status:
            conditions.append(Consultation.status == status)
        if provisioning_status:
            conditions.append(Consultation.provisioning_status == provisioning_status)
        if delivery_mode:
            conditions.append(Consultation.delivery_mode == delivery_mode)
        if date_from:
            conditions.append(Consultation.scheduled_start_at >= date_from)
        if date_to:
            conditions.append(Consultation.scheduled_start_at < date_to)

        count_stmt = select(func.count()).select_from(Consultation).where(*conditions)
        total = (await self._session.execute(count_stmt)).scalar_one()

        stmt = (
            select(Consultation)
            .where(*conditions)
            .order_by(Consultation.scheduled_start_at.asc())
            .offset(page * size)
            .limit(size)
        )
        rows = list((await self._session.execute(stmt)).scalars().all())
        return rows, total

    async def list_provisioning_candidates(
        self, *, not_before: datetime.datetime, now: datetime.datetime
    ) -> list[Consultation]:
        stmt = select(Consultation).where(
            Consultation.deleted_at.is_(None),
            Consultation.provisioning_status.in_(["NOT_REQUESTED", "PENDING", "RETRY_SCHEDULED"]),
            Consultation.scheduled_start_at <= not_before,
            Consultation.status.in_(["SCHEDULED", "PROVISIONING"]),
        )
        return list((await self._session.execute(stmt)).scalars().all())

    async def list_documentation_overdue_candidates(self, *, now: datetime.datetime) -> list[Consultation]:
        stmt = select(Consultation).where(
            Consultation.deleted_at.is_(None),
            Consultation.documentation_status.in_(["DRAFT", "SIGNATURE_REQUIRED"]),
            Consultation.documentation_due_at.is_not(None),
            Consultation.documentation_due_at < now,
        )
        return list((await self._session.execute(stmt)).scalars().all())

    async def flush(self) -> None:
        await self._session.flush()


class SqlAlchemyParticipantRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, participant: ConsultationParticipant) -> None:
        self._session.add(participant)
        await self._session.flush()

    async def get_by_id(self, participant_id: uuid.UUID) -> ConsultationParticipant | None:
        stmt = select(ConsultationParticipant).where(ConsultationParticipant.id == participant_id)
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_by_id_for_update(self, participant_id: uuid.UUID) -> ConsultationParticipant | None:
        stmt = select(ConsultationParticipant).where(ConsultationParticipant.id == participant_id).with_for_update()
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def list_for_consultation(self, consultation_id: uuid.UUID) -> list[ConsultationParticipant]:
        stmt = select(ConsultationParticipant).where(ConsultationParticipant.consultation_id == consultation_id)
        return list((await self._session.execute(stmt)).scalars().all())

    async def get_for_user(
        self, consultation_id: uuid.UUID, identity_user_id: uuid.UUID
    ) -> ConsultationParticipant | None:
        stmt = select(ConsultationParticipant).where(
            ConsultationParticipant.consultation_id == consultation_id,
            ConsultationParticipant.identity_user_id == identity_user_id,
            ConsultationParticipant.revoked_at.is_(None),
        )
        return (await self._session.execute(stmt)).scalars().first()

    async def get_primary_provider(self, consultation_id: uuid.UUID) -> ConsultationParticipant | None:
        stmt = select(ConsultationParticipant).where(
            ConsultationParticipant.consultation_id == consultation_id,
            ConsultationParticipant.participant_type == "PRIMARY_PROVIDER",
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_care_subject(self, consultation_id: uuid.UUID) -> ConsultationParticipant | None:
        stmt = select(ConsultationParticipant).where(
            ConsultationParticipant.consultation_id == consultation_id,
            ConsultationParticipant.participant_type.in_(["PATIENT", "DEPENDANT"]),
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def flush(self) -> None:
        await self._session.flush()


class SqlAlchemyConsentRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, consent: ConsultationConsent) -> None:
        self._session.add(consent)
        await self._session.flush()

    async def list_for_consultation(self, consultation_id: uuid.UUID) -> list[ConsultationConsent]:
        stmt = (
            select(ConsultationConsent)
            .where(ConsultationConsent.consultation_id == consultation_id)
            .order_by(ConsultationConsent.decided_at.desc())
        )
        return list((await self._session.execute(stmt)).scalars().all())

    async def get_latest(
        self, consultation_id: uuid.UUID, participant_id: uuid.UUID, consent_type: str
    ) -> ConsultationConsent | None:
        stmt = (
            select(ConsultationConsent)
            .where(
                ConsultationConsent.consultation_id == consultation_id,
                ConsultationConsent.participant_id == participant_id,
                ConsultationConsent.consent_type == consent_type,
            )
            .order_by(ConsultationConsent.decided_at.desc())
            .limit(1)
        )
        return (await self._session.execute(stmt)).scalars().first()


class SqlAlchemyCommunicationSessionRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, session_row: ConsultationCommunicationSession) -> None:
        self._session.add(session_row)
        await self._session.flush()

    async def get_by_id(self, session_id: uuid.UUID) -> ConsultationCommunicationSession | None:
        stmt = select(ConsultationCommunicationSession).where(ConsultationCommunicationSession.id == session_id)
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_by_id_for_update(self, session_id: uuid.UUID) -> ConsultationCommunicationSession | None:
        stmt = (
            select(ConsultationCommunicationSession)
            .where(ConsultationCommunicationSession.id == session_id)
            .with_for_update()
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_active_for_consultation(self, consultation_id: uuid.UUID) -> ConsultationCommunicationSession | None:
        stmt = select(ConsultationCommunicationSession).where(
            ConsultationCommunicationSession.consultation_id == consultation_id,
            ConsultationCommunicationSession.status.in_(["PENDING", "READY", "ACTIVE"]),
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_by_provider_session(
        self, provider_code: str, external_session_id: str
    ) -> ConsultationCommunicationSession | None:
        stmt = select(ConsultationCommunicationSession).where(
            ConsultationCommunicationSession.provider_code == provider_code,
            ConsultationCommunicationSession.external_session_id == external_session_id,
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def list_retry_candidates(self, *, now: datetime.datetime) -> list[ConsultationCommunicationSession]:
        stmt = select(ConsultationCommunicationSession).where(
            ConsultationCommunicationSession.status.in_(["PENDING", "FAILED"]),
            ConsultationCommunicationSession.next_retry_at.is_not(None),
            ConsultationCommunicationSession.next_retry_at <= now,
        )
        return list((await self._session.execute(stmt)).scalars().all())

    async def flush(self) -> None:
        await self._session.flush()


class SqlAlchemyAccessGrantRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, grant: ConsultationAccessGrant) -> None:
        self._session.add(grant)
        await self._session.flush()

    async def get_by_jti_hash(self, token_jti_hash: str) -> ConsultationAccessGrant | None:
        stmt = select(ConsultationAccessGrant).where(ConsultationAccessGrant.token_jti_hash == token_jti_hash)
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def list_active_for_participant(
        self, participant_id: uuid.UUID, *, now: datetime.datetime
    ) -> list[ConsultationAccessGrant]:
        stmt = select(ConsultationAccessGrant).where(
            ConsultationAccessGrant.participant_id == participant_id,
            ConsultationAccessGrant.revoked_at.is_(None),
            ConsultationAccessGrant.expires_at > now,
        )
        return list((await self._session.execute(stmt)).scalars().all())

    async def list_expired_unrevoked(
        self, *, now: datetime.datetime, limit: int = 500
    ) -> list[ConsultationAccessGrant]:
        stmt = (
            select(ConsultationAccessGrant)
            .where(ConsultationAccessGrant.revoked_at.is_(None), ConsultationAccessGrant.expires_at <= now)
            .limit(limit)
        )
        return list((await self._session.execute(stmt)).scalars().all())

    async def revoke_all_for_participant(
        self, participant_id: uuid.UUID, *, reason: str, now: datetime.datetime
    ) -> None:
        grants = await self.list_active_for_participant(
            participant_id, now=datetime.datetime.min.replace(tzinfo=datetime.UTC)
        )
        for grant in grants:
            if grant.revoked_at is None:
                grant.revoked_at = now
                grant.revoke_reason = reason
        await self._session.flush()


class SqlAlchemyPresenceSessionRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, presence: ConsultationPresenceSession) -> None:
        self._session.add(presence)
        await self._session.flush()

    async def get_open_for_participant(
        self, communication_session_id: uuid.UUID, participant_id: uuid.UUID
    ) -> ConsultationPresenceSession | None:
        stmt = select(ConsultationPresenceSession).where(
            ConsultationPresenceSession.communication_session_id == communication_session_id,
            ConsultationPresenceSession.participant_id == participant_id,
            ConsultationPresenceSession.left_at.is_(None),
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_by_provider_join_event(
        self, communication_session_id: uuid.UUID, provider_join_event_id: str
    ) -> ConsultationPresenceSession | None:
        stmt = select(ConsultationPresenceSession).where(
            ConsultationPresenceSession.communication_session_id == communication_session_id,
            ConsultationPresenceSession.provider_join_event_id == provider_join_event_id,
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def list_open_for_session(self, communication_session_id: uuid.UUID) -> list[ConsultationPresenceSession]:
        stmt = select(ConsultationPresenceSession).where(
            ConsultationPresenceSession.communication_session_id == communication_session_id,
            ConsultationPresenceSession.left_at.is_(None),
        )
        return list((await self._session.execute(stmt)).scalars().all())

    async def flush(self) -> None:
        await self._session.flush()


class SqlAlchemyMessageRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, message: ConsultationMessage) -> None:
        self._session.add(message)
        await self._session.flush()

    async def get_by_id(self, message_id: uuid.UUID) -> ConsultationMessage | None:
        stmt = select(ConsultationMessage).where(ConsultationMessage.id == message_id)
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_by_client_message_id(
        self, consultation_id: uuid.UUID, client_message_id: uuid.UUID
    ) -> ConsultationMessage | None:
        stmt = select(ConsultationMessage).where(
            ConsultationMessage.consultation_id == consultation_id,
            ConsultationMessage.client_message_id == client_message_id,
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def next_sequence_number(self, consultation_id: uuid.UUID) -> int:
        """Callers MUST already hold a row lock on the parent `consultations`
        row (`ConsultationRepository.get_by_id_for_update`) before calling
        this — that lock is what makes the read-then-insert atomic across
        concurrent senders (spec 26.8/28.6: "MAX(sequence_number) + 1
        without a lock is prohibited"), not this query on its own.
        """
        stmt = select(func.coalesce(func.max(ConsultationMessage.sequence_number), 0)).where(
            ConsultationMessage.consultation_id == consultation_id
        )
        current_max = (await self._session.execute(stmt)).scalar_one()
        return int(current_max) + 1

    async def list_for_consultation(
        self, consultation_id: uuid.UUID, *, after_sequence: int = 0, size: int = 100
    ) -> list[ConsultationMessage]:
        stmt = (
            select(ConsultationMessage)
            .where(
                ConsultationMessage.consultation_id == consultation_id,
                ConsultationMessage.sequence_number > after_sequence,
            )
            .order_by(ConsultationMessage.sequence_number.asc())
            .limit(size)
        )
        return list((await self._session.execute(stmt)).scalars().all())

    async def flush(self) -> None:
        await self._session.flush()


class SqlAlchemyMessageReceiptRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def upsert_delivered(
        self, message_id: uuid.UUID, participant_id: uuid.UUID, *, now: datetime.datetime
    ) -> None:
        stmt = select(ConsultationMessageReceipt).where(
            ConsultationMessageReceipt.message_id == message_id,
            ConsultationMessageReceipt.participant_id == participant_id,
        )
        existing = (await self._session.execute(stmt)).scalar_one_or_none()
        if existing is None:
            self._session.add(
                ConsultationMessageReceipt(message_id=message_id, participant_id=participant_id, delivered_at=now)
            )
        elif existing.delivered_at is None:
            existing.delivered_at = now
        await self._session.flush()


class SqlAlchemyNoteRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, note: ConsultationNote) -> None:
        self._session.add(note)
        await self._session.flush()

    async def get_by_id(self, note_id: uuid.UUID) -> ConsultationNote | None:
        stmt = select(ConsultationNote).where(ConsultationNote.id == note_id)
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_by_id_for_update(self, note_id: uuid.UUID) -> ConsultationNote | None:
        stmt = select(ConsultationNote).where(ConsultationNote.id == note_id).with_for_update()
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_for_author(
        self, consultation_id: uuid.UUID, author_provider_id: uuid.UUID, *, note_type: str = "ENCOUNTER_NOTE"
    ) -> ConsultationNote | None:
        stmt = select(ConsultationNote).where(
            ConsultationNote.consultation_id == consultation_id,
            ConsultationNote.author_provider_id == author_provider_id,
            ConsultationNote.note_type == note_type,
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def list_for_consultation(self, consultation_id: uuid.UUID) -> list[ConsultationNote]:
        stmt = select(ConsultationNote).where(ConsultationNote.consultation_id == consultation_id)
        return list((await self._session.execute(stmt)).scalars().all())

    async def flush(self) -> None:
        await self._session.flush()


class SqlAlchemyNoteVersionRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, version: ConsultationNoteVersion) -> None:
        self._session.add(version)
        await self._session.flush()

    async def get_by_id(self, version_id: uuid.UUID) -> ConsultationNoteVersion | None:
        stmt = select(ConsultationNoteVersion).where(ConsultationNoteVersion.id == version_id)
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_by_number(self, note_id: uuid.UUID, version_number: int) -> ConsultationNoteVersion | None:
        stmt = select(ConsultationNoteVersion).where(
            ConsultationNoteVersion.note_id == note_id, ConsultationNoteVersion.version_number == version_number
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def list_for_note(self, note_id: uuid.UUID) -> list[ConsultationNoteVersion]:
        stmt = (
            select(ConsultationNoteVersion)
            .where(ConsultationNoteVersion.note_id == note_id)
            .order_by(ConsultationNoteVersion.version_number.desc())
        )
        return list((await self._session.execute(stmt)).scalars().all())

    async def flush(self) -> None:
        await self._session.flush()


class SqlAlchemyNoteSignatureRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, signature: ConsultationNoteSignature) -> None:
        self._session.add(signature)
        await self._session.flush()

    async def get_by_version_id(self, note_version_id: uuid.UUID) -> ConsultationNoteSignature | None:
        stmt = select(ConsultationNoteSignature).where(ConsultationNoteSignature.note_version_id == note_version_id)
        return (await self._session.execute(stmt)).scalar_one_or_none()


class SqlAlchemyDiagnosisRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, diagnosis: ConsultationDiagnosis) -> None:
        self._session.add(diagnosis)
        await self._session.flush()

    async def get_by_id(self, diagnosis_id: uuid.UUID) -> ConsultationDiagnosis | None:
        stmt = select(ConsultationDiagnosis).where(ConsultationDiagnosis.id == diagnosis_id)
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_by_id_for_update(self, diagnosis_id: uuid.UUID) -> ConsultationDiagnosis | None:
        stmt = select(ConsultationDiagnosis).where(ConsultationDiagnosis.id == diagnosis_id).with_for_update()
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def list_for_consultation(
        self, consultation_id: uuid.UUID, *, active_only: bool = False
    ) -> list[ConsultationDiagnosis]:
        conditions = [ConsultationDiagnosis.consultation_id == consultation_id]
        if active_only:
            conditions.append(ConsultationDiagnosis.status == "ACTIVE")
        stmt = select(ConsultationDiagnosis).where(*conditions).order_by(ConsultationDiagnosis.rank.asc().nulls_last())
        return list((await self._session.execute(stmt)).scalars().all())

    async def flush(self) -> None:
        await self._session.flush()


class SqlAlchemyObservationRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, observation: ConsultationObservation) -> None:
        self._session.add(observation)
        await self._session.flush()

    async def get_by_id(self, observation_id: uuid.UUID) -> ConsultationObservation | None:
        stmt = select(ConsultationObservation).where(ConsultationObservation.id == observation_id)
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def list_for_consultation(self, consultation_id: uuid.UUID) -> list[ConsultationObservation]:
        stmt = (
            select(ConsultationObservation)
            .where(ConsultationObservation.consultation_id == consultation_id)
            .order_by(ConsultationObservation.measured_at.desc())
        )
        return list((await self._session.execute(stmt)).scalars().all())


class SqlAlchemyAttachmentRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, attachment: ConsultationAttachment) -> None:
        self._session.add(attachment)
        await self._session.flush()

    async def get_by_id(self, attachment_id: uuid.UUID) -> ConsultationAttachment | None:
        stmt = select(ConsultationAttachment).where(ConsultationAttachment.id == attachment_id)
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_by_id_for_update(self, attachment_id: uuid.UUID) -> ConsultationAttachment | None:
        stmt = select(ConsultationAttachment).where(ConsultationAttachment.id == attachment_id).with_for_update()
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def list_for_consultation(self, consultation_id: uuid.UUID) -> list[ConsultationAttachment]:
        stmt = select(ConsultationAttachment).where(
            ConsultationAttachment.consultation_id == consultation_id, ConsultationAttachment.removed_at.is_(None)
        )
        return list((await self._session.execute(stmt)).scalars().all())

    async def flush(self) -> None:
        await self._session.flush()


class SqlAlchemyOutcomeRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, outcome: ConsultationOutcome) -> None:
        self._session.add(outcome)
        await self._session.flush()

    async def get_for_consultation(self, consultation_id: uuid.UUID) -> ConsultationOutcome | None:
        stmt = select(ConsultationOutcome).where(ConsultationOutcome.consultation_id == consultation_id)
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_for_consultation_for_update(self, consultation_id: uuid.UUID) -> ConsultationOutcome | None:
        stmt = (
            select(ConsultationOutcome).where(ConsultationOutcome.consultation_id == consultation_id).with_for_update()
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def flush(self) -> None:
        await self._session.flush()


class SqlAlchemyRecordingRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, recording: ConsultationRecording) -> None:
        self._session.add(recording)
        await self._session.flush()

    async def get_by_id(self, recording_id: uuid.UUID) -> ConsultationRecording | None:
        stmt = select(ConsultationRecording).where(ConsultationRecording.id == recording_id)
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_by_id_for_update(self, recording_id: uuid.UUID) -> ConsultationRecording | None:
        stmt = select(ConsultationRecording).where(ConsultationRecording.id == recording_id).with_for_update()
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_active_for_consultation(self, consultation_id: uuid.UUID) -> ConsultationRecording | None:
        stmt = select(ConsultationRecording).where(
            ConsultationRecording.consultation_id == consultation_id,
            ConsultationRecording.status.in_(["CONSENT_PENDING", "READY", "RECORDING", "STOPPED", "PROCESSING"]),
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def flush(self) -> None:
        await self._session.flush()


class SqlAlchemyRecordingConsentRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, entry: ConsultationRecordingConsent) -> None:
        self._session.add(entry)
        await self._session.flush()

    async def list_for_recording(self, recording_id: uuid.UUID) -> list[ConsultationRecordingConsent]:
        stmt = select(ConsultationRecordingConsent).where(ConsultationRecordingConsent.recording_id == recording_id)
        return list((await self._session.execute(stmt)).scalars().all())


class SqlAlchemyStatusHistoryRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, entry: ConsultationStatusHistory) -> None:
        self._session.add(entry)
        await self._session.flush()

    async def list_for_consultation(self, consultation_id: uuid.UUID) -> list[ConsultationStatusHistory]:
        stmt = (
            select(ConsultationStatusHistory)
            .where(ConsultationStatusHistory.consultation_id == consultation_id)
            .order_by(ConsultationStatusHistory.created_at.asc())
        )
        return list((await self._session.execute(stmt)).scalars().all())


class SqlAlchemyIncidentRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, incident: ConsultationIncident) -> None:
        self._session.add(incident)
        await self._session.flush()

    async def get_by_id(self, incident_id: uuid.UUID) -> ConsultationIncident | None:
        stmt = select(ConsultationIncident).where(ConsultationIncident.id == incident_id)
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_by_id_for_update(self, incident_id: uuid.UUID) -> ConsultationIncident | None:
        stmt = select(ConsultationIncident).where(ConsultationIncident.id == incident_id).with_for_update()
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def list_for_consultation(self, consultation_id: uuid.UUID) -> list[ConsultationIncident]:
        stmt = (
            select(ConsultationIncident)
            .where(ConsultationIncident.consultation_id == consultation_id)
            .order_by(ConsultationIncident.raised_at.desc())
        )
        return list((await self._session.execute(stmt)).scalars().all())

    async def search(
        self, *, severity: str | None = None, status: list[str] | None = None, page: int = 0, size: int = 20
    ) -> tuple[list[ConsultationIncident], int]:
        conditions = []
        if severity:
            conditions.append(ConsultationIncident.severity == severity)
        if status:
            conditions.append(ConsultationIncident.status.in_(status))

        count_stmt = select(func.count()).select_from(ConsultationIncident).where(*conditions)
        total = (await self._session.execute(count_stmt)).scalar_one()

        stmt = (
            select(ConsultationIncident)
            .where(*conditions)
            .order_by(ConsultationIncident.raised_at.desc())
            .offset(page * size)
            .limit(size)
        )
        rows = list((await self._session.execute(stmt)).scalars().all())
        return rows, total

    async def flush(self) -> None:
        await self._session.flush()


class SqlAlchemyProcessedEventRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def has_processed(self, event_id: uuid.UUID) -> bool:
        from app.modules.consultations.domain.models import ConsultationProcessedEvent

        stmt = select(ConsultationProcessedEvent.event_id).where(ConsultationProcessedEvent.event_id == event_id)
        return (await self._session.execute(stmt)).scalar_one_or_none() is not None

    async def mark_processed(self, event_id: uuid.UUID, event_type: str, *, source_module: str | None = None) -> None:
        from app.modules.consultations.domain.models import ConsultationProcessedEvent

        self._session.add(
            ConsultationProcessedEvent(event_id=event_id, event_type=event_type, source_module=source_module)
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
        aggregate_type: str = "Consultation",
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
