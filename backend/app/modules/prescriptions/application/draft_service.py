"""Prescription draft creation, header update, and item management (spec
sections 11.1, 11.4-11.7; design principles 1, 3; iteration 1).

Every item mutation explicitly touches `prescription.updated_at` so the
row is genuinely dirtied and `version_id_col` bumps even though the
changed data lives on a child (`prescription_items`) row — SQLAlchemy only
auto-increments a `version_id_col` when the mapped row itself is part of
an emitted UPDATE. This mirrors the same principle
`app.modules.screening_runtime.application.answer_service` relies on
(`sync_visibility_and_progress` genuinely mutates real `ScreeningSession`
columns on every answer save, which is what actually bumps that session's
version) — no module in this codebase increments a `version_id_col`
column by hand.
"""

from __future__ import annotations

import datetime
import uuid

from app.core.config import Settings
from app.modules.prescriptions.domain.events import PrescriptionEvent
from app.modules.prescriptions.domain.exceptions import PrescriptionError
from app.modules.prescriptions.domain.models import Prescription, PrescriptionItem, PrescriptionStatusHistory
from app.modules.prescriptions.domain.repositories import (
    OutboxRepository,
    PrescriptionItemRepository,
    PrescriptionRepository,
    StatusHistoryRepository,
)
from app.modules.prescriptions.infrastructure.consultations_adapter import ConsultationsAdapter
from app.modules.prescriptions.infrastructure.identity_adapter import IdentityAdapter
from app.modules.prescriptions.infrastructure.providers_adapter import ProvidersAdapter
from app.shared.medication_catalogue.port import MedicationCatalogueItem, MedicationCataloguePort

_EDITABLE_STATUSES = frozenset({"DRAFT", "SIGNATURE_FAILED"})
_CONTROLLED_TYPES = frozenset({"CONTROLLED"})


def _medication_snapshot(item: MedicationCatalogueItem) -> dict:
    return {
        "catalogueItemId": str(item.id),
        "catalogueVersion": item.catalogue_version,
        "conceptCode": item.concept_code,
        "brandName": item.brand_name,
        "genericName": item.generic_name,
        "dosageForm": item.dosage_form,
        "routeOptions": item.route_options,
        "packageSize": item.package_size,
        "packageUnit": item.package_unit,
        "manufacturer": item.manufacturer,
        "prescriptionClassification": item.prescription_classification,
        "regulatorySchedule": item.regulatory_schedule,
    }


def _ingredients_snapshot(item: MedicationCatalogueItem) -> list[dict]:
    return [
        {
            "ingredientCode": ing.ingredient_code,
            "name": ing.name,
            "strengthValue": ing.strength_value,
            "strengthUnit": ing.strength_unit,
        }
        for ing in item.active_ingredients
    ]


class DraftService:
    def __init__(
        self,
        prescription_repo: PrescriptionRepository,
        item_repo: PrescriptionItemRepository,
        status_history_repo: StatusHistoryRepository,
        outbox_repo: OutboxRepository,
        identity: IdentityAdapter,
        providers: ProvidersAdapter,
        consultations: ConsultationsAdapter,
        catalogue: MedicationCataloguePort,
        settings: Settings,
    ) -> None:
        self._prescriptions = prescription_repo
        self._items = item_repo
        self._status_history = status_history_repo
        self._outbox = outbox_repo
        self._identity = identity
        self._providers = providers
        self._consultations = consultations
        self._catalogue = catalogue
        self._settings = settings

    async def require(self, prescription_id: uuid.UUID) -> Prescription:
        prescription = await self._prescriptions.get_by_id(prescription_id)
        if prescription is None:
            raise PrescriptionError.for_code("PRESCRIPTION_NOT_FOUND")
        return prescription

    async def require_owned(self, prescription_id: uuid.UUID, provider_id: uuid.UUID) -> Prescription:
        prescription = await self.require(prescription_id)
        if prescription.prescriber_provider_id != provider_id:
            raise PrescriptionError.for_code("PRESCRIPTION_ACCESS_DENIED")
        return prescription

    def _touch(self, prescription: Prescription, *, actor_user_id: uuid.UUID, now: datetime.datetime) -> None:
        prescription.updated_at = now
        prescription.updated_by = actor_user_id

    async def create_draft(
        self,
        *,
        actor_user_id: uuid.UUID,
        patient_id: uuid.UUID,
        dependant_id: uuid.UUID | None,
        consultation_id: uuid.UUID | None,
        encounter_id: uuid.UUID | None,
        appointment_id: uuid.UUID | None,
        prescription_type: str,
        intent: str,
        jurisdiction_country_code: str,
        now: datetime.datetime,
    ) -> Prescription:
        provider = await self._providers.get_provider_by_user_id(actor_user_id)
        if provider is None:
            raise PrescriptionError.for_code("PRESCRIPTION_PRESCRIBER_NOT_FOUND")
        if provider.profile_status != "ACTIVE":
            raise PrescriptionError.for_code("PRESCRIPTION_PRESCRIBER_NOT_ACTIVE")

        if prescription_type in _CONTROLLED_TYPES:
            raise PrescriptionError.for_code("PRESCRIPTION_CONTROLLED_MEDICATION_NOT_SUPPORTED")

        if not await self._identity.is_user_active(patient_id):
            raise PrescriptionError.for_code("PRESCRIPTION_PATIENT_NOT_FOUND")

        encounter_snapshot: dict | None = None
        if consultation_id is not None:
            encounter = await self._consultations.get_encounter(consultation_id)
            if encounter is None:
                raise PrescriptionError.for_code("PRESCRIPTION_CONSULTATION_NOT_FOUND")
            if encounter.provider_id != provider.id or encounter.patient_id != patient_id:
                raise PrescriptionError.for_code("PRESCRIPTION_PATIENT_MISMATCH")
            if not encounter.eligible_for_prescribing:
                raise PrescriptionError.for_code("PRESCRIPTION_ENCOUNTER_NOT_ELIGIBLE")
            encounter_snapshot = {"consultationId": str(consultation_id), "status": encounter.status}

        patient_name = await self._identity.get_display_name(patient_id, fallback="Patient")
        prescriber_name = provider.display_name or "Prescriber"

        prescription_id = uuid.uuid4()
        prescription = Prescription(
            id=prescription_id,
            root_prescription_id=prescription_id,
            patient_id=patient_id,
            dependant_id=dependant_id,
            prescriber_provider_id=provider.id,
            prescriber_user_id=actor_user_id,
            consultation_id=consultation_id,
            encounter_id=encounter_id,
            appointment_id=appointment_id,
            prescription_type=prescription_type,
            intent=intent,
            clinical_status="DRAFT",
            fulfilment_status="NOT_DISPENSED",
            jurisdiction_country_code=jurisdiction_country_code,
            patient_snapshot={"id": str(patient_id), "displayName": patient_name},
            prescriber_snapshot={"id": str(provider.id), "displayName": prescriber_name},
            encounter_snapshot=encounter_snapshot,
            created_by=actor_user_id,
        )
        await self._prescriptions.add(prescription)

        await self._status_history.add(
            PrescriptionStatusHistory(
                prescription_id=prescription.id,
                status_dimension="CLINICAL_STATUS",
                previous_status=None,
                new_status="DRAFT",
                actor_user_id=actor_user_id,
                actor_type="PRESCRIBER",
                source_type="API",
            )
        )
        await self._outbox.enqueue(
            PrescriptionEvent.DRAFT_CREATED,
            {
                "prescriptionId": str(prescription.id),
                "patientId": str(patient_id),
                "prescriberProviderId": str(provider.id),
                "consultationId": str(consultation_id) if consultation_id else None,
            },
            aggregate_id=prescription.id,
            aggregate_version=prescription.version,
        )
        return prescription

    async def update_header(
        self,
        prescription_id: uuid.UUID,
        *,
        provider_id: uuid.UUID,
        actor_user_id: uuid.UUID,
        expected_version: int,
        valid_from: datetime.datetime | None,
        expires_at: datetime.datetime | None,
        clinical_indication_code: str | None,
        clinical_indication_text: str | None,
        notes_to_pharmacist: str | None,
        now: datetime.datetime,
    ) -> Prescription:
        prescription = await self._prescriptions.get_by_id_for_update(prescription_id)
        if prescription is None:
            raise PrescriptionError.for_code("PRESCRIPTION_NOT_FOUND")
        if prescription.prescriber_provider_id != provider_id:
            raise PrescriptionError.for_code("PRESCRIPTION_ACCESS_DENIED")
        if prescription.clinical_status not in _EDITABLE_STATUSES:
            raise PrescriptionError.for_code("PRESCRIPTION_NOT_EDITABLE")
        if prescription.version != expected_version:
            raise PrescriptionError.for_code("PRESCRIPTION_VERSION_CONFLICT")
        if valid_from is not None and expires_at is not None and expires_at <= valid_from:
            raise PrescriptionError.for_code("PRESCRIPTION_ITEM_INVALID", "Expiry must be after the valid-from date.")

        prescription.valid_from = valid_from
        prescription.expires_at = expires_at
        prescription.clinical_indication_code = clinical_indication_code
        prescription.clinical_indication_text = clinical_indication_text
        prescription.notes_to_pharmacist = notes_to_pharmacist
        prescription.last_validation_run_id = None
        self._touch(prescription, actor_user_id=actor_user_id, now=now)

        await self._outbox.enqueue(
            PrescriptionEvent.DRAFT_UPDATED,
            {"prescriptionId": str(prescription.id)},
            aggregate_id=prescription.id,
            aggregate_version=prescription.version,
        )
        return prescription

    async def _resolve_catalogue_item(
        self, medication_catalogue_item_id: uuid.UUID, *, route_code: str
    ) -> MedicationCatalogueItem:
        catalogue_item = await self._catalogue.get_medication(medication_catalogue_item_id)
        if catalogue_item is None:
            raise PrescriptionError.for_code("PRESCRIPTION_MEDICATION_NOT_FOUND")
        if catalogue_item.recalled:
            raise PrescriptionError.for_code("PRESCRIPTION_MEDICATION_RECALLED")
        if not catalogue_item.active:
            raise PrescriptionError.for_code("PRESCRIPTION_MEDICATION_INACTIVE")
        if route_code not in catalogue_item.route_options:
            raise PrescriptionError.for_code("PRESCRIPTION_MEDICATION_ROUTE_INVALID")
        return catalogue_item

    def _validate_item_fields(
        self,
        *,
        frequency_code: str | None,
        frequency_text: str | None,
        duration_days: int | None,
        authorised_quantity: float,
        authorised_fills: int,
        patient_directions: str,
    ) -> None:
        if not frequency_code and not frequency_text:
            raise PrescriptionError.for_code("PRESCRIPTION_FREQUENCY_REQUIRED")
        if duration_days is not None and duration_days <= 0:
            raise PrescriptionError.for_code("PRESCRIPTION_DURATION_INVALID")
        if authorised_quantity <= 0:
            raise PrescriptionError.for_code("PRESCRIPTION_QUANTITY_INVALID")
        if authorised_fills <= 0:
            raise PrescriptionError.for_code("PRESCRIPTION_REFILL_RULE_INVALID")
        if not patient_directions or not patient_directions.strip():
            raise PrescriptionError.for_code("PRESCRIPTION_ITEM_INVALID", "Patient directions are required.")

    async def add_item(
        self,
        prescription_id: uuid.UUID,
        *,
        provider_id: uuid.UUID,
        actor_user_id: uuid.UUID,
        expected_version: int,
        medication_catalogue_item_id: uuid.UUID,
        route_code: str,
        dose_value: float | None,
        dose_unit_code: str | None,
        frequency_code: str | None,
        frequency_text: str | None,
        timing_instructions: dict | None,
        duration_days: int | None,
        start_date: datetime.date | None,
        authorised_quantity: float,
        quantity_unit_code: str,
        authorised_fills: int,
        minimum_refill_interval_days: int | None,
        as_needed: bool,
        maximum_daily_dose: float | None,
        maximum_daily_dose_unit_code: str | None,
        substitution_allowed: bool,
        patient_directions: str,
        pharmacist_instructions: str | None,
        now: datetime.datetime,
    ) -> PrescriptionItem:
        prescription = await self._prescriptions.get_by_id_for_update(prescription_id)
        if prescription is None:
            raise PrescriptionError.for_code("PRESCRIPTION_NOT_FOUND")
        if prescription.prescriber_provider_id != provider_id:
            raise PrescriptionError.for_code("PRESCRIPTION_ACCESS_DENIED")
        if prescription.clinical_status not in _EDITABLE_STATUSES:
            raise PrescriptionError.for_code("PRESCRIPTION_NOT_EDITABLE")
        if prescription.version != expected_version:
            raise PrescriptionError.for_code("PRESCRIPTION_VERSION_CONFLICT")

        self._validate_item_fields(
            frequency_code=frequency_code,
            frequency_text=frequency_text,
            duration_days=duration_days,
            authorised_quantity=authorised_quantity,
            authorised_fills=authorised_fills,
            patient_directions=patient_directions,
        )
        catalogue_item = await self._resolve_catalogue_item(medication_catalogue_item_id, route_code=route_code)

        existing_items = await self._items.list_for_prescription(prescription_id)
        for existing in existing_items:
            if (
                existing.item_status == "ACTIVE"
                and existing.medication_catalogue_item_id == medication_catalogue_item_id
                and existing.route_code == route_code
            ):
                raise PrescriptionError.for_code("PRESCRIPTION_ITEM_DUPLICATE")

        end_date = None
        if start_date is not None and duration_days is not None:
            end_date = start_date + datetime.timedelta(days=duration_days)

        sequence_number = await self._items.next_sequence_number(prescription_id)
        item = PrescriptionItem(
            prescription_id=prescription_id,
            sequence_number=sequence_number,
            medication_catalogue_item_id=catalogue_item.id,
            medication_catalogue_version=catalogue_item.catalogue_version,
            medication_concept_code=catalogue_item.concept_code,
            medication_snapshot=_medication_snapshot(catalogue_item),
            active_ingredients_snapshot=_ingredients_snapshot(catalogue_item),
            route_code=route_code,
            dose_value=dose_value,
            dose_unit_code=dose_unit_code,
            frequency_code=frequency_code,
            frequency_text=frequency_text,
            timing_instructions=timing_instructions,
            duration_days=duration_days,
            start_date=start_date,
            end_date=end_date,
            authorised_quantity=authorised_quantity,
            quantity_unit_code=quantity_unit_code,
            authorised_fills=authorised_fills,
            minimum_refill_interval_days=minimum_refill_interval_days,
            as_needed=as_needed,
            maximum_daily_dose=maximum_daily_dose,
            maximum_daily_dose_unit_code=maximum_daily_dose_unit_code,
            substitution_allowed=substitution_allowed,
            patient_directions=patient_directions,
            pharmacist_instructions=pharmacist_instructions,
            item_status="ACTIVE",
        )
        await self._items.add(item)

        prescription.last_validation_run_id = None
        self._touch(prescription, actor_user_id=actor_user_id, now=now)

        await self._outbox.enqueue(
            PrescriptionEvent.ITEM_ADDED,
            {"prescriptionId": str(prescription_id), "itemId": str(item.id)},
            aggregate_id=prescription_id,
            aggregate_version=prescription.version,
        )
        return item

    async def update_item(
        self,
        prescription_id: uuid.UUID,
        item_id: uuid.UUID,
        *,
        provider_id: uuid.UUID,
        actor_user_id: uuid.UUID,
        expected_version: int,
        updates: dict,
        now: datetime.datetime,
    ) -> PrescriptionItem:
        prescription = await self._prescriptions.get_by_id_for_update(prescription_id)
        if prescription is None:
            raise PrescriptionError.for_code("PRESCRIPTION_NOT_FOUND")
        if prescription.prescriber_provider_id != provider_id:
            raise PrescriptionError.for_code("PRESCRIPTION_ACCESS_DENIED")
        if prescription.clinical_status not in _EDITABLE_STATUSES:
            raise PrescriptionError.for_code("PRESCRIPTION_NOT_EDITABLE")
        if prescription.version != expected_version:
            raise PrescriptionError.for_code("PRESCRIPTION_VERSION_CONFLICT")

        item = await self._items.get_by_id_for_update(item_id)
        if item is None or item.prescription_id != prescription_id:
            raise PrescriptionError.for_code("PRESCRIPTION_ITEM_NOT_FOUND")

        route_code = updates.get("route_code", item.route_code)
        if "medication_catalogue_item_id" in updates or "route_code" in updates:
            catalogue_item_id = updates.get("medication_catalogue_item_id", item.medication_catalogue_item_id)
            catalogue_item = await self._resolve_catalogue_item(catalogue_item_id, route_code=route_code)
            item.medication_catalogue_item_id = catalogue_item.id
            item.medication_catalogue_version = catalogue_item.catalogue_version
            item.medication_concept_code = catalogue_item.concept_code
            item.medication_snapshot = _medication_snapshot(catalogue_item)
            item.active_ingredients_snapshot = _ingredients_snapshot(catalogue_item)

        for field in (
            "route_code",
            "dose_value",
            "dose_unit_code",
            "frequency_code",
            "frequency_text",
            "timing_instructions",
            "duration_days",
            "start_date",
            "authorised_quantity",
            "quantity_unit_code",
            "authorised_fills",
            "minimum_refill_interval_days",
            "as_needed",
            "maximum_daily_dose",
            "maximum_daily_dose_unit_code",
            "substitution_allowed",
            "patient_directions",
            "pharmacist_instructions",
        ):
            if field in updates:
                setattr(item, field, updates[field])

        if item.start_date is not None and item.duration_days is not None:
            item.end_date = item.start_date + datetime.timedelta(days=item.duration_days)

        self._validate_item_fields(
            frequency_code=item.frequency_code,
            frequency_text=item.frequency_text,
            duration_days=item.duration_days,
            authorised_quantity=float(item.authorised_quantity),
            authorised_fills=item.authorised_fills,
            patient_directions=item.patient_directions,
        )

        prescription.last_validation_run_id = None
        self._touch(prescription, actor_user_id=actor_user_id, now=now)

        await self._outbox.enqueue(
            PrescriptionEvent.ITEM_UPDATED,
            {"prescriptionId": str(prescription_id), "itemId": str(item.id)},
            aggregate_id=prescription_id,
            aggregate_version=prescription.version,
        )
        return item

    async def discard_draft(
        self,
        prescription_id: uuid.UUID,
        *,
        actor_user_id: uuid.UUID,
        reason_code: str,
        now: datetime.datetime,
    ) -> Prescription:
        """Discards a draft that was never issued (spec has no separate
        "delete a draft" endpoint, and no prescriber route exercises this
        yet — this exists so `app.shared.prescriptions.port.PrescriptionPort`
        `cancel_prescription_draft` has a real, working implementation to
        call for a consultation-originated draft the requesting flow no
        longer needs; see `infrastructure.consultation_prescription_adapter`).

        Uses the `DISCARDED` clinical status (migration f4c9c4edb6b0), not
        `CANCELLED` — reusing `CANCELLED` here was tried first and rejected:
        `prescription_issue_fields_check` requires `prescription_number`/
        `issued_at`/`canonical_payload_hash` to be set for every status
        except the pre-issue ones, and a discarded draft has none of those.
        `DISCARDED` was added to that same exemption list specifically for
        this case.
        """
        prescription = await self._prescriptions.get_by_id_for_update(prescription_id)
        if prescription is None:
            raise PrescriptionError.for_code("PRESCRIPTION_NOT_FOUND")
        if prescription.clinical_status not in _EDITABLE_STATUSES:
            raise PrescriptionError.for_code("PRESCRIPTION_NOT_EDITABLE")

        previous_status = prescription.clinical_status
        prescription.clinical_status = "DISCARDED"
        self._touch(prescription, actor_user_id=actor_user_id, now=now)

        await self._status_history.add(
            PrescriptionStatusHistory(
                prescription_id=prescription_id,
                status_dimension="CLINICAL_STATUS",
                previous_status=previous_status,
                new_status="DISCARDED",
                actor_user_id=actor_user_id,
                actor_type="PRESCRIBER",
                reason_code=reason_code,
            )
        )
        await self._outbox.enqueue(
            PrescriptionEvent.DRAFT_DISCARDED,
            {"prescriptionId": str(prescription_id), "reasonCode": reason_code},
            aggregate_id=prescription_id,
            aggregate_version=prescription.version,
        )
        return prescription

    async def remove_item(
        self,
        prescription_id: uuid.UUID,
        item_id: uuid.UUID,
        *,
        provider_id: uuid.UUID,
        actor_user_id: uuid.UUID,
        expected_version: int,
        now: datetime.datetime,
    ) -> None:
        prescription = await self._prescriptions.get_by_id_for_update(prescription_id)
        if prescription is None:
            raise PrescriptionError.for_code("PRESCRIPTION_NOT_FOUND")
        if prescription.prescriber_provider_id != provider_id:
            raise PrescriptionError.for_code("PRESCRIPTION_ACCESS_DENIED")
        if prescription.clinical_status not in _EDITABLE_STATUSES:
            raise PrescriptionError.for_code("PRESCRIPTION_NOT_EDITABLE")
        if prescription.version != expected_version:
            raise PrescriptionError.for_code("PRESCRIPTION_VERSION_CONFLICT")

        item = await self._items.get_by_id_for_update(item_id)
        if item is None or item.prescription_id != prescription_id:
            raise PrescriptionError.for_code("PRESCRIPTION_ITEM_NOT_FOUND")

        await self._items.remove(item)

        prescription.last_validation_run_id = None
        self._touch(prescription, actor_user_id=actor_user_id, now=now)

        await self._outbox.enqueue(
            PrescriptionEvent.ITEM_REMOVED,
            {"prescriptionId": str(prescription_id), "itemId": str(item_id)},
            aggregate_id=prescription_id,
            aggregate_version=prescription.version,
        )
