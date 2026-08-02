"""End-to-end smoke test for the Pharmacies module (sections 11-13):
profile -> branch -> staff bootstrap -> listing -> price -> activation ->
inventory receipt/adjustment -> public marketplace discovery.

There is no self-service "create pharmacy" or "first staff assignment"
API by design (spec gives Onboarding, not Pharmacies, ownership of
approval, and a pharmacy's very first `PHARMACY_OWNER` assignment can't be
created through an endpoint that itself requires an existing assignment —
see `app.modules.pharmacies.infrastructure.onboarding_adapter`'s
docstring). This test bootstraps both directly through the application
services, the same way `tests/test_providers_creation.py` bootstraps a
provider through `ProviderPortAdapter` rather than an HTTP call.
"""

from __future__ import annotations

import datetime
import uuid

from tests.conftest import (
    ONBOARDING_APPLICANT_PERMISSIONS,
    ONBOARDING_APPROVER_PERMISSIONS,
    ONBOARDING_REVIEWER_PERMISSIONS,
    auth_header,
    make_user_with_role,
    token_for,
)

PHARMACY_PERMISSIONS = [
    "PHARMACY_PROFILE_READ_SELF",
    "PHARMACY_PROFILE_UPDATE_SELF",
    "PHARMACY_BRANCH_READ_SELF",
    "PHARMACY_BRANCH_MANAGE_SELF",
    "PHARMACY_STAFF_READ_SELF",
    "PHARMACY_STAFF_MANAGE_SELF",
    "PHARMACY_LISTING_READ_SELF",
    "PHARMACY_LISTING_CREATE_SELF",
    "PHARMACY_LISTING_UPDATE_SELF",
    "PHARMACY_LISTING_ACTIVATE_SELF",
    "PHARMACY_LISTING_ARCHIVE_SELF",
    "PHARMACY_PRICE_MANAGE_SELF",
    "PHARMACY_IMPORT_MANAGE_SELF",
    "PHARMACY_INVENTORY_READ_SELF",
    "PHARMACY_INVENTORY_RECEIVE_SELF",
    "PHARMACY_INVENTORY_ADJUST_SELF",
    "PHARMACY_INVENTORY_QUARANTINE_SELF",
]

# Pre-seeded in app.shared.medication_catalogue.port's mock — OTC, so
# listing activation doesn't need the moderation-approval step.
PARACETAMOL_ID = "00000000-0000-0000-0000-000000000002"
# Also pre-seeded, and PRESCRIPTION_ONLY — the contrast the back-office
# `classification` filter is tested against.
AMOXICILLIN_ID = "00000000-0000-0000-0000-000000000001"


async def _bootstrap_pharmacy(session_factory, owner_user_id: uuid.UUID) -> uuid.UUID:
    from app.modules.pharmacies.application.pharmacy_profile_service import PharmacyProfileService
    from app.modules.pharmacies.domain.models import PharmacyStaffAssignment
    from app.modules.pharmacies.infrastructure.repositories import (
        SqlAlchemyOutboxRepository,
        SqlAlchemyPharmacyRepository,
    )

    async with session_factory() as session:
        service = PharmacyProfileService(SqlAlchemyPharmacyRepository(session), SqlAlchemyOutboxRepository(session))
        pharmacy = await service.create_operational_pharmacy(
            onboarding_application_id=uuid.uuid4(),
            onboarding_approval_reference=f"APR-{uuid.uuid4()}",
            legal_name="Example Pharmacy, Lda.",
            trading_name="Example Pharmacy",
            country_code="MZ",
            registration_number=f"REG-{uuid.uuid4()}",
            licence_number="LIC-001",
            regulatory_snapshot={"onboardingChecks": "passed"},
        )
        await service.activate_pharmacy(
            pharmacy, approval_reference=pharmacy.onboarding_approval_reference, now=datetime.datetime.now(datetime.UTC)
        )
        session.add(
            PharmacyStaffAssignment(
                pharmacy_id=pharmacy.id,
                branch_id=None,
                user_id=owner_user_id,
                assignment_role="PHARMACY_OWNER",
                status="ACTIVE",
                effective_from=datetime.date.today(),
                assigned_by=owner_user_id,
            )
        )
        await session.commit()
        return pharmacy.id


async def test_pharmacy_self_service_end_to_end(client, session_factory):
    user_id = await make_user_with_role(session_factory, "PHARMACY_ADMIN")
    pharmacy_id = await _bootstrap_pharmacy(session_factory, user_id)
    token = await token_for(user_id, ["PHARMACY_ADMIN"], PHARMACY_PERMISSIONS, mfa_verified=True)
    headers = auth_header(token)

    r = await client.get("/api/v1/pharmacies/me", headers=headers)
    assert r.status_code == 200, r.text
    assert r.json()["data"]["id"] == str(pharmacy_id)
    assert r.json()["data"]["operationalStatus"] == "ACTIVE"

    r = await client.post(
        "/api/v1/pharmacies/me/branches",
        headers=headers,
        json={
            "branchCode": "MAPUTO-001",
            "name": "Example Pharmacy Maputo",
            "countryCode": "MZ",
            "timezone": "Africa/Maputo",
            "addressLine1": "Avenida Example 123",
            "city": "Maputo",
            "collectionEnabled": True,
            "deliveryEnabled": False,
        },
    )
    assert r.status_code == 200, r.text
    branch_id = r.json()["data"]["id"]
    assert r.json()["data"]["isPrimary"] is True

    r = await client.post(f"/api/v1/pharmacies/me/branches/{branch_id}/activate", headers=headers)
    assert r.status_code == 200, r.text
    assert r.json()["data"]["status"] == "ACTIVE"

    r = await client.post(
        f"/api/v1/pharmacies/me/branches/{branch_id}/listings",
        headers=headers,
        json={
            "medicationCatalogueItemId": PARACETAMOL_ID,
            "sellerSku": "EX-PHAR-000123",
            "saleUnitCode": "PACK",
            "unitsPerSaleUnit": 20,
            "maximumQuantityPerOrder": 3,
            "collectionEnabled": True,
            "deliveryEnabled": False,
        },
    )
    assert r.status_code == 200, r.text
    listing = r.json()["data"]
    listing_id = listing["id"]
    assert listing["prescriptionClassification"] == "OTC"
    assert listing["status"] == "DRAFT"
    assert listing["moderationStatus"] == "NOT_REQUIRED"

    r = await client.post(
        f"/api/v1/pharmacies/me/branches/{branch_id}/listings/{listing_id}/prices",
        headers=headers,
        json={
            "amount": 425.00,
            "currency": "MZN",
            "taxIncluded": True,
            "effectiveFrom": datetime.datetime.now(datetime.UTC).isoformat(),
            "reasonCode": "STANDARD_PRICE_UPDATE",
        },
    )
    assert r.status_code == 200, r.text

    r = await client.post(f"/api/v1/pharmacies/me/branches/{branch_id}/listings/{listing_id}/activate", headers=headers)
    assert r.status_code == 200, r.text
    assert r.json()["data"]["status"] == "ACTIVE"
    assert r.json()["data"]["publiclyVisible"] is True

    r = await client.post(
        f"/api/v1/pharmacies/me/branches/{branch_id}/inventory/receipts",
        headers=headers,
        json={
            "listingId": listing_id,
            "quantity": 100,
            "quantityUnitCode": "PACK",
            "batchNumber": "BATCH-2026-001",
            "productExpiryDate": "2028-06-30",
            "receivedDate": "2026-07-26",
            "reasonCode": "SUPPLIER_RECEIPT",
        },
    )
    assert r.status_code == 200, r.text
    assert r.json()["data"]["balance"]["onHandQuantity"] == 100
    assert r.json()["data"]["balance"]["availableQuantity"] == 100
    balance_version = r.json()["data"]["balance"]["version"]

    r = await client.post(
        f"/api/v1/pharmacies/me/branches/{branch_id}/inventory/adjustments",
        headers=headers,
        json={
            "listingId": listing_id,
            "adjustmentType": "ADJUSTMENT_OUT",
            "quantity": 2,
            "reasonCode": "DAMAGED_STOCK",
            "expectedBalanceVersion": balance_version,
        },
    )
    assert r.status_code == 200, r.text
    assert r.json()["data"]["onHandQuantity"] == 98
    assert r.json()["data"]["availableQuantity"] == 98

    r = await client.get(f"/api/v1/pharmacies/me/branches/{branch_id}/inventory", headers=headers)
    assert r.status_code == 200, r.text
    assert r.json()["data"]["content"][0]["availableQuantity"] == 98

    # Public marketplace should now surface the active, priced, in-stock listing.
    r = await client.get("/api/v1/public/marketplace/medicines", params={"query": "Panado"})
    assert r.status_code == 200, r.text
    content = r.json()["data"]["content"]
    assert any(o["listingId"] == listing_id for o in content)
    offer = next(o for o in content if o["listingId"] == listing_id)
    assert offer["availability"] == "IN_STOCK"
    assert offer["price"]["amount"] == 425.0
    assert offer["prescriptionRequired"] is False
    assert offer["pharmacy"]["verified"] is True

    r = await client.get(f"/api/v1/public/marketplace/listings/{listing_id}")
    assert r.status_code == 200, r.text
    assert r.json()["data"]["branch"]["city"] == "Maputo"


BACK_OFFICE_PERMISSIONS = [
    "PHARMACY_SEARCH",
    "PHARMACY_READ",
    "PHARMACY_SUSPEND",
    "PHARMACY_REINSTATE",
    "PHARMACY_LISTING_MODERATE",
]


async def test_back_office_pharmacy_and_listing_administration(client, session_factory):
    owner_id = await make_user_with_role(session_factory, "PHARMACY_ADMIN")
    pharmacy_id = await _bootstrap_pharmacy(session_factory, owner_id)
    owner_token = await token_for(owner_id, ["PHARMACY_ADMIN"], PHARMACY_PERMISSIONS, mfa_verified=True)
    owner_headers = auth_header(owner_token)

    bo_user_id = await make_user_with_role(session_factory, "BACK_OFFICE_APPROVER")
    bo_token = await token_for(bo_user_id, ["BACK_OFFICE_APPROVER"], BACK_OFFICE_PERMISSIONS, mfa_verified=True)
    bo_headers = auth_header(bo_token)

    r = await client.post(
        "/api/v1/pharmacies/me/branches",
        headers=owner_headers,
        json={"branchCode": "BO-1", "name": "Back Office Branch", "countryCode": "MZ", "timezone": "Africa/Maputo"},
    )
    assert r.status_code == 200, r.text
    branch_id = r.json()["data"]["id"]

    r = await client.post(
        f"/api/v1/pharmacies/me/branches/{branch_id}/listings",
        headers=owner_headers,
        json={
            "medicationCatalogueItemId": PARACETAMOL_ID,
            "sellerSku": "BO-SKU-1",
            "saleUnitCode": "PACK",
            "unitsPerSaleUnit": 10,
        },
    )
    assert r.status_code == 200, r.text
    listing_id = r.json()["data"]["id"]

    r = await client.get("/api/v1/back-office/pharmacies", headers=bo_headers, params={"name": "Example"})
    assert r.status_code == 200, r.text
    assert any(p["id"] == str(pharmacy_id) for p in r.json()["data"]["content"])

    r = await client.get(f"/api/v1/back-office/pharmacies/{pharmacy_id}", headers=bo_headers)
    assert r.status_code == 200, r.text
    assert r.json()["data"]["pharmacy"]["id"] == str(pharmacy_id)
    assert any(b["id"] == branch_id for b in r.json()["data"]["branches"])

    r = await client.post(
        f"/api/v1/back-office/pharmacies/{pharmacy_id}/suspend",
        headers=bo_headers,
        json={"reasonCode": "LICENCE_REVIEW", "comments": "Pending licence verification."},
    )
    assert r.status_code == 200, r.text
    assert r.json()["data"]["operationalStatus"] == "SUSPENDED"

    r = await client.post(f"/api/v1/back-office/pharmacies/{pharmacy_id}/reinstate", headers=bo_headers, json={})
    assert r.status_code == 200, r.text
    assert r.json()["data"]["operationalStatus"] == "ACTIVE"

    r = await client.post(
        f"/api/v1/back-office/pharmacies/{pharmacy_id}/hide",
        headers=bo_headers,
        json={"reasonCode": "OPERATIONAL_REVIEW"},
    )
    assert r.status_code == 200, r.text
    assert r.json()["data"]["marketplaceStatus"] == "HIDDEN"

    r = await client.post(f"/api/v1/back-office/pharmacies/{pharmacy_id}/publish", headers=bo_headers)
    assert r.status_code == 200, r.text
    assert r.json()["data"]["marketplaceStatus"] == "PUBLISHED"

    r = await client.post(
        f"/api/v1/back-office/pharmacies/{pharmacy_id}/branches/{branch_id}/suspend",
        headers=bo_headers,
        json={"reasonCode": "LICENCE_REVIEW", "comments": "Branch temporarily suspended."},
    )
    assert r.status_code == 200, r.text
    assert r.json()["data"]["status"] == "SUSPENDED"

    r = await client.get(
        "/api/v1/back-office/pharmacy-listings", headers=bo_headers, params={"pharmacyId": str(pharmacy_id)}
    )
    assert r.status_code == 200, r.text
    assert any(listing["id"] == listing_id for listing in r.json()["data"]["content"])

    r = await client.get(f"/api/v1/back-office/pharmacy-listings/{listing_id}", headers=bo_headers)
    assert r.status_code == 200, r.text
    assert r.json()["data"]["id"] == listing_id

    r = await client.post(
        f"/api/v1/back-office/pharmacy-listings/{listing_id}/reject",
        headers=bo_headers,
        json={"comments": "Missing documentation."},
    )
    assert r.status_code == 200, r.text
    assert r.json()["data"]["moderationStatus"] == "REJECTED"

    r = await client.post(
        f"/api/v1/back-office/pharmacy-listings/{listing_id}/approve",
        headers=bo_headers,
        json={"comments": "Looks good."},
    )
    assert r.status_code == 200, r.text
    assert r.json()["data"]["moderationStatus"] == "APPROVED"

    # Self-service permissions must not grant back-office access.
    r = await client.get("/api/v1/back-office/pharmacies", headers=owner_headers)
    assert r.status_code == 403, r.text


async def test_branch_creation_is_idempotent(client, session_factory):
    user_id = await make_user_with_role(session_factory, "PHARMACY_ADMIN")
    await _bootstrap_pharmacy(session_factory, user_id)
    token = await token_for(user_id, ["PHARMACY_ADMIN"], PHARMACY_PERMISSIONS, mfa_verified=True)
    headers = auth_header(token) | {"Idempotency-Key": str(uuid.uuid4())}
    payload = {"branchCode": "IDEMP-1", "name": "Idempotent Branch", "countryCode": "MZ", "timezone": "Africa/Maputo"}

    r1 = await client.post("/api/v1/pharmacies/me/branches", headers=headers, json=payload)
    assert r1.status_code == 200, r1.text
    branch_id = r1.json()["data"]["id"]

    # Replaying the same key with the same body returns the cached response
    # rather than creating a second branch.
    r2 = await client.post("/api/v1/pharmacies/me/branches", headers=headers, json=payload)
    assert r2.status_code == 200, r2.text
    assert r2.json()["data"]["id"] == branch_id

    # Reusing the key with a different body is a conflict, not a silent
    # second write.
    r3 = await client.post(
        "/api/v1/pharmacies/me/branches",
        headers=headers,
        json={**payload, "branchCode": "IDEMP-2"},
    )
    assert r3.status_code == 409, r3.text
    assert r3.json()["error"]["code"] == "IDEMPOTENCY_KEY_REUSED"


PHARMACY_SECTION_PAYLOADS = {
    "INSTITUTION_INFORMATION": {
        "legalName": "Farmacia Central, Lda.",
        "tradingName": "Farmacia Central",
        "countryCode": "MZ",
        "registrationNumber": "REG-PHARM-0001",
        "address": "Avenida Julius Nyerere 500, Maputo",
    },
    "OWNERSHIP": {"owners": [{"name": "Joana Machel", "sharePercentage": 100}]},
    "BRANCH_INFORMATION": {"branches": [{"name": "Farmacia Central Maputo", "city": "Maputo"}]},
    "BANKING_DETAILS": {
        "bankName": "Banco Exemplo",
        "accountNumber": "1234567890",
        "accountHolderName": "Farmacia Central, Lda.",
    },
    "REGULATORY_LICENCES": {"licenceNumber": "LIC-PHARM-0001", "issuingAuthority": "Ministerio da Saude"},
    "DECLARATIONS": {"informationAccuracyConfirmed": True, "codeOfConductAccepted": True},
}

PHARMACY_MANDATORY_DOCUMENTS = [
    "CERTIFICATE_OF_INCORPORATION",
    "PHARMACY_OPERATING_LICENCE",
    "PHARMACY_REGULATORY_CERTIFICATE",
    "RESPONSIBLE_PHARMACIST_CERTIFICATE",
    "TAX_REGISTRATION_CERTIFICATE",
    "PROOF_OF_ADDRESS",
    "DIRECTOR_IDENTIFICATION",
    "AUTHORISED_REPRESENTATIVE_DOCUMENT",
    "BANK_ACCOUNT_PROOF",
]


async def _pharmacy_application_pending_approval(client, session_factory):
    applicant_id = await make_user_with_role(session_factory, "PATIENT")
    applicant_token = await token_for(applicant_id, ["PATIENT"], ONBOARDING_APPLICANT_PERMISSIONS)
    applicant_headers = auth_header(applicant_token)

    r = await client.post(
        "/api/v1/onboarding/me/application", json={"applicantType": "PHARMACY"}, headers=applicant_headers
    )
    assert r.status_code == 200, r.text
    application_id = r.json()["data"]["id"]

    for section, payload in PHARMACY_SECTION_PAYLOADS.items():
        r = await client.put(
            f"/api/v1/onboarding/me/application/sections/{section}", json=payload, headers=applicant_headers
        )
        assert r.status_code == 200, r.text

    for document_type in PHARMACY_MANDATORY_DOCUMENTS:
        r = await client.post(
            "/api/v1/onboarding/me/application/documents/upload-request",
            json={
                "documentType": document_type,
                "fileName": f"{document_type}.pdf",
                "mimeType": "application/pdf",
                "fileSize": 1000,
            },
            headers=applicant_headers,
        )
        assert r.status_code == 200, r.text
        application_document_id = r.json()["data"]["applicationDocumentId"]
        r2 = await client.post(
            f"/api/v1/onboarding/me/application/documents/{application_document_id}/confirm",
            json={
                "checksum": "abc123",
                "documentNumber": "DOC-1",
                "issuingAuthority": "Authority",
                "issuingCountry": "MZ",
                "issueDate": "2020-01-01",
                "expiryDate": "2030-01-01",
            },
            headers=applicant_headers,
        )
        assert r2.status_code == 200, r2.text

    r = await client.post(
        "/api/v1/onboarding/me/application/submit",
        json={
            "declarationAccepted": True,
            "informationAccuracyConfirmed": True,
            "verificationConsentAccepted": True,
            "submissionVersion": 1,
        },
        headers=applicant_headers,
    )
    assert r.status_code == 200, r.text

    reviewer_id = await make_user_with_role(session_factory, "BACK_OFFICE_REVIEWER")
    reviewer_token = await token_for(reviewer_id, ["BACK_OFFICE_REVIEWER"], ONBOARDING_REVIEWER_PERMISSIONS)
    reviewer_headers = auth_header(reviewer_token)

    approver_id = await make_user_with_role(session_factory, "BACK_OFFICE_APPROVER")
    approver_token = await token_for(approver_id, ["BACK_OFFICE_APPROVER"], ONBOARDING_APPROVER_PERMISSIONS)
    approver_headers = auth_header(approver_token)

    await client.post(f"/api/v1/back-office/onboarding/applications/{application_id}/claim", headers=reviewer_headers)
    r = await client.post(
        f"/api/v1/back-office/onboarding/applications/{application_id}/reviews/start",
        json={"reviewType": "INITIAL_REVIEW"},
        headers=reviewer_headers,
    )
    review_id = r.json()["data"]["reviewId"]

    checklist = await client.get(
        f"/api/v1/back-office/onboarding/applications/{application_id}/reviews/{review_id}", headers=reviewer_headers
    )
    for item in checklist.json()["data"]["checklistItems"]:
        await client.patch(
            f"/api/v1/back-office/onboarding/applications/{application_id}/reviews/{review_id}/checklist-items/{item['id']}",
            json={"result": "PASS"},
            headers=reviewer_headers,
        )

    docs = await client.get("/api/v1/onboarding/me/application/documents", headers=applicant_headers)
    for doc in docs.json()["data"]:
        await client.post(
            f"/api/v1/back-office/onboarding/applications/{application_id}/documents/{doc['id']}/review",
            json={"decision": "ACCEPTED"},
            headers=reviewer_headers,
        )

    await client.post(
        f"/api/v1/back-office/onboarding/applications/{application_id}/reviews/{review_id}/complete",
        json={"recommendation": "APPROVE"},
        headers=reviewer_headers,
    )

    return application_id, applicant_id, approver_headers


async def test_onboarding_approval_creates_and_activates_pharmacy(client, session_factory):
    """End-to-end proof of the Onboarding -> Pharmacies integration: a real
    PHARMACY application approved through the actual back-office decision
    API must produce a real, active `Pharmacy` row via the transactional
    outbox — not the `app.shared.institution.port` mock that HOSPITAL/
    CLINIC applications still use.
    """
    from sqlalchemy import select

    from app.modules.identity.domain.models import Role, UserRole
    from app.modules.pharmacies.domain.models import Pharmacy

    application_id, applicant_id, approver_headers = await _pharmacy_application_pending_approval(
        client, session_factory
    )

    r = await client.post(
        f"/api/v1/back-office/onboarding/applications/{application_id}/approve", json={}, headers=approver_headers
    )
    assert r.status_code == 200, r.text
    assert r.json()["data"]["status"] == "APPROVED"

    from app.modules.onboarding.application.outbox_dispatcher import dispatch_once

    for _ in range(10):
        if await dispatch_once() == 0:
            break

    async with session_factory() as session:
        pharmacy = (
            await session.execute(
                select(Pharmacy).where(Pharmacy.onboarding_application_id == uuid.UUID(application_id))
            )
        ).scalar_one()
        assert pharmacy.legal_name == "Farmacia Central, Lda."
        assert pharmacy.trading_name == "Farmacia Central"
        assert pharmacy.country_code == "MZ"
        assert pharmacy.registration_number == "REG-PHARM-0001"
        assert pharmacy.licence_number == "LIC-PHARM-0001"
        assert pharmacy.operational_status == "ACTIVE"
        assert pharmacy.verification_status == "VERIFIED"

        roles = (
            (
                await session.execute(
                    select(Role.code)
                    .join(UserRole, UserRole.role_id == Role.id)
                    .where(UserRole.user_id == applicant_id, UserRole.active.is_(True))
                )
            )
            .scalars()
            .all()
        )
        assert "PHARMACY_ADMIN" in roles


async def test_public_marketplace_search_is_rate_limited(client):
    # Policy is 60 requests/minute per client host (app.core.rate_limit).
    # The test client's identity is constant across requests, so the 61st
    # call in the same window must be rejected.
    for _ in range(60):
        r = await client.get("/api/v1/public/marketplace/medicines")
        assert r.status_code == 200, r.text

    r = await client.get("/api/v1/public/marketplace/medicines")
    assert r.status_code == 429, r.text
    assert r.json()["error"]["code"] == "RATE_LIMITED"


async def test_inventory_adjustment_rejects_negative_balance(client, session_factory):
    user_id = await make_user_with_role(session_factory, "PHARMACY_ADMIN")
    await _bootstrap_pharmacy(session_factory, user_id)
    token = await token_for(user_id, ["PHARMACY_ADMIN"], PHARMACY_PERMISSIONS, mfa_verified=True)
    headers = auth_header(token)

    r = await client.post(
        "/api/v1/pharmacies/me/branches",
        headers=headers,
        json={"branchCode": "B1", "name": "Branch 1", "countryCode": "MZ", "timezone": "Africa/Maputo"},
    )
    branch_id = r.json()["data"]["id"]

    r = await client.post(
        f"/api/v1/pharmacies/me/branches/{branch_id}/listings",
        headers=headers,
        json={
            "medicationCatalogueItemId": PARACETAMOL_ID,
            "sellerSku": "SKU-1",
            "saleUnitCode": "PACK",
            "unitsPerSaleUnit": 10,
        },
    )
    listing_id = r.json()["data"]["id"]

    r = await client.post(
        f"/api/v1/pharmacies/me/branches/{branch_id}/inventory/adjustments",
        headers=headers,
        # `version_id_col` starts the counter at 1 on INSERT (SQLAlchemy's
        # built-in simple version generator, not the column's Python-side
        # `default=0` — that default only ever applies if you set an
        # explicit value yourself), so a freshly created balance is
        # already at version 1, not 0.
        json={
            "listingId": listing_id,
            "adjustmentType": "ADJUSTMENT_OUT",
            "quantity": 5,
            "reasonCode": "DAMAGED_STOCK",
            "expectedBalanceVersion": 1,
        },
    )
    assert r.status_code == 422, r.text
    assert r.json()["error"]["code"] == "PHARMACY_INVENTORY_NEGATIVE_BALANCE"


async def test_back_office_listing_search_filters_by_classification_and_recall(client, session_factory):
    """Closes handoff gap 6: `classification`/`recalled` were the two spec
    16.5 filters `search_back_office` never implemented.

    `recalled_at` is set directly through the session because sections
    16.7-16.10 (recall response) still have no route layer — the filter is
    what this test is about, not how a listing comes to be recalled.
    """
    from app.modules.pharmacies.domain.models import PharmacyListing

    owner_id = await make_user_with_role(session_factory, "PHARMACY_ADMIN")
    pharmacy_id = await _bootstrap_pharmacy(session_factory, owner_id)
    owner_headers = auth_header(await token_for(owner_id, ["PHARMACY_ADMIN"], PHARMACY_PERMISSIONS, mfa_verified=True))

    bo_user_id = await make_user_with_role(session_factory, "BACK_OFFICE_APPROVER")
    bo_headers = auth_header(
        await token_for(bo_user_id, ["BACK_OFFICE_APPROVER"], BACK_OFFICE_PERMISSIONS, mfa_verified=True)
    )

    r = await client.post(
        "/api/v1/pharmacies/me/branches",
        headers=owner_headers,
        json={"branchCode": "FILT-1", "name": "Filter Branch", "countryCode": "MZ", "timezone": "Africa/Maputo"},
    )
    assert r.status_code == 200, r.text
    branch_id = r.json()["data"]["id"]

    listing_ids = {}
    for label, catalogue_item_id, sku in (
        ("otc", PARACETAMOL_ID, "FILT-OTC"),
        ("prescription_only", AMOXICILLIN_ID, "FILT-POM"),
    ):
        r = await client.post(
            f"/api/v1/pharmacies/me/branches/{branch_id}/listings",
            headers=owner_headers,
            json={
                "medicationCatalogueItemId": catalogue_item_id,
                "sellerSku": sku,
                "saleUnitCode": "PACK",
                "unitsPerSaleUnit": 10,
            },
        )
        assert r.status_code == 200, r.text
        listing_ids[label] = r.json()["data"]["id"]

    params = {"pharmacyId": str(pharmacy_id)}

    r = await client.get(
        "/api/v1/back-office/pharmacy-listings", headers=bo_headers, params=params | {"classification": "OTC"}
    )
    assert r.status_code == 200, r.text
    assert [listing["id"] for listing in r.json()["data"]["content"]] == [listing_ids["otc"]]

    r = await client.get(
        "/api/v1/back-office/pharmacy-listings",
        headers=bo_headers,
        params=params | {"classification": "PRESCRIPTION_ONLY"},
    )
    assert r.status_code == 200, r.text
    assert [listing["id"] for listing in r.json()["data"]["content"]] == [listing_ids["prescription_only"]]

    async with session_factory() as session:
        listing = await session.get(PharmacyListing, uuid.UUID(listing_ids["otc"]))
        listing.recalled_at = datetime.datetime.now(datetime.UTC)
        await session.commit()

    r = await client.get(
        "/api/v1/back-office/pharmacy-listings", headers=bo_headers, params=params | {"recalled": "true"}
    )
    assert r.status_code == 200, r.text
    assert [listing["id"] for listing in r.json()["data"]["content"]] == [listing_ids["otc"]]

    r = await client.get(
        "/api/v1/back-office/pharmacy-listings", headers=bo_headers, params=params | {"recalled": "false"}
    )
    assert r.status_code == 200, r.text
    assert [listing["id"] for listing in r.json()["data"]["content"]] == [listing_ids["prescription_only"]]

    # Both filters together, and the unfiltered search still returns both.
    r = await client.get(
        "/api/v1/back-office/pharmacy-listings",
        headers=bo_headers,
        params=params | {"classification": "OTC", "recalled": "false"},
    )
    assert r.status_code == 200, r.text
    assert r.json()["data"]["content"] == []

    r = await client.get("/api/v1/back-office/pharmacy-listings", headers=bo_headers, params=params)
    assert {listing["id"] for listing in r.json()["data"]["content"]} == set(listing_ids.values())
