"""Deterministic canonical-payload construction and hashing for the
Prescriptions module (spec sections 9.2, 17.4, 27.9).

`build_canonical_payload` includes only clinical-intent fields (medicine,
dose, route, frequency, quantity, patient, prescriber, validity,
directions) — status history, audit metadata, and document-processing
state are deliberately excluded so those can change without altering the
hash a signature was computed over (spec 27.9's "excluded operational
fields" test requirement). Item order follows `sequence_number`, and
`canonicalize_json` (borrowed technique from
`app.modules.consultations.infrastructure.crypto`, kept as this module's
own self-contained copy per that file's own "no cross-module security
primitive sharing" precedent) guarantees stable key ordering so JSON
property order never affects the hash.
"""

from __future__ import annotations

import hashlib
import json

from app.modules.prescriptions.domain.models import Prescription, PrescriptionItem


def canonicalize_json(data: dict) -> str:
    return json.dumps(data, sort_keys=True, separators=(",", ":"), default=str)


def content_hash(canonical_text: str) -> str:
    return hashlib.sha256(canonical_text.encode("utf-8")).hexdigest()


def build_canonical_payload(prescription: Prescription, items: list[PrescriptionItem]) -> dict:
    ordered_items = sorted(items, key=lambda i: i.sequence_number)
    return {
        "prescriptionId": str(prescription.id),
        "rootPrescriptionId": str(prescription.root_prescription_id),
        "supersedesPrescriptionId": str(prescription.supersedes_prescription_id)
        if prescription.supersedes_prescription_id
        else None,
        "patientId": str(prescription.patient_id),
        "dependantId": str(prescription.dependant_id) if prescription.dependant_id else None,
        "prescriberProviderId": str(prescription.prescriber_provider_id),
        "prescriberUserId": str(prescription.prescriber_user_id),
        "jurisdictionCountryCode": prescription.jurisdiction_country_code,
        "prescriptionType": prescription.prescription_type,
        "intent": prescription.intent,
        "validFrom": prescription.valid_from.isoformat() if prescription.valid_from else None,
        "expiresAt": prescription.expires_at.isoformat() if prescription.expires_at else None,
        "clinicalIndicationCode": prescription.clinical_indication_code,
        "clinicalIndicationText": prescription.clinical_indication_text,
        "items": [
            {
                "sequenceNumber": item.sequence_number,
                "medicationCatalogueItemId": str(item.medication_catalogue_item_id),
                "medicationCatalogueVersion": item.medication_catalogue_version,
                "activeIngredients": item.active_ingredients_snapshot,
                "routeCode": item.route_code,
                "doseValue": float(item.dose_value) if item.dose_value is not None else None,
                "doseUnitCode": item.dose_unit_code,
                "frequencyCode": item.frequency_code,
                "frequencyText": item.frequency_text,
                "durationDays": item.duration_days,
                "startDate": item.start_date.isoformat() if item.start_date else None,
                "endDate": item.end_date.isoformat() if item.end_date else None,
                "authorisedQuantity": float(item.authorised_quantity),
                "quantityUnitCode": item.quantity_unit_code,
                "authorisedFills": item.authorised_fills,
                "asNeeded": item.as_needed,
                "substitutionAllowed": item.substitution_allowed,
                "patientDirections": item.patient_directions,
            }
            for item in ordered_items
        ],
    }
