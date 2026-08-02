"""Real `app.shared.prescriptions.port.PrescriptionPort` implementation —
the swap handoff §2.1.11/§11.1 flagged as the highest-priority follow-up.
Constructed fresh per call site with the caller's session, exactly like
`app.modules.consultations.infrastructure.appointments_adapter` and this
module's own `consultations_adapter` (a real module-to-real module call,
built directly rather than routed through another module's FastAPI
`api/deps.py` wiring — that stays this module's own internal layering).

**The reconciliation problem this resolves, and how**: Consultations'
`PrescriptionRequestIn.medication_lines` is free text (`medicationName`/
`dosage`/`frequency`/`duration`/`instructions` strings, no catalogue
reference at all — see `consultations/application/schemas.py`), while
`PrescriptionItem` is structured and catalogue-backed (`medication_
catalogue_item_id`, `route_code` drawn from that catalogue entry's own
`route_options`, numeric `authorised_quantity`, non-null `patient_
directions`, etc. — every one enforced by `DraftService._resolve_
catalogue_item`/`_validate_item_fields`). There is no reliable free-text
to catalogue-entry matching to invent here (spec doesn't ask for one, and
guessing would be a clinical-safety risk, not a convenience). So this
adapter takes the pragmatic path the handoff named as the alternative to a
breaking schema change on an already-shipped module: it creates a **real**
`prescriptions` row (so Consultations' orchestration flow no longer only
ever touches the in-memory mock), but adds **no items** — the free-text
medication lines are preserved verbatim in `internal_prescriber_notes` as
an explicit "unstructured legacy order" note, and the draft's `clinical_
status` stays `DRAFT` until the prescriber opens it in the Prescriptions
module and adds real structured items themselves. `get_prescription_status`
therefore correctly keeps reporting `DRAFT` (never a fabricated `ISSUED`)
until that happens for real.
"""

from __future__ import annotations

import datetime
import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.modules.identity.application.identity_ports import IdentityQueryService
from app.modules.identity.infrastructure.repositories import (
    SqlAlchemyRoleRepository,
    SqlAlchemyUserRepository,
)
from app.modules.prescriptions.application.draft_service import DraftService
from app.modules.prescriptions.domain.exceptions import PrescriptionError
from app.modules.prescriptions.infrastructure.consultations_adapter import ConsultationsAdapter
from app.modules.prescriptions.infrastructure.identity_adapter import IdentityAdapter
from app.modules.prescriptions.infrastructure.providers_adapter import ProvidersAdapter
from app.modules.prescriptions.infrastructure.repositories import (
    SqlAlchemyOutboxRepository,
    SqlAlchemyPrescriptionItemRepository,
    SqlAlchemyPrescriptionRepository,
    SqlAlchemyStatusHistoryRepository,
)
from app.modules.providers.application.provider_ports import ProviderQueryService
from app.modules.providers.infrastructure.repositories import (
    SqlAlchemyLocationRepository,
    SqlAlchemyProviderRepository,
    SqlAlchemyServiceRepository,
)
from app.shared.medication_catalogue.port import get_medication_catalogue_adapter
from app.shared.prescriptions.port import PrescriptionDraftResult

_UNSTRUCTURED_ORDER_HEADER = (
    "UNSTRUCTURED LEGACY ORDER — requested from a consultation with free-text medication "
    "lines that could not be mapped to a catalogue entry. A prescriber must add real "
    "structured items via the Prescriptions module before this draft can be validated or issued."
)


def _format_medication_lines(medication_lines: list[dict], clinical_justification: str | None) -> str:
    parts = [_UNSTRUCTURED_ORDER_HEADER, ""]
    for idx, line in enumerate(medication_lines, start=1):
        name = line.get("medicationName") or line.get("medication_name") or "(unnamed medication)"
        dosage = line.get("dosage")
        frequency = line.get("frequency")
        duration = line.get("duration")
        instructions = line.get("instructions")
        detail = ", ".join(
            f"{label}: {value}"
            for label, value in (
                ("dosage", dosage),
                ("frequency", frequency),
                ("duration", duration),
                ("instructions", instructions),
            )
            if value
        )
        parts.append(f"{idx}. {name}" + (f" — {detail}" if detail else ""))
    if clinical_justification:
        parts += ["", f"Clinical justification: {clinical_justification}"]
    return "\n".join(parts)


class ConsultationPrescriptionAdapter:
    """Fresh per call site: `session` is the Consultations request's own
    `AsyncSession` (same transaction, same eventual commit/rollback), never
    a separately-committed one — same rationale
    `ConsultationsAdapter.__init__` documents for the reverse direction.
    """

    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self._session = session
        self._settings = settings
        self._prescriptions = SqlAlchemyPrescriptionRepository(session)
        self._items = SqlAlchemyPrescriptionItemRepository(session)
        self._draft_service = DraftService(
            self._prescriptions,
            self._items,
            SqlAlchemyStatusHistoryRepository(session),
            SqlAlchemyOutboxRepository(session),
            IdentityAdapter(IdentityQueryService(SqlAlchemyUserRepository(session), SqlAlchemyRoleRepository(session))),
            ProvidersAdapter(
                ProviderQueryService(
                    SqlAlchemyProviderRepository(session),
                    SqlAlchemyServiceRepository(session),
                    SqlAlchemyLocationRepository(session),
                )
            ),
            ConsultationsAdapter(session),
            get_medication_catalogue_adapter(),
            settings,
        )
        self._providers = ProvidersAdapter(
            ProviderQueryService(
                SqlAlchemyProviderRepository(session),
                SqlAlchemyServiceRepository(session),
                SqlAlchemyLocationRepository(session),
            )
        )

    async def create_prescription_draft_from_consultation(
        self,
        *,
        consultation_id: uuid.UUID,
        patient_id: uuid.UUID,
        provider_id: uuid.UUID,
        medication_lines: list[dict],
        clinical_justification: str | None,
        idempotency_reference: str,
    ) -> PrescriptionDraftResult:
        provider = await self._providers.get_provider(provider_id)
        if provider is None:
            raise PrescriptionError.for_code("PRESCRIPTION_PRESCRIBER_NOT_FOUND")

        now = datetime.datetime.now(datetime.UTC)
        prescription = await self._draft_service.create_draft(
            actor_user_id=provider.user_id,
            patient_id=patient_id,
            dependant_id=None,
            consultation_id=consultation_id,
            encounter_id=None,
            appointment_id=None,
            prescription_type="STANDARD",
            intent="ORIGINAL_ORDER",
            jurisdiction_country_code=self._settings.prescription_default_jurisdiction_country_code,
            now=now,
        )
        prescription.internal_prescriber_notes = _format_medication_lines(medication_lines, clinical_justification)
        await self._session.flush()
        return PrescriptionDraftResult(prescription_id=prescription.id, status=prescription.clinical_status)

    async def get_prescription_status(self, prescription_id: uuid.UUID) -> str | None:
        prescription = await self._prescriptions.get_by_id(prescription_id)
        return prescription.clinical_status if prescription is not None else None

    async def cancel_prescription_draft(self, prescription_id: uuid.UUID, *, reason: str) -> None:
        prescription = await self._prescriptions.get_by_id(prescription_id)
        if prescription is None:
            return
        await self._draft_service.discard_draft(
            prescription_id,
            actor_user_id=prescription.prescriber_user_id,
            reason_code=reason or "CONSULTATION_PRESCRIPTION_REQUEST_CANCELLED",
            now=datetime.datetime.now(datetime.UTC),
        )
