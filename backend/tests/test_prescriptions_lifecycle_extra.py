"""Wider coverage per the Prescriptions module handoff §11.2/§27 priority
list: amendment after partial dispensing, renewal, expiry (fixed clock),
substitution rejection, dispensation-reversal-exceeds-original, back-office
void/block/unblock, and security/IDOR checks. Complements the breadth-first
happy-path coverage already in `test_prescriptions_lifecycle.py` — still
not exhaustive against spec §27's ~150 scenarios, just a wider slice.

Also covers two features added in the second Prescriptions session
(medication-recall apply/lift, and the real `ConsultationPrescriptionAdapter`),
plus the real Pharmacies-module integration added in a later session
(replacing the mock/HTTP-directory registration this file used to cover).
"""

from __future__ import annotations

import datetime
import uuid

from tests.conftest import auth_header, make_user_with_role, token_for
from tests.test_prescriptions_lifecycle import (
    AMOXICILLIN_ID,
    PATIENT_PERMISSIONS,
    PHARMACY_PERMISSIONS,
    _create_issued_prescription,
    _register_pharmacy,
)

BACKOFFICE_APPROVER_PERMISSIONS = [
    "PRESCRIPTION_SEARCH",
    "PRESCRIPTION_READ_RESTRICTED",
    "PRESCRIPTION_VOID",
    "PRESCRIPTION_DISPENSING_BLOCK",
    "PRESCRIPTION_DISPENSING_UNBLOCK",
    "PRESCRIPTION_DISPENSATION_REVERSAL_APPROVE",
    "PRESCRIPTION_AUDIT_READ",
    "PRESCRIPTION_SECURITY_INVESTIGATE",
    "PRESCRIPTION_MEDICATION_RECALL_MANAGE",
]


async def _backoffice_headers(session_factory) -> dict:
    user_id = await make_user_with_role(session_factory, "BACK_OFFICE_APPROVER")
    token = await token_for(user_id, ["BACK_OFFICE_APPROVER"], BACKOFFICE_APPROVER_PERMISSIONS, mfa_verified=True)
    return auth_header(token)


# --- Amendment after partial dispensing -------------------------------------


async def test_amend_after_partial_dispensing_reports_dispensed_and_supersedes_on_issue(client, session_factory):
    result = await _create_issued_prescription(client, session_factory, authorised_quantity=14)
    prescription_id = result["prescription_id"]
    prescriber_headers = auth_header(result["prescriber_token"])

    pharmacy_id = uuid.uuid4()
    branch_id = uuid.uuid4()
    pharmacist_id = await make_user_with_role(session_factory, "PHARMACY_ADMIN")
    await _register_pharmacy(session_factory, pharmacy_id, branch_id, pharmacist_id)
    pharmacist_headers = auth_header(
        await token_for(pharmacist_id, ["PHARMACY_ADMIN"], PHARMACY_PERMISSIONS, mfa_verified=True)
    )

    r = await client.post(
        f"/api/v1/patients/me/prescriptions/{prescription_id}/access-grants",
        json={
            "pharmacyId": str(pharmacy_id),
            "pharmacyBranchId": str(branch_id),
            "purpose": "DISPENSING",
            "expiresAt": (datetime.datetime.now(datetime.UTC) + datetime.timedelta(hours=1)).isoformat(),
        },
        headers=auth_header(result["patient_token"]),
    )
    grant = r.json()["data"]

    r = await client.post(
        "/api/v1/pharmacy/prescriptions/verify",
        json={
            "prescriptionNumber": result["prescription_number"],
            "verificationToken": grant["verificationToken"],
            "pharmacyId": str(pharmacy_id),
            "pharmacyBranchId": str(branch_id),
        },
        headers=pharmacist_headers,
    )
    item_id = r.json()["data"]["items"][0]["itemId"]

    r = await client.post(
        f"/api/v1/pharmacy/prescriptions/{prescription_id}/reviews",
        json={
            "accessGrantId": grant["id"],
            "pharmacyId": str(pharmacy_id),
            "pharmacyBranchId": str(branch_id),
            "patientIdentityConfirmed": True,
            "signatureConfirmed": True,
        },
        headers=pharmacist_headers,
    )
    review_id = r.json()["data"]["id"]
    await client.post(
        f"/api/v1/pharmacy/prescriptions/{prescription_id}/reviews/{review_id}/approve",
        json={"pharmacistAttestation": True},
        headers=pharmacist_headers,
    )

    r = await client.post(
        f"/api/v1/pharmacy/prescriptions/{prescription_id}/dispense-claims",
        json={
            "reviewId": review_id,
            "pharmacyId": str(pharmacy_id),
            "pharmacyBranchId": str(branch_id),
            "items": [{"prescriptionItemId": item_id, "quantity": 5, "quantityUnitCode": "CAPSULE"}],
        },
        headers=pharmacist_headers,
    )
    claim_id = r.json()["data"]["id"]
    r = await client.post(
        f"/api/v1/pharmacy/prescriptions/{prescription_id}/dispensations",
        json={
            "dispenseClaimId": claim_id,
            "pharmacyId": str(pharmacy_id),
            "pharmacyBranchId": str(branch_id),
            "fulfilmentMode": "COLLECTION",
            "dispensedAt": datetime.datetime.now(datetime.UTC).isoformat(),
            "pharmacistAttestation": True,
            "items": [
                {
                    "prescriptionItemId": item_id,
                    "dispensedMedicationCatalogueItemId": AMOXICILLIN_ID,
                    "quantity": 5,
                    "quantityUnitCode": "CAPSULE",
                }
            ],
        },
        headers=pharmacist_headers,
    )
    assert r.status_code == 200, r.text

    r = await client.post(
        f"/api/v1/prescriptions/{prescription_id}/amend",
        json={
            "reasonCode": "DOSE_ADJUSTMENT",
            "clinicalRationale": "Reduce dose after review.",
            "copyUnfulfilledItems": True,
        },
        headers=prescriber_headers,
    )
    assert r.status_code == 200, r.text
    amend_data = r.json()["data"]
    assert amend_data["priorDispensedItems"], amend_data
    assert amend_data["priorDispensedItems"][0]["dispensedQuantity"] == 5

    new_prescription_id = amend_data["id"]

    r = await client.get(f"/api/v1/prescriptions/{prescription_id}", headers=prescriber_headers)
    assert r.json()["data"]["clinicalStatus"] == "ISSUED", (
        "original must stay ISSUED until the replacement is actually issued"
    )

    r = await client.get(f"/api/v1/prescriptions/{new_prescription_id}", headers=prescriber_headers)
    version = r.json()["data"]["version"]
    r = await client.post(
        f"/api/v1/prescriptions/{new_prescription_id}/validate",
        json={"validationScope": "FULL", "expectedVersion": version},
        headers=prescriber_headers,
    )
    assert r.json()["data"]["result"] == "PASSED", r.text
    r = await client.get(f"/api/v1/prescriptions/{new_prescription_id}", headers=prescriber_headers)
    version = r.json()["data"]["version"]
    r = await client.post(
        f"/api/v1/prescriptions/{new_prescription_id}/issue",
        json={"expectedVersion": version, "confirmPatientIdentity": True, "confirmClinicalAccuracy": True},
        headers=prescriber_headers,
    )
    assert r.status_code == 200, r.text

    r = await client.get(f"/api/v1/prescriptions/{prescription_id}", headers=prescriber_headers)
    assert r.json()["data"]["clinicalStatus"] == "SUPERSEDED"


# --- Renewal -----------------------------------------------------------------


async def test_renew_creates_linked_draft(client, session_factory):
    result = await _create_issued_prescription(client, session_factory)
    prescription_id = result["prescription_id"]
    headers = auth_header(result["prescriber_token"])

    r = await client.post(
        f"/api/v1/prescriptions/{prescription_id}/renew", json={"reasonCode": "CONTINUED_THERAPY"}, headers=headers
    )
    assert r.status_code == 200, r.text
    new_data = r.json()["data"]
    assert new_data["status"] == "DRAFT"
    assert new_data["id"] != prescription_id

    r = await client.get(f"/api/v1/prescriptions/{new_data['id']}/lineage", headers=headers)
    assert r.status_code == 200, r.text
    lineage_ids = {entry["id"] for entry in r.json()["data"]["versions"]}
    assert prescription_id in lineage_ids


# --- Expiry scheduled job (fixed clock) --------------------------------------


async def test_expiry_job_expires_past_due_issued_prescription(client, session_factory):
    from app.modules.prescriptions.application.scheduled_tasks import run_once
    from app.modules.prescriptions.domain.models import Prescription

    result = await _create_issued_prescription(client, session_factory)
    prescription_id = uuid.UUID(result["prescription_id"])

    async with session_factory() as session:
        prescription = await session.get(Prescription, prescription_id)
        # `prescription_validity_check` requires `expires_at > valid_from`
        # whenever both are set, so both must move into the past together.
        prescription.valid_from = datetime.datetime.now(datetime.UTC) - datetime.timedelta(days=2)
        prescription.expires_at = datetime.datetime.now(datetime.UTC) - datetime.timedelta(days=1)
        await session.commit()

    await run_once()

    r = await client.get(f"/api/v1/prescriptions/{prescription_id}", headers=auth_header(result["prescriber_token"]))
    assert r.json()["data"]["clinicalStatus"] == "EXPIRED"


# --- Substitution rejection ---------------------------------------------------


async def test_substitution_proposal_rejected_by_patient(client, session_factory):
    from app.shared.medication_catalogue.port import (
        ActiveIngredient,
        MedicationCatalogueItem,
        get_medication_catalogue_adapter,
    )

    equivalent_id = uuid.uuid4()
    get_medication_catalogue_adapter().register_medication(
        MedicationCatalogueItem(
            id=equivalent_id,
            catalogue_version=1,
            concept_code="RXNORM-AMOX-500-GEN",
            brand_name="Amoxi-Generic",
            generic_name="Amoxicillin",
            active_ingredients=[ActiveIngredient("ING-AMOX", "Amoxicillin", 500, "mg")],
            dosage_form="CAPSULE",
            route_options=["ORAL"],
            dose_unit_options=["CAPSULE"],
            default_quantity_unit="CAPSULE",
            package_size=21,
            package_unit="CAPSULE",
            manufacturer="Other Labs",
            prescription_classification="PRESCRIPTION_ONLY",
            regulatory_schedule="UNSCHEDULED",
            substitution_group="AMOXICILLIN_500MG",
        )
    )

    result = await _create_issued_prescription(client, session_factory)
    prescription_id = result["prescription_id"]

    pharmacy_id = uuid.uuid4()
    branch_id = uuid.uuid4()
    pharmacist_id = await make_user_with_role(session_factory, "PHARMACY_ADMIN")
    await _register_pharmacy(session_factory, pharmacy_id, branch_id, pharmacist_id)
    pharmacist_headers = auth_header(
        await token_for(pharmacist_id, ["PHARMACY_ADMIN"], PHARMACY_PERMISSIONS, mfa_verified=True)
    )

    r = await client.post(
        f"/api/v1/patients/me/prescriptions/{prescription_id}/access-grants",
        json={
            "pharmacyId": str(pharmacy_id),
            "pharmacyBranchId": str(branch_id),
            "purpose": "DISPENSING",
            "expiresAt": (datetime.datetime.now(datetime.UTC) + datetime.timedelta(hours=1)).isoformat(),
        },
        headers=auth_header(result["patient_token"]),
    )
    grant = r.json()["data"]
    r = await client.post(
        "/api/v1/pharmacy/prescriptions/verify",
        json={
            "prescriptionNumber": result["prescription_number"],
            "verificationToken": grant["verificationToken"],
            "pharmacyId": str(pharmacy_id),
            "pharmacyBranchId": str(branch_id),
        },
        headers=pharmacist_headers,
    )
    item_id = r.json()["data"]["items"][0]["itemId"]
    r = await client.post(
        f"/api/v1/pharmacy/prescriptions/{prescription_id}/reviews",
        json={
            "accessGrantId": grant["id"],
            "pharmacyId": str(pharmacy_id),
            "pharmacyBranchId": str(branch_id),
            "patientIdentityConfirmed": True,
            "signatureConfirmed": True,
        },
        headers=pharmacist_headers,
    )
    review_id = r.json()["data"]["id"]

    r = await client.post(
        f"/api/v1/pharmacy/prescriptions/{prescription_id}/items/{item_id}/substitutions",
        json={
            "pharmacyReviewId": review_id,
            "pharmacyId": str(pharmacy_id),
            "pharmacyBranchId": str(branch_id),
            "proposedMedicationCatalogueItemId": str(equivalent_id),
            "reasonCode": "OUT_OF_STOCK",
            "equivalenceBasis": "SAME_INGREDIENT_STRENGTH_FORM",
        },
        headers=pharmacist_headers,
    )
    assert r.status_code == 200, r.text
    substitution = r.json()["data"]
    assert substitution["status"] == "PATIENT_APPROVAL_REQUIRED"

    r = await client.post(
        f"/api/v1/patients/me/prescriptions/{prescription_id}/substitutions/{substitution['id']}/decision",
        json={"decision": "REJECTED"},
        headers=auth_header(result["patient_token"]),
    )
    assert r.status_code == 200, r.text
    assert r.json()["data"]["status"] == "REJECTED"


# --- Dispensation reversal exceeds original -----------------------------------


async def test_reversal_exceeding_original_dispensed_quantity_rejected(client, session_factory):
    result = await _create_issued_prescription(client, session_factory, authorised_quantity=14)
    prescription_id = result["prescription_id"]

    pharmacy_id = uuid.uuid4()
    branch_id = uuid.uuid4()
    pharmacist_id = await make_user_with_role(session_factory, "PHARMACY_ADMIN")
    await _register_pharmacy(session_factory, pharmacy_id, branch_id, pharmacist_id)
    pharmacist_headers = auth_header(
        await token_for(pharmacist_id, ["PHARMACY_ADMIN"], PHARMACY_PERMISSIONS, mfa_verified=True)
    )

    r = await client.post(
        f"/api/v1/patients/me/prescriptions/{prescription_id}/access-grants",
        json={
            "pharmacyId": str(pharmacy_id),
            "pharmacyBranchId": str(branch_id),
            "purpose": "DISPENSING",
            "expiresAt": (datetime.datetime.now(datetime.UTC) + datetime.timedelta(hours=1)).isoformat(),
        },
        headers=auth_header(result["patient_token"]),
    )
    grant = r.json()["data"]
    r = await client.post(
        "/api/v1/pharmacy/prescriptions/verify",
        json={
            "prescriptionNumber": result["prescription_number"],
            "verificationToken": grant["verificationToken"],
            "pharmacyId": str(pharmacy_id),
            "pharmacyBranchId": str(branch_id),
        },
        headers=pharmacist_headers,
    )
    item_id = r.json()["data"]["items"][0]["itemId"]
    r = await client.post(
        f"/api/v1/pharmacy/prescriptions/{prescription_id}/reviews",
        json={
            "accessGrantId": grant["id"],
            "pharmacyId": str(pharmacy_id),
            "pharmacyBranchId": str(branch_id),
            "patientIdentityConfirmed": True,
            "signatureConfirmed": True,
        },
        headers=pharmacist_headers,
    )
    review_id = r.json()["data"]["id"]
    await client.post(
        f"/api/v1/pharmacy/prescriptions/{prescription_id}/reviews/{review_id}/approve",
        json={"pharmacistAttestation": True},
        headers=pharmacist_headers,
    )

    r = await client.post(
        f"/api/v1/pharmacy/prescriptions/{prescription_id}/dispense-claims",
        json={
            "reviewId": review_id,
            "pharmacyId": str(pharmacy_id),
            "pharmacyBranchId": str(branch_id),
            "items": [{"prescriptionItemId": item_id, "quantity": 10, "quantityUnitCode": "CAPSULE"}],
        },
        headers=pharmacist_headers,
    )
    claim_id = r.json()["data"]["id"]
    r = await client.post(
        f"/api/v1/pharmacy/prescriptions/{prescription_id}/dispensations",
        json={
            "dispenseClaimId": claim_id,
            "pharmacyId": str(pharmacy_id),
            "pharmacyBranchId": str(branch_id),
            "fulfilmentMode": "COLLECTION",
            "dispensedAt": datetime.datetime.now(datetime.UTC).isoformat(),
            "pharmacistAttestation": True,
            "items": [
                {
                    "prescriptionItemId": item_id,
                    "dispensedMedicationCatalogueItemId": AMOXICILLIN_ID,
                    "quantity": 10,
                    "quantityUnitCode": "CAPSULE",
                }
            ],
        },
        headers=pharmacist_headers,
    )
    dispensation_id = r.json()["data"]["id"]

    from sqlalchemy import select

    from app.modules.prescriptions.domain.models import PrescriptionDispensationItem

    async with session_factory() as session:
        stmt = select(PrescriptionDispensationItem).where(
            PrescriptionDispensationItem.dispensation_id == uuid.UUID(dispensation_id)
        )
        dispensation_item = (await session.execute(stmt)).scalar_one()
        dispensation_item_id = dispensation_item.id

    r = await client.post(
        f"/api/v1/pharmacy/prescriptions/{prescription_id}/dispensations/{dispensation_id}/reverse",
        json={
            "reasonCode": "DISPENSING_ENTRY_ERROR",
            "comments": "Attempted over-reversal.",
            "items": [{"dispensationItemId": str(dispensation_item_id), "reversalQuantity": 999}],
        },
        headers=pharmacist_headers,
    )
    assert r.status_code == 409, r.text
    assert r.json()["error"]["code"] == "PRESCRIPTION_DISPENSATION_REVERSAL_EXCEEDS_ORIGINAL"


# --- Back-office void/block/unblock -------------------------------------------


async def test_backoffice_block_unblock_and_void(client, session_factory):
    result = await _create_issued_prescription(client, session_factory)
    prescription_id = result["prescription_id"]
    backoffice_headers = await _backoffice_headers(session_factory)

    r = await client.post(
        f"/api/v1/back-office/prescriptions/{prescription_id}/block-dispensing",
        json={"reasonCode": "SUSPECTED_FRAUD"},
        headers=backoffice_headers,
    )
    assert r.status_code == 200, r.text
    assert r.json()["data"]["fulfilmentStatus"] == "DISPENSING_BLOCKED"

    r = await client.post(
        f"/api/v1/back-office/prescriptions/{prescription_id}/unblock-dispensing",
        json={"reasonCode": "INVESTIGATION_CLOSED"},
        headers=backoffice_headers,
    )
    assert r.status_code == 200, r.text
    assert r.json()["data"]["fulfilmentStatus"] == "NOT_DISPENSED"

    r = await client.get(f"/api/v1/prescriptions/{prescription_id}", headers=auth_header(result["prescriber_token"]))
    version = r.json()["data"]["version"]
    r = await client.post(
        f"/api/v1/back-office/prescriptions/{prescription_id}/void",
        json={"reasonCode": "COURT_ORDER", "comments": "Voided per legal request.", "expectedVersion": version},
        headers=backoffice_headers,
    )
    assert r.status_code == 200, r.text
    assert r.json()["data"]["clinicalStatus"] == "VOIDED"


# --- Security / IDOR -----------------------------------------------------------


async def test_patient_cannot_read_another_patients_prescription(client, session_factory):
    result = await _create_issued_prescription(client, session_factory)
    other_patient_id = await make_user_with_role(session_factory, "PATIENT")
    other_token = await token_for(other_patient_id, ["PATIENT"], PATIENT_PERMISSIONS)

    r = await client.get(
        f"/api/v1/patients/me/prescriptions/{result['prescription_id']}", headers=auth_header(other_token)
    )
    assert r.status_code == 404, r.text
    assert r.json()["error"]["code"] == "PRESCRIPTION_NOT_FOUND"


async def test_pharmacy_verify_with_invalid_token_rejected(client, session_factory):
    result = await _create_issued_prescription(client, session_factory)
    pharmacy_id = uuid.uuid4()
    branch_id = uuid.uuid4()
    pharmacist_id = await make_user_with_role(session_factory, "PHARMACY_ADMIN")
    await _register_pharmacy(session_factory, pharmacy_id, branch_id, pharmacist_id)
    pharmacist_headers = auth_header(
        await token_for(pharmacist_id, ["PHARMACY_ADMIN"], PHARMACY_PERMISSIONS, mfa_verified=True)
    )

    r = await client.post(
        "/api/v1/pharmacy/prescriptions/verify",
        json={
            "prescriptionNumber": result["prescription_number"],
            "verificationToken": "not-a-real-token",
            "pharmacyId": str(pharmacy_id),
            "pharmacyBranchId": str(branch_id),
        },
        headers=pharmacist_headers,
    )
    assert r.status_code != 200
    assert r.json()["error"]["code"] == "PRESCRIPTION_VERIFICATION_TOKEN_INVALID"


# --- Real Pharmacies module integration (replaces the old mock/HTTP-directory setup) ---


async def test_pharmacies_adapter_reflects_real_pharmacy_branch_and_staff_state(client, session_factory):
    """`PharmacyReviewService`/`DispensingService` no longer check
    `app.shared.pharmacy.port.MockPharmacyAdapter` — they check the real
    Pharmacies module through `app.modules.prescriptions.infrastructure.pharmacies_adapter.PharmaciesAdapter`.
    This exercises that adapter directly against real rows, including the
    two cases the old mock could never express (a non-active branch, and
    a staff member who isn't a pharmacist)."""
    from app.modules.pharmacies.domain.models import Pharmacy, PharmacyBranch, PharmacyStaffAssignment
    from app.modules.prescriptions.infrastructure.pharmacies_adapter import PharmaciesAdapter

    pharmacy_id = uuid.uuid4()
    active_branch_id = uuid.uuid4()
    suspended_branch_id = uuid.uuid4()
    pharmacist_id = await make_user_with_role(session_factory, "PHARMACY_ADMIN")
    cashier_id = await make_user_with_role(session_factory, "PHARMACY_ADMIN")

    await _register_pharmacy(session_factory, pharmacy_id, active_branch_id, pharmacist_id)

    async with session_factory() as session:
        pharmacy = await session.get(Pharmacy, pharmacy_id)
        session.add(
            PharmacyBranch(
                id=suspended_branch_id,
                pharmacy_id=pharmacy_id,
                branch_code="BR-SUSPENDED",
                name="Suspended Branch",
                country_code="MZ",
                timezone="Africa/Maputo",
                status="SUSPENDED",
                marketplace_status="UNPUBLISHED",
                is_primary=False,
            )
        )
        session.add(
            PharmacyStaffAssignment(
                pharmacy_id=pharmacy_id,
                branch_id=active_branch_id,
                user_id=cashier_id,
                assignment_role="CUSTOMER_SUPPORT",
                status="ACTIVE",
                effective_from=datetime.date.today(),
                assigned_by=pharmacist_id,
            )
        )
        await session.commit()
        pharmacy_pk = pharmacy.id

        adapter = PharmaciesAdapter(session)
        assert await adapter.is_pharmacy_active(pharmacy_pk)
        assert await adapter.is_pharmacy_branch_active(active_branch_id)
        assert not await adapter.is_pharmacy_branch_active(suspended_branch_id)
        assert await adapter.is_pharmacist_authorised(
            pharmacist_id, pharmacy_id=pharmacy_id, branch_id=active_branch_id
        )
        # A CUSTOMER_SUPPORT staff assignment is active, but not a pharmacist.
        assert not await adapter.is_pharmacist_authorised(
            cashier_id, pharmacy_id=pharmacy_id, branch_id=active_branch_id
        )
        assert not await adapter.is_pharmacist_authorised(
            uuid.uuid4(), pharmacy_id=pharmacy_id, branch_id=active_branch_id
        )


# --- New this session: medication recall --------------------------------------


async def test_medication_recall_blocks_and_lift_unblocks_only_recalled(client, session_factory):
    from app.shared.medication_catalogue.port import get_medication_catalogue_adapter

    result = await _create_issued_prescription(client, session_factory)
    prescription_id = result["prescription_id"]
    backoffice_headers = await _backoffice_headers(session_factory)

    # A prescription manually blocked for an unrelated reason must not be
    # unblocked by lifting a recall that never blocked it.
    manual_block_result = await _create_issued_prescription(client, session_factory)
    manual_prescription_id = manual_block_result["prescription_id"]
    await client.post(
        f"/api/v1/back-office/prescriptions/{manual_prescription_id}/block-dispensing",
        json={"reasonCode": "SUSPECTED_FRAUD"},
        headers=backoffice_headers,
    )

    # `get_medication_catalogue_adapter()` is a process-global singleton
    # (no per-test reset) — an assertion failure between apply and lift
    # would otherwise leave Amoxicillin permanently `recalled` for every
    # later test in this pytest session, since `_resolve_catalogue_item`
    # hard-blocks any recalled medication at draft-item-add time. The
    # `finally` guarantees the lift always runs.
    try:
        r = await client.post(
            f"/api/v1/back-office/prescriptions/medication-recalls/{AMOXICILLIN_ID}/apply",
            json={"reasonCode": "MANUFACTURER_DEFECT", "comments": "Batch contamination reported."},
            headers=backoffice_headers,
        )
        assert r.status_code == 200, r.text
        data = r.json()["data"]
        assert prescription_id in data["affectedPrescriptionIds"]
        assert manual_prescription_id not in data["affectedPrescriptionIds"]  # already blocked, so skipped

        r = await client.get(
            f"/api/v1/prescriptions/{prescription_id}", headers=auth_header(result["prescriber_token"])
        )
        assert r.json()["data"]["fulfilmentStatus"] == "DISPENSING_BLOCKED"

        assert await get_medication_catalogue_adapter().is_medication_recalled(uuid.UUID(AMOXICILLIN_ID))
    finally:
        r = await client.post(
            f"/api/v1/back-office/prescriptions/medication-recalls/{AMOXICILLIN_ID}/lift",
            json={"comments": "Recall lifted after investigation."},
            headers=backoffice_headers,
        )
        assert r.status_code == 200, r.text
        lift_data = r.json()["data"]

    assert prescription_id in lift_data["affectedPrescriptionIds"]
    assert manual_prescription_id not in lift_data["affectedPrescriptionIds"]

    r = await client.get(f"/api/v1/prescriptions/{prescription_id}", headers=auth_header(result["prescriber_token"]))
    assert r.json()["data"]["fulfilmentStatus"] == "NOT_DISPENSED"

    r = await client.get(
        f"/api/v1/prescriptions/{manual_prescription_id}", headers=auth_header(manual_block_result["prescriber_token"])
    )
    assert r.json()["data"]["fulfilmentStatus"] == "DISPENSING_BLOCKED", (
        "manual block must survive an unrelated recall lift"
    )

    assert not await get_medication_catalogue_adapter().is_medication_recalled(uuid.UUID(AMOXICILLIN_ID))


# --- New this session: real Consultations<->Prescriptions adapter ------------


async def test_consultation_prescription_adapter_creates_real_draft_and_can_be_discarded(session_factory):
    from app.core.config import get_settings
    from app.modules.consultations.domain.models import Consultation
    from app.modules.prescriptions.domain.models import Prescription
    from app.modules.prescriptions.infrastructure.consultation_prescription_adapter import (
        ConsultationPrescriptionAdapter,
    )
    from tests.conftest import create_consultation_via_adapter, make_confirmed_appointment

    appt = await make_confirmed_appointment(session_factory, provider_type="DOCTOR")
    consultation_id = await create_consultation_via_adapter(session_factory, appt.appointment_id)
    async with session_factory() as session:
        consultation = await session.get(Consultation, consultation_id)
        consultation.status = "IN_PROGRESS"
        await session.commit()

    async with session_factory() as session:
        adapter = ConsultationPrescriptionAdapter(session, get_settings())
        result = await adapter.create_prescription_draft_from_consultation(
            consultation_id=consultation_id,
            patient_id=appt.patient_user_id,
            provider_id=appt.provider_id,
            medication_lines=[
                {"medicationName": "Amoxicillin", "dosage": "500mg", "frequency": "TID", "duration": "7 days"}
            ],
            clinical_justification="Bacterial infection.",
            idempotency_reference=str(uuid.uuid4()),
        )
        await session.commit()

    assert result.status == "DRAFT"

    async with session_factory() as session:
        prescription = await session.get(Prescription, result.prescription_id)
        assert prescription is not None
        assert prescription.consultation_id == consultation_id
        assert prescription.patient_id == appt.patient_user_id
        assert "UNSTRUCTURED LEGACY ORDER" in prescription.internal_prescriber_notes
        assert "Amoxicillin" in prescription.internal_prescriber_notes

    async with session_factory() as session:
        adapter = ConsultationPrescriptionAdapter(session, get_settings())
        status = await adapter.get_prescription_status(result.prescription_id)
        assert status == "DRAFT"
        await adapter.cancel_prescription_draft(result.prescription_id, reason="CONSULTATION_CANCELLED")
        await session.commit()

    async with session_factory() as session:
        adapter = ConsultationPrescriptionAdapter(session, get_settings())
        status = await adapter.get_prescription_status(result.prescription_id)
        assert status == "DISCARDED"
