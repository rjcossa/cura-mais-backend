"""Fulfilment history and fulfilment-status restoration (handoff §7.8's
recompute note, §7.10 patient fulfilment history, §7.11 dispensation reads).

Two things are covered here that no earlier test could see:

1. Unblocking a *partially dispensed* prescription — both from back office
   and by lifting a medication recall — used to reset it to
   `NOT_DISPENSED`, silently contradicting balances that still recorded the
   dispensation. Every pre-existing unblock test blocked a prescription that
   had never been dispensed, where the wrong answer and the right answer
   coincide.
2. The fulfilment-history endpoints themselves, which are the first read
   path onto `prescription_dispensations`.
"""

from __future__ import annotations

import datetime
import uuid

from app.modules.prescriptions.application.fulfilment_status import derive_fulfilment_status
from tests.conftest import auth_header, make_user_with_role, token_for
from tests.test_prescriptions_lifecycle import (
    AMOXICILLIN_ID,
    PHARMACY_PERMISSIONS,
    _create_issued_prescription,
    _register_pharmacy,
)

BACKOFFICE_PERMISSIONS = [
    "PRESCRIPTION_SEARCH",
    "PRESCRIPTION_READ_RESTRICTED",
    "PRESCRIPTION_DISPENSING_BLOCK",
    "PRESCRIPTION_DISPENSING_UNBLOCK",
    "PRESCRIPTION_MEDICATION_RECALL_MANAGE",
]


class _Balance:
    """Structural stand-in for `PrescriptionItemBalance`'s base counters —
    `derive_fulfilment_status` takes a Protocol precisely so it can be
    exercised without a session."""

    def __init__(self, authorised: float, claimed: float, dispensed: float) -> None:
        self.authorised_quantity = authorised
        self.active_claimed_quantity = claimed
        self.net_dispensed_quantity = dispensed


async def _backoffice_headers(session_factory) -> dict:
    user_id = await make_user_with_role(session_factory, "BACK_OFFICE_APPROVER")
    token = await token_for(user_id, ["BACK_OFFICE_APPROVER"], BACKOFFICE_PERMISSIONS, mfa_verified=True)
    return auth_header(token)


async def _dispense(client, session_factory, result, *, quantity: float, pharmacy_id=None, branch_id=None) -> dict:
    """Runs grant -> verify -> review -> approve -> claim -> dispense for
    `quantity` units of the prescription's single item."""
    prescription_id = result["prescription_id"]
    pharmacy_id = pharmacy_id or uuid.uuid4()
    branch_id = branch_id or uuid.uuid4()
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
    assert r.status_code == 200, r.text
    review_id = r.json()["data"]["id"]
    r = await client.post(
        f"/api/v1/pharmacy/prescriptions/{prescription_id}/reviews/{review_id}/approve",
        json={"pharmacistAttestation": True},
        headers=pharmacist_headers,
    )
    assert r.status_code == 200, r.text

    r = await client.post(
        f"/api/v1/pharmacy/prescriptions/{prescription_id}/dispense-claims",
        json={
            "reviewId": review_id,
            "pharmacyId": str(pharmacy_id),
            "pharmacyBranchId": str(branch_id),
            "items": [{"prescriptionItemId": item_id, "quantity": quantity, "quantityUnitCode": "CAPSULE"}],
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
                    "quantity": quantity,
                    "quantityUnitCode": "CAPSULE",
                }
            ],
        },
        headers=pharmacist_headers,
    )
    assert r.status_code == 200, r.text
    return {
        "pharmacy_id": pharmacy_id,
        "branch_id": branch_id,
        "pharmacist_headers": pharmacist_headers,
        "item_id": item_id,
        "dispensation_id": r.json()["data"]["id"],
        "grant_id": grant["id"],
    }


# --- The pure derivation -----------------------------------------------------


def test_derive_fulfilment_status_covers_every_outcome():
    assert derive_fulfilment_status([]) == "NOT_DISPENSED"
    assert derive_fulfilment_status([_Balance(14, 0, 0)]) == "NOT_DISPENSED"
    assert derive_fulfilment_status([_Balance(14, 0, 5)]) == "PARTIALLY_DISPENSED"
    assert derive_fulfilment_status([_Balance(14, 0, 14)]) == "FULLY_DISPENSED"
    # An open claim is not a dispensation: nothing has left the shelf, so a
    # fully-claimed-but-undispensed prescription is still NOT_DISPENSED.
    assert derive_fulfilment_status([_Balance(14, 14, 0)]) == "NOT_DISPENSED"
    # Exhausted only counts when every item is: one untouched item keeps the
    # whole prescription partial.
    assert derive_fulfilment_status([_Balance(14, 0, 14), _Balance(10, 0, 0)]) == "PARTIALLY_DISPENSED"
    # A missing balance row means nothing was ever claimed against that item.
    assert derive_fulfilment_status([_Balance(14, 0, 14), None]) == "PARTIALLY_DISPENSED"


# --- Unblocking restores the true status ------------------------------------


async def test_unblock_restores_partially_dispensed_not_not_dispensed(client, session_factory):
    result = await _create_issued_prescription(client, session_factory, authorised_quantity=14)
    prescription_id = result["prescription_id"]
    prescriber_headers = auth_header(result["prescriber_token"])
    backoffice_headers = await _backoffice_headers(session_factory)

    await _dispense(client, session_factory, result, quantity=5)

    r = await client.get(f"/api/v1/prescriptions/{prescription_id}", headers=prescriber_headers)
    assert r.json()["data"]["fulfilmentStatus"] == "PARTIALLY_DISPENSED"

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
    assert r.json()["data"]["fulfilmentStatus"] == "PARTIALLY_DISPENSED", (
        "unblocking must restore what the balances say, not erase the dispensing history"
    )


async def test_unblock_of_never_dispensed_prescription_still_returns_not_dispensed(client, session_factory):
    result = await _create_issued_prescription(client, session_factory)
    prescription_id = result["prescription_id"]
    backoffice_headers = await _backoffice_headers(session_factory)

    await client.post(
        f"/api/v1/back-office/prescriptions/{prescription_id}/block-dispensing",
        json={"reasonCode": "SUSPECTED_FRAUD"},
        headers=backoffice_headers,
    )
    r = await client.post(
        f"/api/v1/back-office/prescriptions/{prescription_id}/unblock-dispensing",
        json={"reasonCode": "INVESTIGATION_CLOSED"},
        headers=backoffice_headers,
    )
    assert r.status_code == 200, r.text
    assert r.json()["data"]["fulfilmentStatus"] == "NOT_DISPENSED"


async def test_recall_lift_restores_partially_dispensed_status(client, session_factory):
    result = await _create_issued_prescription(client, session_factory, authorised_quantity=14)
    prescription_id = result["prescription_id"]
    prescriber_headers = auth_header(result["prescriber_token"])
    backoffice_headers = await _backoffice_headers(session_factory)

    await _dispense(client, session_factory, result, quantity=5)

    # The catalogue mock is a process-global singleton with no per-test
    # reset: leaving Amoxicillin recalled would break every later test that
    # adds it to a draft. Same `finally` discipline as
    # `test_medication_recall_blocks_and_lift_unblocks_only_recalled`.
    try:
        r = await client.post(
            f"/api/v1/back-office/prescriptions/medication-recalls/{AMOXICILLIN_ID}/apply",
            json={"reasonCode": "MANUFACTURER_DEFECT", "comments": "Batch contamination reported."},
            headers=backoffice_headers,
        )
        assert r.status_code == 200, r.text
        assert prescription_id in r.json()["data"]["affectedPrescriptionIds"]
    finally:
        r = await client.post(
            f"/api/v1/back-office/prescriptions/medication-recalls/{AMOXICILLIN_ID}/lift",
            json={"comments": "Recall lifted after investigation."},
            headers=backoffice_headers,
        )
        assert r.status_code == 200, r.text

    r = await client.get(f"/api/v1/prescriptions/{prescription_id}", headers=prescriber_headers)
    assert r.json()["data"]["fulfilmentStatus"] == "PARTIALLY_DISPENSED", (
        "a recall blocks further dispensing; lifting it must not undo what was already dispensed"
    )


# --- Patient fulfilment history (spec 12.8) ---------------------------------


async def test_patient_fulfilment_history_reports_dispensations_and_remaining(client, session_factory):
    result = await _create_issued_prescription(client, session_factory, authorised_quantity=14)
    prescription_id = result["prescription_id"]
    dispensed = await _dispense(client, session_factory, result, quantity=5)

    r = await client.get(
        f"/api/v1/patients/me/prescriptions/{prescription_id}/fulfilments",
        headers=auth_header(result["patient_token"]),
    )
    assert r.status_code == 200, r.text
    data = r.json()["data"]

    assert data["fulfilmentStatus"] == "PARTIALLY_DISPENSED"
    item = data["items"][0]
    assert item["authorisedQuantity"] == 14
    assert item["dispensedQuantity"] == 5
    assert item["remainingQuantity"] == 9
    assert item["claimedQuantity"] == 0

    assert len(data["dispensations"]) == 1
    dispensation = data["dispensations"][0]
    assert dispensation["id"] == dispensed["dispensation_id"]
    assert dispensation["pharmacyId"] == str(dispensed["pharmacy_id"])
    assert dispensation["items"][0]["dispensedQuantity"] == 5
    assert dispensation["items"][0]["reversedQuantity"] == 0
    assert dispensation["items"][0]["netQuantity"] == 5


async def test_patient_fulfilment_history_reflects_a_reversal(client, session_factory):
    from sqlalchemy import select

    from app.modules.prescriptions.domain.models import PrescriptionDispensationItem

    result = await _create_issued_prescription(client, session_factory, authorised_quantity=14)
    prescription_id = result["prescription_id"]
    dispensed = await _dispense(client, session_factory, result, quantity=6)

    async with session_factory() as session:
        stmt = select(PrescriptionDispensationItem).where(
            PrescriptionDispensationItem.dispensation_id == uuid.UUID(dispensed["dispensation_id"])
        )
        dispensation_item_id = (await session.execute(stmt)).scalar_one().id

    r = await client.post(
        f"/api/v1/pharmacy/prescriptions/{prescription_id}/dispensations/{dispensed['dispensation_id']}/reverse",
        json={
            "reasonCode": "DISPENSING_ENTRY_ERROR",
            "comments": "Wrong quantity entered.",
            "items": [{"dispensationItemId": str(dispensation_item_id), "reversalQuantity": 2}],
        },
        headers=dispensed["pharmacist_headers"],
    )
    assert r.status_code == 200, r.text

    r = await client.get(
        f"/api/v1/patients/me/prescriptions/{prescription_id}/fulfilments",
        headers=auth_header(result["patient_token"]),
    )
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    assert data["items"][0]["dispensedQuantity"] == 4
    assert data["items"][0]["remainingQuantity"] == 10
    line = data["dispensations"][0]["items"][0]
    assert line["dispensedQuantity"] == 6
    assert line["reversedQuantity"] == 2
    assert line["netQuantity"] == 4


async def test_patient_cannot_read_another_patients_fulfilment_history(client, session_factory):
    result = await _create_issued_prescription(client, session_factory)
    other_result = await _create_issued_prescription(client, session_factory)

    r = await client.get(
        f"/api/v1/patients/me/prescriptions/{result['prescription_id']}/fulfilments",
        headers=auth_header(other_result["patient_token"]),
    )
    assert r.status_code == 404, r.text
    assert r.json()["error"]["code"] == "PRESCRIPTION_NOT_FOUND"


# --- Pharmacy and back-office reads (§7.11) ---------------------------------


async def test_pharmacy_fulfilment_history_is_scoped_to_its_own_dispensations(client, session_factory):
    # Two fills, because two pharmacies each consume one.
    result = await _create_issued_prescription(client, session_factory, authorised_quantity=14, authorised_fills=2)
    prescription_id = result["prescription_id"]

    first = await _dispense(client, session_factory, result, quantity=5)
    second = await _dispense(client, session_factory, result, quantity=4)

    r = await client.get(
        f"/api/v1/pharmacy/prescriptions/{prescription_id}/fulfilments?pharmacyId={first['pharmacy_id']}",
        headers=first["pharmacist_headers"],
    )
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    assert [d["id"] for d in data["dispensations"]] == [first["dispensation_id"]]
    # The balance summary is deliberately *not* scoped: the remaining
    # quantity is the prescription's, and a pharmacist about to dispense
    # needs the true remainder (14 - 5 - 4).
    assert data["items"][0]["remainingQuantity"] == 5

    r = await client.get(
        f"/api/v1/pharmacy/prescriptions/{prescription_id}/fulfilments?pharmacyId={second['pharmacy_id']}",
        headers=second["pharmacist_headers"],
    )
    assert r.status_code == 200, r.text
    assert [d["id"] for d in r.json()["data"]["dispensations"]] == [second["dispensation_id"]]


async def test_pharmacy_without_access_grant_gets_not_found(client, session_factory):
    result = await _create_issued_prescription(client, session_factory)
    dispensed = await _dispense(client, session_factory, result, quantity=3)

    stranger_pharmacy_id = uuid.uuid4()
    stranger_branch_id = uuid.uuid4()
    stranger_id = await make_user_with_role(session_factory, "PHARMACY_ADMIN")
    await _register_pharmacy(session_factory, stranger_pharmacy_id, stranger_branch_id, stranger_id)
    stranger_headers = auth_header(
        await token_for(stranger_id, ["PHARMACY_ADMIN"], PHARMACY_PERMISSIONS, mfa_verified=True)
    )

    r = await client.get(
        f"/api/v1/pharmacy/prescriptions/{result['prescription_id']}/fulfilments?pharmacyId={stranger_pharmacy_id}",
        headers=stranger_headers,
    )
    assert r.status_code == 404, r.text
    assert r.json()["error"]["code"] == "PRESCRIPTION_NOT_FOUND"

    # `pharmacyId` is caller-supplied, so naming a pharmacy that *does* hold
    # a grant must not let an outsider borrow its access.
    r = await client.get(
        f"/api/v1/pharmacy/prescriptions/{result['prescription_id']}/fulfilments?pharmacyId={dispensed['pharmacy_id']}",
        headers=stranger_headers,
    )
    assert r.status_code == 404, r.text
    assert r.json()["error"]["code"] == "PRESCRIPTION_NOT_FOUND"


async def test_backoffice_fulfilment_history_spans_every_pharmacy(client, session_factory):
    result = await _create_issued_prescription(client, session_factory, authorised_quantity=14, authorised_fills=2)
    prescription_id = result["prescription_id"]
    first = await _dispense(client, session_factory, result, quantity=5)
    second = await _dispense(client, session_factory, result, quantity=4)

    r = await client.get(
        f"/api/v1/back-office/prescriptions/{prescription_id}/fulfilments",
        headers=await _backoffice_headers(session_factory),
    )
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    assert {d["id"] for d in data["dispensations"]} == {first["dispensation_id"], second["dispensation_id"]}
    assert data["fulfilmentStatus"] == "PARTIALLY_DISPENSED"
