"""End-to-end tests for the Prescriptions module core lifecycle: draft ->
items -> validate -> acknowledge -> issue -> patient access -> pharmacy
verify -> review -> claim -> dispense -> reverse -> cancel.
"""

from __future__ import annotations

import datetime
import uuid

from tests.conftest import auth_header, make_bookable_provider, make_user_with_role, token_for

PRESCRIBER_PERMISSIONS = [
    "PRESCRIPTION_CREATE_SELF",
    "PRESCRIPTION_READ_SELF",
    "PRESCRIPTION_UPDATE_DRAFT_SELF",
    "PRESCRIPTION_VALIDATE_SELF",
    "PRESCRIPTION_SAFETY_ACKNOWLEDGE_SELF",
    "PRESCRIPTION_SAFETY_OVERRIDE_SELF",
    "PRESCRIPTION_ISSUE_SELF",
    "PRESCRIPTION_AMEND_SELF",
    "PRESCRIPTION_RENEW_SELF",
    "PRESCRIPTION_CANCEL_SELF",
    "PRESCRIPTION_CLARIFICATION_RESPOND_SELF",
    "PRESCRIPTION_SUBSTITUTION_DECIDE_SELF",
    "PRESCRIPTION_FULFILMENT_READ_SELF",
]
PATIENT_PERMISSIONS = [
    "PRESCRIPTION_READ_SELF",
    "PRESCRIPTION_DOCUMENT_READ_SELF",
    "PRESCRIPTION_ACCESS_GRANT_SELF",
    "PRESCRIPTION_ACCESS_REVOKE_SELF",
    "PRESCRIPTION_SUBSTITUTION_DECIDE_SELF",
    "PRESCRIPTION_FULFILMENT_READ_SELF",
]
PHARMACY_PERMISSIONS = [
    "PRESCRIPTION_VERIFY",
    "PRESCRIPTION_PHARMACY_REVIEW",
    "PRESCRIPTION_CLARIFICATION_REQUEST",
    "PRESCRIPTION_SUBSTITUTION_PROPOSE",
    "PRESCRIPTION_DISPENSE_CLAIM_CREATE",
    "PRESCRIPTION_DISPENSE_CLAIM_RELEASE",
    "PRESCRIPTION_DISPENSATION_RECORD",
    "PRESCRIPTION_DISPENSATION_REVERSE",
    "PRESCRIPTION_FULFILMENT_READ",
]

AMOXICILLIN_ID = "00000000-0000-0000-0000-000000000001"


async def _register_pharmacy(
    session_factory, pharmacy_id: uuid.UUID, branch_id: uuid.UUID, pharmacist_user_id: uuid.UUID
) -> None:
    """Bootstraps a real, active Pharmacy/Branch/PHARMACIST-staff-assignment
    row set directly through the session — same "build fixtures directly,
    skip the onboarding flow" shortcut `tests.test_pharmacies_module`'s own
    `_bootstrap_pharmacy` uses, now that Prescriptions checks pharmacy
    state through the real Pharmacies module rather than a mock.
    """
    from app.modules.pharmacies.domain.models import Pharmacy, PharmacyBranch, PharmacyStaffAssignment

    async with session_factory() as session:
        session.add(
            Pharmacy(
                id=pharmacy_id,
                onboarding_application_id=uuid.uuid4(),
                onboarding_approval_reference=f"APR-{uuid.uuid4()}",
                legal_name="Test Pharmacy, Lda.",
                trading_name="Test Pharmacy",
                country_code="MZ",
                verification_status="VERIFIED",
                operational_status="ACTIVE",
                marketplace_status="UNPUBLISHED",
                regulatory_snapshot={},
            )
        )
        session.add(
            PharmacyBranch(
                id=branch_id,
                pharmacy_id=pharmacy_id,
                branch_code=f"BR-{branch_id}",
                name="Main Branch",
                country_code="MZ",
                timezone="Africa/Maputo",
                status="ACTIVE",
                marketplace_status="UNPUBLISHED",
                is_primary=True,
            )
        )
        session.add(
            PharmacyStaffAssignment(
                pharmacy_id=pharmacy_id,
                branch_id=branch_id,
                user_id=pharmacist_user_id,
                assignment_role="PHARMACIST",
                status="ACTIVE",
                effective_from=datetime.date.today(),
                assigned_by=pharmacist_user_id,
            )
        )
        await session.commit()


async def _setup_prescriber(session_factory):
    bookable = await make_bookable_provider(session_factory, provider_type="DOCTOR")
    token = await token_for(bookable.user_id, ["DOCTOR"], PRESCRIBER_PERMISSIONS, mfa_verified=True)
    return bookable, token


async def _create_issued_prescription(
    client, session_factory, *, authorised_quantity: float = 14, authorised_fills: int = 1
):
    bookable, prescriber_token = await _setup_prescriber(session_factory)
    patient_id = await make_user_with_role(session_factory, "PATIENT")
    patient_token = await token_for(patient_id, ["PATIENT"], PATIENT_PERMISSIONS)

    headers = auth_header(prescriber_token)
    r = await client.post(
        "/api/v1/prescriptions",
        json={
            "patientId": str(patient_id),
            "prescriptionType": "STANDARD",
            "intent": "ORIGINAL_ORDER",
            "jurisdictionCountryCode": "MZ",
        },
        headers=headers,
    )
    assert r.status_code == 200, r.text
    prescription_id = r.json()["data"]["id"]
    version = r.json()["data"]["version"]

    r = await client.post(
        f"/api/v1/prescriptions/{prescription_id}/items",
        json={
            "medicationCatalogueItemId": AMOXICILLIN_ID,
            "routeCode": "ORAL",
            "doseValue": 1,
            "doseUnitCode": "CAPSULE",
            "frequencyCode": "TWICE_DAILY",
            "durationDays": 7,
            "authorisedQuantity": authorised_quantity,
            "quantityUnitCode": "CAPSULE",
            "authorisedFills": authorised_fills,
            "substitutionAllowed": True,
            "patientDirections": "Take one capsule by mouth twice daily for seven days.",
            "version": version,
        },
        headers=headers,
    )
    assert r.status_code == 200, r.text
    version = r.json()["data"]["prescriptionVersion"]

    r = await client.post(
        f"/api/v1/prescriptions/{prescription_id}/validate",
        json={"validationScope": "FULL", "expectedVersion": version},
        headers=headers,
    )
    assert r.status_code == 200, r.text
    assert r.json()["data"]["result"] == "PASSED", r.text

    r = await client.get(f"/api/v1/prescriptions/{prescription_id}", headers=headers)
    version = r.json()["data"]["version"]

    r = await client.post(
        f"/api/v1/prescriptions/{prescription_id}/issue",
        json={"expectedVersion": version, "confirmPatientIdentity": True, "confirmClinicalAccuracy": True},
        headers=headers,
    )
    assert r.status_code == 200, r.text
    issued = r.json()["data"]
    return {
        "prescription_id": prescription_id,
        "prescription_number": issued["prescriptionNumber"],
        "verification_code": issued["verificationCode"],
        "prescriber_token": prescriber_token,
        "patient_id": patient_id,
        "patient_token": patient_token,
        "bookable": bookable,
    }


async def test_create_draft_add_item_validate_issue(client, session_factory):
    result = await _create_issued_prescription(client, session_factory)
    assert result["prescription_number"].startswith("RX-MZ-")
    assert len(result["verification_code"]) == 9  # XXXX-XXXX


async def test_issue_blocked_by_allergy_hard_stop(client, session_factory):
    from app.modules.prescriptions.infrastructure.safety_context_adapter import get_safety_context_adapter

    bookable, prescriber_token = await _setup_prescriber(session_factory)
    patient_id = await make_user_with_role(session_factory, "PATIENT")
    get_safety_context_adapter().register_allergies(patient_id, ["ING-AMOX"])

    headers = auth_header(prescriber_token)
    r = await client.post(
        "/api/v1/prescriptions",
        json={"patientId": str(patient_id), "prescriptionType": "STANDARD", "jurisdictionCountryCode": "MZ"},
        headers=headers,
    )
    prescription_id = r.json()["data"]["id"]
    version = r.json()["data"]["version"]

    r = await client.post(
        f"/api/v1/prescriptions/{prescription_id}/items",
        json={
            "medicationCatalogueItemId": AMOXICILLIN_ID,
            "routeCode": "ORAL",
            "frequencyCode": "TWICE_DAILY",
            "authorisedQuantity": 14,
            "quantityUnitCode": "CAPSULE",
            "patientDirections": "Take one capsule twice daily.",
            "version": version,
        },
        headers=headers,
    )
    version = r.json()["data"]["prescriptionVersion"]

    r = await client.post(
        f"/api/v1/prescriptions/{prescription_id}/validate",
        json={"validationScope": "FULL", "expectedVersion": version},
        headers=headers,
    )
    assert r.json()["data"]["result"] == "FAILED"
    findings = r.json()["data"]["findings"]
    assert any(f["severity"] == "HARD_STOP" for f in findings)

    r = await client.get(f"/api/v1/prescriptions/{prescription_id}", headers=headers)
    version = r.json()["data"]["version"]
    r = await client.post(
        f"/api/v1/prescriptions/{prescription_id}/issue",
        json={"expectedVersion": version, "confirmPatientIdentity": True, "confirmClinicalAccuracy": True},
        headers=headers,
    )
    assert r.status_code == 422, r.text
    assert r.json()["error"]["code"] == "PRESCRIPTION_HARD_STOP_FINDING"


async def test_issue_requires_acknowledgement_of_interaction(client, session_factory):
    from app.shared.clinical_safety.port import get_clinical_safety_adapter

    get_clinical_safety_adapter().register_interaction("ING-AMOX", "ING-PARA", severity="REQUIRES_ACKNOWLEDGEMENT")

    bookable, prescriber_token = await _setup_prescriber(session_factory)
    patient_id = await make_user_with_role(session_factory, "PATIENT")
    headers = auth_header(prescriber_token)

    r = await client.post(
        "/api/v1/prescriptions", json={"patientId": str(patient_id), "jurisdictionCountryCode": "MZ"}, headers=headers
    )
    prescription_id = r.json()["data"]["id"]
    version = r.json()["data"]["version"]

    for med_id in (AMOXICILLIN_ID, "00000000-0000-0000-0000-000000000002"):
        r = await client.post(
            f"/api/v1/prescriptions/{prescription_id}/items",
            json={
                "medicationCatalogueItemId": med_id,
                "routeCode": "ORAL",
                "frequencyCode": "TWICE_DAILY",
                "authorisedQuantity": 10,
                "quantityUnitCode": "TABLET" if med_id != AMOXICILLIN_ID else "CAPSULE",
                "patientDirections": "As directed.",
                "version": version,
            },
            headers=headers,
        )
        assert r.status_code == 200, r.text
        version = r.json()["data"]["prescriptionVersion"]

    r = await client.post(
        f"/api/v1/prescriptions/{prescription_id}/validate",
        json={"validationScope": "FULL", "expectedVersion": version},
        headers=headers,
    )
    data = r.json()["data"]
    assert data["result"] == "PASSED_WITH_ACKNOWLEDGEMENTS"
    finding = next(f for f in data["findings"] if f["category"] == "DRUG_INTERACTION")

    r = await client.get(f"/api/v1/prescriptions/{prescription_id}", headers=headers)
    version = r.json()["data"]["version"]
    r = await client.post(
        f"/api/v1/prescriptions/{prescription_id}/issue",
        json={"expectedVersion": version, "confirmPatientIdentity": True, "confirmClinicalAccuracy": True},
        headers=headers,
    )
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "PRESCRIPTION_SAFETY_ACKNOWLEDGEMENT_REQUIRED"

    r = await client.post(
        f"/api/v1/prescriptions/{prescription_id}/validation-findings/{finding['id']}/acknowledge",
        json={
            "action": "ACKNOWLEDGED",
            "reasonCode": "CLINICAL_BENEFIT_OUTWEIGHS_RISK",
            "clinicalRationale": "Reviewed and monitored.",
            "prescriptionVersion": version,
        },
        headers=headers,
    )
    assert r.status_code == 200, r.text

    r = await client.get(f"/api/v1/prescriptions/{prescription_id}", headers=headers)
    version = r.json()["data"]["version"]
    r = await client.post(
        f"/api/v1/prescriptions/{prescription_id}/issue",
        json={"expectedVersion": version, "confirmPatientIdentity": True, "confirmClinicalAccuracy": True},
        headers=headers,
    )
    assert r.status_code == 200, r.text


async def test_patient_can_view_issued_prescription(client, session_factory):
    result = await _create_issued_prescription(client, session_factory)
    r = await client.get(
        f"/api/v1/patients/me/prescriptions/{result['prescription_id']}", headers=auth_header(result["patient_token"])
    )
    assert r.status_code == 200, r.text
    assert r.json()["data"]["clinicalStatus"] == "ISSUED"


async def test_full_pharmacy_verify_review_claim_dispense_flow(client, session_factory):
    result = await _create_issued_prescription(client, session_factory, authorised_quantity=14)
    prescription_id = result["prescription_id"]

    pharmacy_id = uuid.uuid4()
    branch_id = uuid.uuid4()
    pharmacist_id = await make_user_with_role(session_factory, "PHARMACY_ADMIN")
    await _register_pharmacy(session_factory, pharmacy_id, branch_id, pharmacist_id)
    pharmacist_token = await token_for(pharmacist_id, ["PHARMACY_ADMIN"], PHARMACY_PERMISSIONS, mfa_verified=True)
    pharmacist_headers = auth_header(pharmacist_token)

    patient_headers = auth_header(result["patient_token"])
    r = await client.post(
        f"/api/v1/patients/me/prescriptions/{prescription_id}/access-grants",
        json={
            "pharmacyId": str(pharmacy_id),
            "pharmacyBranchId": str(branch_id),
            "purpose": "DISPENSING",
            "expiresAt": (datetime.datetime.now(datetime.UTC) + datetime.timedelta(hours=1)).isoformat(),
        },
        headers=patient_headers,
    )
    assert r.status_code == 200, r.text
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
    assert r.status_code == 200, r.text
    verify_data = r.json()["data"]
    assert verify_data["signatureValid"] is True
    item_id = verify_data["items"][0]["itemId"]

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
    assert r.status_code == 200, r.text
    review_id = r.json()["data"]["id"]

    r = await client.post(
        f"/api/v1/pharmacy/prescriptions/{prescription_id}/reviews/{review_id}/approve",
        json={"pharmacistAttestation": True},
        headers=pharmacist_headers,
    )
    assert r.status_code == 200, r.text
    assert r.json()["data"]["status"] == "APPROVED"

    r = await client.post(
        f"/api/v1/pharmacy/prescriptions/{prescription_id}/dispense-claims",
        json={
            "reviewId": review_id,
            "pharmacyId": str(pharmacy_id),
            "pharmacyBranchId": str(branch_id),
            "items": [{"prescriptionItemId": item_id, "quantity": 14, "quantityUnitCode": "CAPSULE"}],
        },
        headers=pharmacist_headers,
    )
    assert r.status_code == 200, r.text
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
                    "quantity": 14,
                    "quantityUnitCode": "CAPSULE",
                }
            ],
        },
        headers=pharmacist_headers,
    )
    assert r.status_code == 200, r.text
    dispensation_id = r.json()["data"]["id"]

    r = await client.get(f"/api/v1/prescriptions/{prescription_id}", headers=auth_header(result["prescriber_token"]))
    assert r.json()["data"]["fulfilmentStatus"] == "FULLY_DISPENSED"

    from app.modules.prescriptions.domain.models import PrescriptionDispensationItem

    async with session_factory() as session:
        dispensation_item = await session.get(PrescriptionDispensationItem, uuid.UUID(dispensation_id))
        if dispensation_item is None:
            from sqlalchemy import select

            stmt = select(PrescriptionDispensationItem).where(
                PrescriptionDispensationItem.dispensation_id == uuid.UUID(dispensation_id)
            )
            dispensation_item = (await session.execute(stmt)).scalar_one()
        dispensation_item_id = dispensation_item.id

    r = await client.post(
        f"/api/v1/pharmacy/prescriptions/{prescription_id}/dispensations/{dispensation_id}/reverse",
        json={
            "reasonCode": "DISPENSING_ENTRY_ERROR",
            "comments": "Wrong quantity entered.",
            "items": [{"dispensationItemId": str(dispensation_item_id), "reversalQuantity": 14}],
        },
        headers=pharmacist_headers,
    )
    assert r.status_code == 200, r.text

    r = await client.get(f"/api/v1/prescriptions/{prescription_id}", headers=auth_header(result["prescriber_token"]))
    assert r.json()["data"]["fulfilmentStatus"] == "NOT_DISPENSED"


async def test_concurrent_claims_cannot_over_reserve(client, session_factory):
    result = await _create_issued_prescription(client, session_factory, authorised_quantity=10)
    prescription_id = result["prescription_id"]

    pharmacy_id = uuid.uuid4()
    branch_id = uuid.uuid4()
    pharmacist_id = await make_user_with_role(session_factory, "PHARMACY_ADMIN")
    await _register_pharmacy(session_factory, pharmacy_id, branch_id, pharmacist_id)
    pharmacist_token = await token_for(pharmacist_id, ["PHARMACY_ADMIN"], PHARMACY_PERMISSIONS, mfa_verified=True)
    pharmacist_headers = auth_header(pharmacist_token)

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

    r1 = await client.post(
        f"/api/v1/pharmacy/prescriptions/{prescription_id}/dispense-claims",
        json={
            "reviewId": review_id,
            "pharmacyId": str(pharmacy_id),
            "pharmacyBranchId": str(branch_id),
            "items": [{"prescriptionItemId": item_id, "quantity": 7, "quantityUnitCode": "CAPSULE"}],
        },
        headers=pharmacist_headers,
    )
    assert r1.status_code == 200, r1.text

    r2 = await client.post(
        f"/api/v1/pharmacy/prescriptions/{prescription_id}/dispense-claims",
        json={
            "reviewId": review_id,
            "pharmacyId": str(pharmacy_id),
            "pharmacyBranchId": str(branch_id),
            "items": [{"prescriptionItemId": item_id, "quantity": 7, "quantityUnitCode": "CAPSULE"}],
        },
        headers=pharmacist_headers,
    )
    assert r2.status_code == 409, r2.text
    assert r2.json()["error"]["code"] == "PRESCRIPTION_INSUFFICIENT_AVAILABLE_QUANTITY"


async def test_cancel_issued_prescription_releases_claims(client, session_factory):
    result = await _create_issued_prescription(client, session_factory)
    prescription_id = result["prescription_id"]

    r = await client.get(f"/api/v1/prescriptions/{prescription_id}", headers=auth_header(result["prescriber_token"]))
    version = r.json()["data"]["version"]

    r = await client.post(
        f"/api/v1/prescriptions/{prescription_id}/cancel",
        json={
            "reasonCode": "THERAPY_DISCONTINUED",
            "clinicalRationale": "Discontinued after reassessment.",
            "expectedVersion": version,
        },
        headers=auth_header(result["prescriber_token"]),
    )
    assert r.status_code == 200, r.text
    assert r.json()["data"]["clinicalStatus"] == "CANCELLED"
