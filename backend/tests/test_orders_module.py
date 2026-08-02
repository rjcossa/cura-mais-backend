"""Integration tests for the Orders module (core order model, checkout
creation/submission, read APIs, OTC payment, required actions,
cancellation with refund, collection fulfilment, and the scheduled-task
loop), against real PostgreSQL per this repo's established testing
convention.

No self-service "create pharmacy/branch/listing" API is being reused here
(deliberately out of scope) so, like
`tests/test_pharmacies_module.py`'s own `_bootstrap_pharmacy` helper,
pharmacy/branch/listing/price rows are created directly against
Pharmacies' real tables.
"""

from __future__ import annotations

import datetime
import uuid
from decimal import Decimal

from tests.conftest import auth_header, make_user_with_role, token_for

ORDER_CUSTOMER_PERMISSIONS = [
    "ORDER_CHECKOUT_CREATE_SELF",
    "ORDER_CHECKOUT_READ_SELF",
    "ORDER_CHECKOUT_UPDATE_SELF",
    "ORDER_CREATE_SELF",
    "ORDER_READ_SELF",
    "ORDER_ACTION_RESOLVE_SELF",
    "ORDER_PAYMENT_INITIATE_SELF",
    "ORDER_CANCEL_SELF",
    "ORDER_RETURN_REQUEST_SELF",
    "ORDER_DISPUTE_CREATE_SELF",
]
ORDER_SELLER_PERMISSIONS = [
    "SELLER_ORDER_SEARCH",
    "SELLER_ORDER_READ",
    "SELLER_ORDER_ACCEPT",
    "SELLER_ORDER_REJECT",
    "SELLER_ORDER_CHANGE_PROPOSE",
    "SELLER_ORDER_CANCELLATION_REQUEST",
    "SELLER_ORDER_RETURN_REVIEW",
    "SELLER_ORDER_TIMELINE_READ",
]
ORDER_BACKOFFICE_PERMISSIONS = [
    "ORDER_SEARCH",
    "ORDER_READ",
    "ORDER_TIMELINE_READ",
    "ORDER_SAGA_READ",
    "ORDER_AUDIT_READ",
]


async def _bootstrap_pharmacy_with_listing(
    session_factory,
    *,
    owner_user_id: uuid.UUID,
    currency: str = "MZN",
    unit_price: str = "50.00",
    prescription_classification: str = "OTC",
    maximum_quantity_per_order: int | None = None,
    branch_status: str = "ACTIVE",
    pharmacy_status: str = "ACTIVE",
    stock_on_hand: str | None = "100",
):
    from app.modules.pharmacies.domain.models import (
        Pharmacy,
        PharmacyBranch,
        PharmacyInventoryBalance,
        PharmacyListing,
        PharmacyListingPrice,
    )

    async with session_factory() as session:
        pharmacy = Pharmacy(
            onboarding_application_id=uuid.uuid4(),
            onboarding_approval_reference=f"APP-{uuid.uuid4()}",
            legal_name="Test Pharmacy Ltda",
            trading_name="Test Pharmacy",
            country_code="MZ",
            verification_status="VERIFIED",
            operational_status=pharmacy_status,
            marketplace_status="PUBLISHED",
            regulatory_snapshot={},
        )
        session.add(pharmacy)
        await session.flush()

        branch = PharmacyBranch(
            pharmacy_id=pharmacy.id,
            branch_code=f"MAIN-{uuid.uuid4().hex[:6]}",
            name="Main Branch",
            status=branch_status,
            marketplace_status="PUBLISHED",
            country_code="MZ",
            timezone="Africa/Maputo",
            collection_enabled=True,
            is_primary=True,
        )
        session.add(branch)
        await session.flush()

        listing = PharmacyListing(
            pharmacy_id=pharmacy.id,
            branch_id=branch.id,
            medication_catalogue_item_id=uuid.uuid4(),
            medication_catalogue_version=1,
            seller_sku=f"SKU-{uuid.uuid4().hex[:8]}",
            sale_unit_code="TABLET",
            units_per_sale_unit=1,
            prescription_classification=prescription_classification,
            status="ACTIVE",
            moderation_status="NOT_REQUIRED",
            publicly_visible=True,
            collection_enabled=True,
            maximum_quantity_per_order=maximum_quantity_per_order,
            catalogue_snapshot={"genericName": "Paracetamol", "brandName": "Panado"},
            created_by=owner_user_id,
        )
        session.add(listing)
        await session.flush()

        price = PharmacyListingPrice(
            listing_id=listing.id,
            amount=Decimal(unit_price),
            currency=currency,
            effective_from=datetime.datetime.now(datetime.UTC) - datetime.timedelta(minutes=1),
            is_current=True,
            reason_code="INITIAL",
            created_by=owner_user_id,
        )
        session.add(price)

        if stock_on_hand is not None:
            session.add(
                PharmacyInventoryBalance(
                    listing_id=listing.id,
                    pharmacy_id=pharmacy.id,
                    branch_id=branch.id,
                    quantity_unit_code="TABLET",
                    on_hand_quantity=Decimal(stock_on_hand),
                )
            )

        await session.commit()
        return pharmacy.id, branch.id, listing.id


async def _assign_pharmacy_staff(session_factory, *, pharmacy_id, user_id, role: str = "PHARMACY_ADMIN"):
    from app.modules.pharmacies.domain.models import PharmacyStaffAssignment

    async with session_factory() as session:
        session.add(
            PharmacyStaffAssignment(
                pharmacy_id=pharmacy_id,
                branch_id=None,
                user_id=user_id,
                assignment_role=role,
                status="ACTIVE",
                effective_from=datetime.date.today(),
                assigned_by=user_id,
            )
        )
        await session.commit()


async def _customer_headers(session_factory, *, email: str) -> tuple[uuid.UUID, dict]:
    user_id = await make_user_with_role(session_factory, "PATIENT", email=email)
    token = await token_for(user_id, roles=["PATIENT"], permissions=ORDER_CUSTOMER_PERMISSIONS)
    return user_id, auth_header(token)


def _checkout_request(listing_id: uuid.UUID, *, quantity: str = "2", currency: str = "MZN") -> dict:
    return {
        "countryCode": "MZ",
        "currency": currency,
        "checkoutMode": "BEST_EFFORT",
        "items": [{"listingId": str(listing_id), "quantity": quantity, "fulfilmentMode": "COLLECTION"}],
    }


async def test_create_and_submit_single_seller_otc_checkout(client, session_factory):
    customer_id, headers = await _customer_headers(session_factory, email="buyer1@example.com")
    _, branch_id, listing_id = await _bootstrap_pharmacy_with_listing(
        session_factory, owner_user_id=customer_id, unit_price="50.00"
    )

    create_resp = await client.post(
        "/api/v1/order-checkouts", json=_checkout_request(listing_id, quantity="3"), headers=headers
    )
    assert create_resp.status_code == 200, create_resp.text
    checkout = create_resp.json()["data"]
    assert checkout["status"] == "READY"
    assert Decimal(str(checkout["calculatedSubtotal"])) == Decimal("150.00")
    assert Decimal(str(checkout["calculatedTotal"])) == Decimal("150.00")
    assert checkout["items"][0]["status"] == "VALID"

    get_resp = await client.get(f"/api/v1/order-checkouts/{checkout['id']}", headers=headers)
    assert get_resp.status_code == 200
    assert get_resp.json()["data"]["version"] == checkout["version"]

    submit_resp = await client.post(
        f"/api/v1/order-checkouts/{checkout['id']}/submit",
        headers={**headers, "If-Match": f'"{checkout["version"]}"'},
    )
    assert submit_resp.status_code == 200, submit_resp.text
    order = submit_resp.json()["data"]
    assert order["orderNumber"].startswith("ORD-")
    assert len(order["sellerOrders"]) == 1
    seller_order = order["sellerOrders"][0]
    assert seller_order["commercialStatus"] == "AWAITING_PAYMENT"
    assert str(seller_order["branchId"]) == str(branch_id)
    assert Decimal(str(seller_order["totalAmount"])) == Decimal("150.00")
    assert len(seller_order["items"]) == 1
    assert seller_order["items"][0]["status"] == "APPROVED"
    # AWAITING_PAYMENT is a customer required action (spec 6.7 PAYMENT_REQUIRED).
    assert order["status"] == "ACTION_REQUIRED"

    order_detail = await client.get(f"/api/v1/orders/{order['orderId']}", headers=headers)
    assert order_detail.status_code == 200
    detail = order_detail.json()["data"]
    assert Decimal(str(detail["totals"]["total"])) == Decimal("150.00")
    assert detail["sellerOrders"][0]["commercialStatus"] == "AWAITING_PAYMENT"

    list_resp = await client.get("/api/v1/orders/me", headers=headers)
    assert list_resp.status_code == 200
    assert list_resp.json()["data"]["meta"]["total"] == 1


async def test_multi_seller_checkout_creates_one_order_two_seller_orders(client, session_factory):
    customer_id, headers = await _customer_headers(session_factory, email="buyer2@example.com")
    _, branch_a, listing_a = await _bootstrap_pharmacy_with_listing(
        session_factory, owner_user_id=customer_id, unit_price="20.00"
    )
    _, branch_b, listing_b = await _bootstrap_pharmacy_with_listing(
        session_factory, owner_user_id=customer_id, unit_price="30.00"
    )

    body = {
        "countryCode": "MZ",
        "currency": "MZN",
        "checkoutMode": "BEST_EFFORT",
        "items": [
            {"listingId": str(listing_a), "quantity": "1", "fulfilmentMode": "COLLECTION"},
            {"listingId": str(listing_b), "quantity": "2", "fulfilmentMode": "COLLECTION"},
        ],
    }
    create_resp = await client.post("/api/v1/order-checkouts", json=body, headers=headers)
    assert create_resp.status_code == 200, create_resp.text
    checkout = create_resp.json()["data"]
    assert Decimal(str(checkout["calculatedSubtotal"])) == Decimal("80.00")

    submit_resp = await client.post(f"/api/v1/order-checkouts/{checkout['id']}/submit", headers=headers)
    assert submit_resp.status_code == 200, submit_resp.text
    order = submit_resp.json()["data"]
    assert len(order["sellerOrders"]) == 2
    branch_ids = {so["branchId"] for so in order["sellerOrders"]}
    assert branch_ids == {str(branch_a), str(branch_b)}
    total = sum(Decimal(str(so["totalAmount"])) for so in order["sellerOrders"])
    assert total == Decimal("80.00")


async def test_prescription_required_item_is_flagged_and_excluded(client, session_factory):
    customer_id, headers = await _customer_headers(session_factory, email="buyer3@example.com")
    _, _, listing_id = await _bootstrap_pharmacy_with_listing(
        session_factory, owner_user_id=customer_id, prescription_classification="PRESCRIPTION_ONLY"
    )

    create_resp = await client.post("/api/v1/order-checkouts", json=_checkout_request(listing_id), headers=headers)
    assert create_resp.status_code == 200
    checkout = create_resp.json()["data"]
    assert checkout["status"] == "ACTION_REQUIRED"
    assert checkout["items"][0]["status"] == "ACTION_REQUIRED"
    assert Decimal(str(checkout["calculatedSubtotal"])) == Decimal("0")

    # Nothing sellable survives to placement -> the checkout is empty.
    submit_resp = await client.post(f"/api/v1/order-checkouts/{checkout['id']}/submit", headers=headers)
    assert submit_resp.status_code == 422
    assert submit_resp.json()["error"]["code"] == "ORDER_CHECKOUT_EMPTY"


async def test_quantity_over_maximum_is_invalid_not_silently_capped(client, session_factory):
    customer_id, headers = await _customer_headers(session_factory, email="buyer4@example.com")
    _, _, listing_id = await _bootstrap_pharmacy_with_listing(
        session_factory, owner_user_id=customer_id, maximum_quantity_per_order=1
    )

    create_resp = await client.post(
        "/api/v1/order-checkouts", json=_checkout_request(listing_id, quantity="5"), headers=headers
    )
    assert create_resp.status_code == 200
    checkout = create_resp.json()["data"]
    assert checkout["items"][0]["status"] == "INVALID"
    assert checkout["status"] == "ACTION_REQUIRED"


async def test_checkout_creation_is_idempotent(client, session_factory):
    customer_id, headers = await _customer_headers(session_factory, email="buyer5@example.com")
    _, _, listing_id = await _bootstrap_pharmacy_with_listing(session_factory, owner_user_id=customer_id)

    key = str(uuid.uuid4())
    body = _checkout_request(listing_id, quantity="1")
    first = await client.post("/api/v1/order-checkouts", json=body, headers={**headers, "Idempotency-Key": key})
    assert first.status_code == 200
    second = await client.post("/api/v1/order-checkouts", json=body, headers={**headers, "Idempotency-Key": key})
    assert second.status_code == 200
    assert first.json()["data"]["id"] == second.json()["data"]["id"]

    different_body = _checkout_request(listing_id, quantity="2")
    conflict = await client.post(
        "/api/v1/order-checkouts", json=different_body, headers={**headers, "Idempotency-Key": key}
    )
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "IDEMPOTENCY_KEY_REUSED"


async def test_customer_cannot_read_or_submit_another_customers_checkout(client, session_factory):
    owner_id, owner_headers = await _customer_headers(session_factory, email="owner@example.com")
    _, other_headers = await _customer_headers(session_factory, email="intruder@example.com")
    _, _, listing_id = await _bootstrap_pharmacy_with_listing(session_factory, owner_user_id=owner_id)

    create_resp = await client.post(
        "/api/v1/order-checkouts", json=_checkout_request(listing_id), headers=owner_headers
    )
    checkout_id = create_resp.json()["data"]["id"]

    read_as_intruder = await client.get(f"/api/v1/order-checkouts/{checkout_id}", headers=other_headers)
    assert read_as_intruder.status_code == 404
    assert read_as_intruder.json()["error"]["code"] == "ORDER_CHECKOUT_NOT_FOUND"

    submit_as_intruder = await client.post(f"/api/v1/order-checkouts/{checkout_id}/submit", headers=other_headers)
    assert submit_as_intruder.status_code == 404


async def test_customer_cannot_read_another_customers_order(client, session_factory):
    owner_id, owner_headers = await _customer_headers(session_factory, email="owner2@example.com")
    _, other_headers = await _customer_headers(session_factory, email="intruder2@example.com")
    _, _, listing_id = await _bootstrap_pharmacy_with_listing(session_factory, owner_user_id=owner_id)

    create_resp = await client.post(
        "/api/v1/order-checkouts", json=_checkout_request(listing_id), headers=owner_headers
    )
    checkout_id = create_resp.json()["data"]["id"]
    submit_resp = await client.post(f"/api/v1/order-checkouts/{checkout_id}/submit", headers=owner_headers)
    order_id = submit_resp.json()["data"]["orderId"]

    denied = await client.get(f"/api/v1/orders/{order_id}", headers=other_headers)
    assert denied.status_code == 404
    assert denied.json()["error"]["code"] == "ORDER_NOT_FOUND"


async def test_seller_can_read_own_seller_order_but_not_anothers(client, session_factory):
    customer_id, customer_headers = await _customer_headers(session_factory, email="buyer6@example.com")
    pharmacy_a, _, listing_a = await _bootstrap_pharmacy_with_listing(
        session_factory, owner_user_id=customer_id, unit_price="10.00"
    )
    pharmacy_b, _, _ = await _bootstrap_pharmacy_with_listing(
        session_factory, owner_user_id=customer_id, unit_price="10.00"
    )

    staff_a_id = await make_user_with_role(session_factory, "PHARMACY_ADMIN", email="staff-a@example.com")
    await _assign_pharmacy_staff(session_factory, pharmacy_id=pharmacy_a, user_id=staff_a_id)
    staff_a_token = await token_for(staff_a_id, roles=["PHARMACY_ADMIN"], permissions=ORDER_SELLER_PERMISSIONS)

    staff_b_id = await make_user_with_role(session_factory, "PHARMACY_ADMIN", email="staff-b@example.com")
    await _assign_pharmacy_staff(session_factory, pharmacy_id=pharmacy_b, user_id=staff_b_id)
    staff_b_token = await token_for(staff_b_id, roles=["PHARMACY_ADMIN"], permissions=ORDER_SELLER_PERMISSIONS)

    create_resp = await client.post(
        "/api/v1/order-checkouts", json=_checkout_request(listing_a, quantity="1"), headers=customer_headers
    )
    checkout_id = create_resp.json()["data"]["id"]
    submit_resp = await client.post(f"/api/v1/order-checkouts/{checkout_id}/submit", headers=customer_headers)
    seller_order_id = submit_resp.json()["data"]["sellerOrders"][0]["id"]

    ok = await client.get(f"/api/v1/seller-orders/{seller_order_id}", headers=auth_header(staff_a_token))
    assert ok.status_code == 200

    denied = await client.get(f"/api/v1/seller-orders/{seller_order_id}", headers=auth_header(staff_b_token))
    assert denied.status_code == 403
    assert denied.json()["error"]["code"] == "SELLER_ORDER_SCOPE_DENIED"

    search_resp = await client.get("/api/v1/seller-orders", headers=auth_header(staff_a_token))
    assert search_resp.status_code == 200
    assert search_resp.json()["data"]["meta"]["total"] == 1


async def test_back_office_can_search_and_read_any_order(client, session_factory):
    customer_id, customer_headers = await _customer_headers(session_factory, email="buyer7@example.com")
    _, _, listing_id = await _bootstrap_pharmacy_with_listing(session_factory, owner_user_id=customer_id)

    create_resp = await client.post(
        "/api/v1/order-checkouts", json=_checkout_request(listing_id), headers=customer_headers
    )
    checkout_id = create_resp.json()["data"]["id"]
    submit_resp = await client.post(f"/api/v1/order-checkouts/{checkout_id}/submit", headers=customer_headers)
    order = submit_resp.json()["data"]

    reviewer_id = await make_user_with_role(session_factory, "BACK_OFFICE_REVIEWER", email="reviewer@example.com")
    reviewer_token = await token_for(
        reviewer_id, roles=["BACK_OFFICE_REVIEWER"], permissions=ORDER_BACKOFFICE_PERMISSIONS
    )
    reviewer_headers = auth_header(reviewer_token)

    search_resp = await client.get("/api/v1/back-office/orders", headers=reviewer_headers)
    assert search_resp.status_code == 200
    assert search_resp.json()["data"]["meta"]["total"] == 1

    detail_resp = await client.get(f"/api/v1/back-office/orders/{order['orderId']}", headers=reviewer_headers)
    assert detail_resp.status_code == 200
    assert detail_resp.json()["data"]["orderNumber"] == order["orderNumber"]


async def test_seller_or_branch_no_longer_active_rejects_that_seller_order_at_submit(client, session_factory):
    customer_id, headers = await _customer_headers(session_factory, email="buyer8@example.com")
    _, branch_id, listing_id = await _bootstrap_pharmacy_with_listing(
        session_factory, owner_user_id=customer_id, unit_price="15.00"
    )

    create_resp = await client.post(
        "/api/v1/order-checkouts", json=_checkout_request(listing_id, quantity="1"), headers=headers
    )
    checkout_id = create_resp.json()["data"]["id"]

    # Branch is suspended after checkout creation but before submission —
    # a real race, not a hypothetical one.
    from sqlalchemy import select

    from app.modules.pharmacies.domain.models import PharmacyBranch

    async with session_factory() as session:
        branch = (await session.execute(select(PharmacyBranch).where(PharmacyBranch.id == branch_id))).scalar_one()
        branch.status = "SUSPENDED"
        await session.commit()

    submit_resp = await client.post(f"/api/v1/order-checkouts/{checkout_id}/submit", headers=headers)
    assert submit_resp.status_code == 200, submit_resp.text
    order = submit_resp.json()["data"]
    assert order["status"] == "CANCELLED"
    seller_order = order["sellerOrders"][0]
    assert seller_order["commercialStatus"] == "REJECTED"
    assert seller_order["items"][0]["status"] == "REJECTED"


async def test_full_otc_payment_flow_reaches_confirmed(client, session_factory):
    customer_id, headers = await _customer_headers(session_factory, email="payer1@example.com")
    _, _, listing_id = await _bootstrap_pharmacy_with_listing(
        session_factory, owner_user_id=customer_id, unit_price="25.00"
    )

    create_resp = await client.post(
        "/api/v1/order-checkouts", json=_checkout_request(listing_id, quantity="4"), headers=headers
    )
    checkout_id = create_resp.json()["data"]["id"]
    submit_resp = await client.post(f"/api/v1/order-checkouts/{checkout_id}/submit", headers=headers)
    order = submit_resp.json()["data"]
    seller_order = order["sellerOrders"][0]
    assert seller_order["commercialStatus"] == "AWAITING_PAYMENT"
    assert seller_order["inventoryStatus"] == "RESERVED"

    from sqlalchemy import select

    from app.modules.pharmacies.domain.models import PharmacyInventoryBalance

    async with session_factory() as session:
        balance = (
            await session.execute(
                select(PharmacyInventoryBalance).where(PharmacyInventoryBalance.listing_id == listing_id)
            )
        ).scalar_one()
        assert balance.reserved_quantity == Decimal("4")
        assert balance.available_quantity == Decimal("96")

    initiate_resp = await client.post(
        f"/api/v1/orders/{order['orderId']}/payments",
        json={"paymentMethodToken": "tok_test", "sellerOrderIds": [seller_order["id"]]},
        headers=headers,
    )
    assert initiate_resp.status_code == 200, initiate_resp.text
    assert initiate_resp.json()["data"]["sellerOrders"][0]["paymentStatus"] == "PENDING"

    admin_id = await make_user_with_role(session_factory, "BACK_OFFICE_APPROVER", email="admin1@example.com")
    admin_token = await token_for(admin_id, roles=["BACK_OFFICE_APPROVER"], permissions=["ORDER_CORRECT"])
    admin_headers = auth_header(admin_token)

    simulate_resp = await client.post(
        f"/api/v1/back-office/orders/{order['orderId']}/seller-orders/{seller_order['id']}/simulate-payment",
        json={
            "outcome": "COMPLETED",
            "paymentReference": f"PAY-{seller_order['id']}",
            "amount": "100.00",
            "currency": "MZN",
        },
        headers=admin_headers,
    )
    assert simulate_resp.status_code == 200, simulate_resp.text
    assert simulate_resp.json()["data"]["commercialStatus"] == "CONFIRMED"
    assert simulate_resp.json()["data"]["paymentStatus"] == "PAID"

    async with session_factory() as session:
        balance = (
            await session.execute(
                select(PharmacyInventoryBalance).where(PharmacyInventoryBalance.listing_id == listing_id)
            )
        ).scalar_one()
        assert balance.on_hand_quantity == Decimal("96")
        assert balance.reserved_quantity == Decimal("0")

    order_detail = await client.get(f"/api/v1/orders/{order['orderId']}", headers=headers)
    detail = order_detail.json()["data"]
    assert detail["status"] == "PROCESSING"
    assert Decimal(str(detail["totals"]["paid"])) == Decimal("100.00")

    # Duplicate simulate call (state-based idempotency, not event-id based
    # — same simplification `app.modules.appointments`'s own simulate
    # endpoint makes: a fresh event_id every call, protected by checking
    # the aggregate is already in its terminal state).
    replay_resp = await client.post(
        f"/api/v1/back-office/orders/{order['orderId']}/seller-orders/{seller_order['id']}/simulate-payment",
        json={
            "outcome": "COMPLETED",
            "paymentReference": f"PAY-{seller_order['id']}",
            "amount": "100.00",
            "currency": "MZN",
        },
        headers=admin_headers,
    )
    assert replay_resp.status_code == 200
    async with session_factory() as session:
        balance = (
            await session.execute(
                select(PharmacyInventoryBalance).where(PharmacyInventoryBalance.listing_id == listing_id)
            )
        ).scalar_one()
        assert balance.on_hand_quantity == Decimal("96")  # unchanged — not double-committed


async def test_payment_failure_releases_stock_and_cancels_seller_order(client, session_factory):
    customer_id, headers = await _customer_headers(session_factory, email="payer2@example.com")
    _, _, listing_id = await _bootstrap_pharmacy_with_listing(
        session_factory, owner_user_id=customer_id, unit_price="10.00"
    )

    create_resp = await client.post(
        "/api/v1/order-checkouts", json=_checkout_request(listing_id, quantity="2"), headers=headers
    )
    checkout_id = create_resp.json()["data"]["id"]
    submit_resp = await client.post(f"/api/v1/order-checkouts/{checkout_id}/submit", headers=headers)
    order = submit_resp.json()["data"]
    seller_order = order["sellerOrders"][0]

    await client.post(
        f"/api/v1/orders/{order['orderId']}/payments",
        json={"paymentMethodToken": "tok_test", "sellerOrderIds": [seller_order["id"]]},
        headers=headers,
    )

    admin_id = await make_user_with_role(session_factory, "BACK_OFFICE_APPROVER", email="admin2@example.com")
    admin_token = await token_for(admin_id, roles=["BACK_OFFICE_APPROVER"], permissions=["ORDER_CORRECT"])

    simulate_resp = await client.post(
        f"/api/v1/back-office/orders/{order['orderId']}/seller-orders/{seller_order['id']}/simulate-payment",
        json={"outcome": "FAILED", "paymentReference": f"PAY-{seller_order['id']}", "reason": "card_declined"},
        headers=auth_header(admin_token),
    )
    assert simulate_resp.status_code == 200, simulate_resp.text
    assert simulate_resp.json()["data"]["commercialStatus"] == "CANCELLED"
    assert simulate_resp.json()["data"]["paymentStatus"] == "FAILED"

    from sqlalchemy import select

    from app.modules.pharmacies.domain.models import PharmacyInventoryBalance

    async with session_factory() as session:
        balance = (
            await session.execute(
                select(PharmacyInventoryBalance).where(PharmacyInventoryBalance.listing_id == listing_id)
            )
        ).scalar_one()
        assert balance.reserved_quantity == Decimal("0")
        assert balance.available_quantity == Decimal("100")


async def test_insufficient_stock_rejects_seller_order_at_submit(client, session_factory):
    customer_id, headers = await _customer_headers(session_factory, email="buyer9@example.com")
    _, _, listing_id = await _bootstrap_pharmacy_with_listing(
        session_factory, owner_user_id=customer_id, unit_price="10.00", stock_on_hand="2"
    )

    create_resp = await client.post(
        "/api/v1/order-checkouts", json=_checkout_request(listing_id, quantity="5"), headers=headers
    )
    checkout_id = create_resp.json()["data"]["id"]
    submit_resp = await client.post(f"/api/v1/order-checkouts/{checkout_id}/submit", headers=headers)
    assert submit_resp.status_code == 200, submit_resp.text
    order = submit_resp.json()["data"]
    assert order["status"] == "CANCELLED"
    seller_order = order["sellerOrders"][0]
    assert seller_order["commercialStatus"] == "REJECTED"
    assert seller_order["inventoryStatus"] == "FAILED"


async def test_cannot_initiate_payment_for_rejected_seller_order(client, session_factory):
    customer_id, headers = await _customer_headers(session_factory, email="buyer10@example.com")
    _, _, listing_id = await _bootstrap_pharmacy_with_listing(
        session_factory, owner_user_id=customer_id, stock_on_hand="1"
    )

    create_resp = await client.post(
        "/api/v1/order-checkouts", json=_checkout_request(listing_id, quantity="5"), headers=headers
    )
    checkout_id = create_resp.json()["data"]["id"]
    submit_resp = await client.post(f"/api/v1/order-checkouts/{checkout_id}/submit", headers=headers)
    order = submit_resp.json()["data"]
    seller_order_id = order["sellerOrders"][0]["id"]

    pay_resp = await client.post(
        f"/api/v1/orders/{order['orderId']}/payments",
        json={"paymentMethodToken": "tok_test", "sellerOrderIds": [seller_order_id]},
        headers=headers,
    )
    assert pay_resp.status_code == 409
    assert pay_resp.json()["error"]["code"] == "ORDER_PAYMENT_REQUIRED"


def test_derive_parent_status_matches_spec_worked_example():
    from app.modules.orders.application.parent_status import derive_parent_status

    # Spec 8.2's own worked example.
    assert derive_parent_status(["CONFIRMED", "AWAITING_PRESCRIPTION", "REJECTED"]) == "PARTIALLY_CONFIRMED"
    assert derive_parent_status(["AWAITING_PAYMENT"]) == "ACTION_REQUIRED"
    assert derive_parent_status(["REJECTED", "CANCELLED"]) == "CANCELLED"
    assert derive_parent_status(["COMPLETED"]) == "FULFILLED"
    assert derive_parent_status(["COMPLETED", "REJECTED"]) == "PARTIALLY_FULFILLED"
    assert derive_parent_status(["ON_HOLD", "CONFIRMED"]) == "ON_HOLD"


# --- required actions, cancellation, and fulfilment --------------------------


async def _place_order(client, headers, listing_id, *, quantity: str = "2") -> dict:
    """Creates and submits a checkout, returning the placement response."""
    create_resp = await client.post(
        "/api/v1/order-checkouts", json=_checkout_request(listing_id, quantity=quantity), headers=headers
    )
    assert create_resp.status_code == 200, create_resp.text
    checkout_id = create_resp.json()["data"]["id"]
    submit_resp = await client.post(f"/api/v1/order-checkouts/{checkout_id}/submit", headers=headers)
    assert submit_resp.status_code == 200, submit_resp.text
    return submit_resp.json()["data"]


async def _pay_for(client, headers, session_factory, order, seller_order, *, amount: str, email: str) -> None:
    """Drives a seller order all the way to CONFIRMED/PAID."""
    initiate = await client.post(
        f"/api/v1/orders/{order['orderId']}/payments",
        json={"paymentMethodToken": "tok_test", "sellerOrderIds": [seller_order["id"]]},
        headers=headers,
    )
    assert initiate.status_code == 200, initiate.text

    admin_id = await make_user_with_role(session_factory, "BACK_OFFICE_APPROVER", email=email)
    admin_token = await token_for(admin_id, roles=["BACK_OFFICE_APPROVER"], permissions=["ORDER_CORRECT"])
    simulate = await client.post(
        f"/api/v1/back-office/orders/{order['orderId']}/seller-orders/{seller_order['id']}/simulate-payment",
        json={
            "outcome": "COMPLETED",
            "paymentReference": f"PAY-{seller_order['id']}",
            "amount": amount,
            "currency": "MZN",
        },
        headers=auth_header(admin_token),
    )
    assert simulate.status_code == 200, simulate.text
    assert simulate.json()["data"]["commercialStatus"] == "CONFIRMED"


async def _seller_headers(session_factory, *, pharmacy_id, email: str) -> dict:
    staff_id = await make_user_with_role(session_factory, "PHARMACY_ADMIN", email=email)
    await _assign_pharmacy_staff(session_factory, pharmacy_id=pharmacy_id, user_id=staff_id)
    token = await token_for(staff_id, roles=["PHARMACY_ADMIN"], permissions=ORDER_SELLER_PERMISSIONS)
    return auth_header(token)


async def test_placement_opens_a_payment_required_action_resolved_by_payment(client, session_factory):
    customer_id, headers = await _customer_headers(session_factory, email="action1@example.com")
    _, _, listing_id = await _bootstrap_pharmacy_with_listing(
        session_factory, owner_user_id=customer_id, unit_price="30.00"
    )

    order = await _place_order(client, headers, listing_id, quantity="2")
    seller_order = order["sellerOrders"][0]

    actions_resp = await client.get(f"/api/v1/orders/{order['orderId']}/required-actions", headers=headers)
    assert actions_resp.status_code == 200, actions_resp.text
    actions = actions_resp.json()["data"]["requiredActions"]
    assert len(actions) == 1
    action = actions[0]
    assert action["actionType"] == "PAYMENT_REQUIRED"
    assert action["audience"] == "CUSTOMER"
    assert action["status"] == "OPEN"
    assert action["sellerOrderId"] == seller_order["id"]
    # The deadline is what makes the reservation reclaimable by the
    # scheduled job — its absence was the leak this closes.
    assert action["requiredBy"] is not None
    assert Decimal(str(action["actionPayload"]["amount"])) == Decimal("60.00")

    await _pay_for(client, headers, session_factory, order, seller_order, amount="60.00", email="admin-a1@example.com")

    resolved = await client.get(f"/api/v1/orders/{order['orderId']}/required-actions", headers=headers)
    assert resolved.json()["data"]["requiredActions"][0]["status"] == "RESOLVED"

    unresolved = await client.get(
        f"/api/v1/orders/{order['orderId']}/required-actions?unresolvedOnly=true", headers=headers
    )
    assert unresolved.json()["data"]["requiredActions"] == []


async def test_customer_cancel_before_payment_releases_reservation(client, session_factory):
    customer_id, headers = await _customer_headers(session_factory, email="cancel1@example.com")
    _, _, listing_id = await _bootstrap_pharmacy_with_listing(
        session_factory, owner_user_id=customer_id, unit_price="20.00", stock_on_hand="50"
    )

    order = await _place_order(client, headers, listing_id, quantity="3")
    seller_order = order["sellerOrders"][0]

    from sqlalchemy import select

    from app.modules.pharmacies.domain.models import PharmacyInventoryBalance

    async with session_factory() as session:
        balance = (
            await session.execute(
                select(PharmacyInventoryBalance).where(PharmacyInventoryBalance.listing_id == listing_id)
            )
        ).scalar_one()
        assert balance.reserved_quantity == Decimal("3")

    cancel_resp = await client.post(
        f"/api/v1/orders/{order['orderId']}/seller-orders/{seller_order['id']}/cancel",
        json={"reasonCode": "CUSTOMER_CHANGED_MIND", "comments": "No longer required."},
        headers=headers,
    )
    assert cancel_resp.status_code == 200, cancel_resp.text
    data = cancel_resp.json()["data"]
    assert data["sellerOrder"]["commercialStatus"] == "CANCELLED"
    assert data["sellerOrder"]["inventoryStatus"] == "RELEASED"
    cancellation = data["cancellation"]
    assert cancellation["status"] == "COMPLETED"
    assert cancellation["requesterType"] == "CUSTOMER"
    # Nothing was captured, so there is nothing to refund.
    assert Decimal(str(cancellation["refundableAmount"])) == Decimal("0")
    steps = {step["step"] for step in cancellation["compensationPlan"]["steps"]}
    assert "RELEASE_RESERVATION" in steps
    assert "REFUND" not in steps

    async with session_factory() as session:
        balance = (
            await session.execute(
                select(PharmacyInventoryBalance).where(PharmacyInventoryBalance.listing_id == listing_id)
            )
        ).scalar_one()
        assert balance.reserved_quantity == Decimal("0")
        assert balance.available_quantity == Decimal("50")

    # Spec 11.8 — the cancellation is retrievable by id afterwards.
    get_resp = await client.get(
        f"/api/v1/orders/{order['orderId']}/cancellations/{cancellation['id']}", headers=headers
    )
    assert get_resp.status_code == 200
    assert get_resp.json()["data"]["reasonCode"] == "CUSTOMER_CHANGED_MIND"

    # The open PAYMENT_REQUIRED action is closed, not left dangling.
    actions = (await client.get(f"/api/v1/orders/{order['orderId']}/required-actions", headers=headers)).json()["data"][
        "requiredActions"
    ]
    assert [a["status"] for a in actions] == ["CANCELLED"]


async def test_customer_cancel_after_payment_refunds_and_restocks(client, session_factory):
    customer_id, headers = await _customer_headers(session_factory, email="cancel2@example.com")
    _, _, listing_id = await _bootstrap_pharmacy_with_listing(
        session_factory, owner_user_id=customer_id, unit_price="25.00", stock_on_hand="40"
    )

    order = await _place_order(client, headers, listing_id, quantity="2")
    seller_order = order["sellerOrders"][0]
    await _pay_for(client, headers, session_factory, order, seller_order, amount="50.00", email="admin-c2@example.com")

    from sqlalchemy import select

    from app.modules.pharmacies.domain.models import PharmacyInventoryBalance

    async with session_factory() as session:
        balance = (
            await session.execute(
                select(PharmacyInventoryBalance).where(PharmacyInventoryBalance.listing_id == listing_id)
            )
        ).scalar_one()
        assert balance.on_hand_quantity == Decimal("38")  # sold
        assert balance.reserved_quantity == Decimal("0")

    cancel_resp = await client.post(
        f"/api/v1/orders/{order['orderId']}/seller-orders/{seller_order['id']}/cancel",
        json={"reasonCode": "CUSTOMER_CHANGED_MIND"},
        headers=headers,
    )
    assert cancel_resp.status_code == 200, cancel_resp.text
    data = cancel_resp.json()["data"]
    assert data["sellerOrder"]["commercialStatus"] == "CANCELLED"
    # Reversing a completed allocation, not dropping a pending hold.
    assert data["sellerOrder"]["inventoryStatus"] == "INVALIDATED"
    assert data["sellerOrder"]["paymentStatus"] == "REFUNDED"
    assert data["sellerOrder"]["refundStatus"] == "COMPLETED"

    cancellation = data["cancellation"]
    assert Decimal(str(cancellation["refundableAmount"])) == Decimal("50.00")
    assert Decimal(str(cancellation["cancellationFee"])) == Decimal("0")
    refund_step = next(s for s in cancellation["compensationPlan"]["steps"] if s["step"] == "REFUND")
    assert refund_step["outcome"] == "DONE"

    async with session_factory() as session:
        balance = (
            await session.execute(
                select(PharmacyInventoryBalance).where(PharmacyInventoryBalance.listing_id == listing_id)
            )
        ).scalar_one()
        assert balance.on_hand_quantity == Decimal("40")  # returned to stock

    detail = (await client.get(f"/api/v1/orders/{order['orderId']}", headers=headers)).json()["data"]
    assert detail["status"] == "CANCELLED"
    assert Decimal(str(detail["totals"]["refunded"])) == Decimal("50.00")

    # A REFUND external reference now exists for the back office to audit.
    reviewer_id = await make_user_with_role(session_factory, "BACK_OFFICE_REVIEWER", email="reviewer-c2@example.com")
    reviewer_token = await token_for(
        reviewer_id, roles=["BACK_OFFICE_REVIEWER"], permissions=ORDER_BACKOFFICE_PERMISSIONS
    )
    timeline = (
        await client.get(f"/api/v1/back-office/orders/{order['orderId']}/timeline", headers=auth_header(reviewer_token))
    ).json()["data"]
    reference_types = {r["referenceType"] for r in timeline["externalReferences"]}
    assert {"INVENTORY_RESERVATION", "PAYMENT_INTENT", "PAYMENT_CAPTURE", "REFUND"} <= reference_types
    assert len(timeline["cancellations"]) == 1


async def test_customer_cannot_cancel_once_fulfilment_started_but_seller_can(client, session_factory):
    customer_id, headers = await _customer_headers(session_factory, email="cancel3@example.com")
    pharmacy_id, _, listing_id = await _bootstrap_pharmacy_with_listing(
        session_factory, owner_user_id=customer_id, unit_price="10.00", stock_on_hand="30"
    )
    seller_headers = await _seller_headers(session_factory, pharmacy_id=pharmacy_id, email="seller-c3@example.com")

    order = await _place_order(client, headers, listing_id, quantity="2")
    seller_order = order["sellerOrders"][0]
    await _pay_for(client, headers, session_factory, order, seller_order, amount="20.00", email="admin-c3@example.com")

    start = await client.post(f"/api/v1/seller-orders/{seller_order['id']}/fulfilment/start", headers=seller_headers)
    assert start.status_code == 200, start.text
    assert start.json()["data"]["commercialStatus"] == "PROCESSING"
    assert start.json()["data"]["fulfilmentStatus"] == "PICKING"

    denied = await client.post(
        f"/api/v1/orders/{order['orderId']}/seller-orders/{seller_order['id']}/cancel",
        json={"reasonCode": "CUSTOMER_CHANGED_MIND"},
        headers=headers,
    )
    assert denied.status_code == 409
    assert denied.json()["error"]["code"] == "ORDER_CANCELLATION_NOT_ALLOWED"

    # The seller, who can actually stop the work, may cancel the same order.
    seller_cancel = await client.post(
        f"/api/v1/seller-orders/{seller_order['id']}/cancel",
        json={
            "reasonCode": "STOCK_DAMAGED",
            "customerMessage": "We're very sorry.",
            "internalComments": "Batch failed inspection.",
        },
        headers=seller_headers,
    )
    assert seller_cancel.status_code == 200, seller_cancel.text
    data = seller_cancel.json()["data"]
    assert data["cancellation"]["requesterType"] == "SELLER"
    assert data["sellerOrder"]["commercialStatus"] == "CANCELLED"
    assert data["sellerOrder"]["fulfilmentStatus"] == "CANCELLED"
    assert Decimal(str(data["cancellation"]["refundableAmount"])) == Decimal("20.00")


async def test_collection_lifecycle_reaches_fulfilled(client, session_factory):
    customer_id, headers = await _customer_headers(session_factory, email="fulfil1@example.com")
    pharmacy_id, _, listing_id = await _bootstrap_pharmacy_with_listing(
        session_factory, owner_user_id=customer_id, unit_price="15.00", stock_on_hand="20"
    )
    seller_headers = await _seller_headers(session_factory, pharmacy_id=pharmacy_id, email="seller-f1@example.com")

    order = await _place_order(client, headers, listing_id, quantity="2")
    seller_order = order["sellerOrders"][0]
    await _pay_for(client, headers, session_factory, order, seller_order, amount="30.00", email="admin-f1@example.com")

    started = await client.post(f"/api/v1/seller-orders/{seller_order['id']}/fulfilment/start", headers=seller_headers)
    assert started.status_code == 200, started.text

    ready = await client.post(f"/api/v1/seller-orders/{seller_order['id']}/ready", headers=seller_headers)
    assert ready.status_code == 200, ready.text
    assert ready.json()["data"]["commercialStatus"] == "READY"
    assert ready.json()["data"]["fulfilmentStatus"] == "READY_FOR_COLLECTION"

    collected = await client.post(f"/api/v1/seller-orders/{seller_order['id']}/collected", headers=seller_headers)
    assert collected.status_code == 200, collected.text
    body = collected.json()["data"]
    assert body["commercialStatus"] == "COMPLETED"
    assert body["fulfilmentStatus"] == "COLLECTED"
    assert body["items"][0]["status"] == "FULFILLED"
    assert Decimal(str(body["items"][0]["fulfilledQuantity"])) == Decimal("2")

    # The whole point of this edge existing: the parent can now be FULFILLED.
    detail = (await client.get(f"/api/v1/orders/{order['orderId']}", headers=headers)).json()["data"]
    assert detail["status"] == "FULFILLED"


async def test_fulfilment_transitions_reject_out_of_order_calls_and_stale_if_match(client, session_factory):
    customer_id, headers = await _customer_headers(session_factory, email="fulfil2@example.com")
    pharmacy_id, _, listing_id = await _bootstrap_pharmacy_with_listing(
        session_factory, owner_user_id=customer_id, unit_price="15.00"
    )
    seller_headers = await _seller_headers(session_factory, pharmacy_id=pharmacy_id, email="seller-f2@example.com")

    order = await _place_order(client, headers, listing_id, quantity="1")
    seller_order = order["sellerOrders"][0]

    # AWAITING_PAYMENT is not CONFIRMED — fulfilment cannot start yet.
    premature = await client.post(
        f"/api/v1/seller-orders/{seller_order['id']}/fulfilment/start", headers=seller_headers
    )
    assert premature.status_code == 409
    assert premature.json()["error"]["code"] == "SELLER_ORDER_ACTION_NOT_ALLOWED"

    await _pay_for(client, headers, session_factory, order, seller_order, amount="15.00", email="admin-f2@example.com")

    # Skipping PROCESSING is rejected too.
    skipped = await client.post(f"/api/v1/seller-orders/{seller_order['id']}/collected", headers=seller_headers)
    assert skipped.status_code == 409

    stale = await client.post(
        f"/api/v1/seller-orders/{seller_order['id']}/fulfilment/start",
        headers={**seller_headers, "If-Match": '"0"'},
    )
    assert stale.status_code == 409
    assert stale.json()["error"]["code"] == "SELLER_ORDER_VERSION_CONFLICT"

    current = (await client.get(f"/api/v1/seller-orders/{seller_order['id']}", headers=seller_headers)).json()["data"]
    fresh = await client.post(
        f"/api/v1/seller-orders/{seller_order['id']}/fulfilment/start",
        headers={**seller_headers, "If-Match": f'"{current["version"]}"'},
    )
    assert fresh.status_code == 200, fresh.text


async def test_seller_reject_releases_stock_and_cannot_touch_another_pharmacys_order(client, session_factory):
    customer_id, headers = await _customer_headers(session_factory, email="reject1@example.com")
    pharmacy_a, _, listing_a = await _bootstrap_pharmacy_with_listing(
        session_factory, owner_user_id=customer_id, unit_price="12.00", stock_on_hand="10"
    )
    pharmacy_b, _, _ = await _bootstrap_pharmacy_with_listing(session_factory, owner_user_id=customer_id)

    seller_a = await _seller_headers(session_factory, pharmacy_id=pharmacy_a, email="seller-r1a@example.com")
    seller_b = await _seller_headers(session_factory, pharmacy_id=pharmacy_b, email="seller-r1b@example.com")

    order = await _place_order(client, headers, listing_a, quantity="4")
    seller_order = order["sellerOrders"][0]

    intruder = await client.post(
        f"/api/v1/seller-orders/{seller_order['id']}/reject",
        json={"reasonCode": "ITEM_NOT_AVAILABLE"},
        headers=seller_b,
    )
    assert intruder.status_code == 403
    assert intruder.json()["error"]["code"] == "SELLER_ORDER_SCOPE_DENIED"

    rejected = await client.post(
        f"/api/v1/seller-orders/{seller_order['id']}/reject",
        json={
            "reasonCode": "ITEM_NOT_AVAILABLE",
            "customerMessage": "One item is no longer available.",
            "internalComments": "Batch failed final quality inspection.",
        },
        headers=seller_a,
    )
    assert rejected.status_code == 200, rejected.text
    body = rejected.json()["data"]
    assert body["commercialStatus"] == "REJECTED"
    assert body["inventoryStatus"] == "RELEASED"
    assert body["items"][0]["status"] == "REJECTED"

    from sqlalchemy import select

    from app.modules.pharmacies.domain.models import PharmacyInventoryBalance

    async with session_factory() as session:
        balance = (
            await session.execute(
                select(PharmacyInventoryBalance).where(PharmacyInventoryBalance.listing_id == listing_a)
            )
        ).scalar_one()
        assert balance.reserved_quantity == Decimal("0")
        assert balance.available_quantity == Decimal("10")

    # The internal comment must not leak to the customer's view.
    customer_view = (
        await client.get(f"/api/v1/orders/{order['orderId']}/seller-orders/{seller_order['id']}", headers=headers)
    ).json()["data"]
    assert "Batch failed final quality inspection." not in str(customer_view)


async def test_parent_cancel_cancels_every_eligible_seller_order(client, session_factory):
    customer_id, headers = await _customer_headers(session_factory, email="cancel4@example.com")
    _, branch_a, listing_a = await _bootstrap_pharmacy_with_listing(
        session_factory, owner_user_id=customer_id, unit_price="10.00"
    )
    _, branch_b, listing_b = await _bootstrap_pharmacy_with_listing(
        session_factory, owner_user_id=customer_id, unit_price="20.00"
    )

    body = {
        "countryCode": "MZ",
        "currency": "MZN",
        "checkoutMode": "BEST_EFFORT",
        "items": [
            {"listingId": str(listing_a), "quantity": "1", "fulfilmentMode": "COLLECTION"},
            {"listingId": str(listing_b), "quantity": "1", "fulfilmentMode": "COLLECTION"},
        ],
    }
    create_resp = await client.post("/api/v1/order-checkouts", json=body, headers=headers)
    checkout_id = create_resp.json()["data"]["id"]
    order = (await client.post(f"/api/v1/order-checkouts/{checkout_id}/submit", headers=headers)).json()["data"]
    assert len(order["sellerOrders"]) == 2

    cancel_resp = await client.post(
        f"/api/v1/orders/{order['orderId']}/cancel",
        json={"reasonCode": "CUSTOMER_CHANGED_MIND"},
        headers=headers,
    )
    assert cancel_resp.status_code == 200, cancel_resp.text
    data = cancel_resp.json()["data"]
    assert data["cancellation"]["status"] == "COMPLETED"
    assert data["cancellation"]["sellerOrderId"] is None  # parent-scope record
    assert {o["outcome"] for o in data["sellerOrders"]} == {"CANCELLED"}
    assert len(data["sellerOrders"]) == 2

    detail = (await client.get(f"/api/v1/orders/{order['orderId']}", headers=headers)).json()["data"]
    assert detail["status"] == "CANCELLED"

    # A second parent cancel has nothing left to do.
    again = await client.post(
        f"/api/v1/orders/{order['orderId']}/cancel", json={"reasonCode": "CUSTOMER_CHANGED_MIND"}, headers=headers
    )
    assert again.status_code == 409
    assert again.json()["error"]["code"] == "ORDER_CANCELLATION_NOTHING_ELIGIBLE"


async def test_back_office_override_cancels_a_ready_order_a_customer_cannot(client, session_factory):
    customer_id, headers = await _customer_headers(session_factory, email="override1@example.com")
    pharmacy_id, _, listing_id = await _bootstrap_pharmacy_with_listing(
        session_factory, owner_user_id=customer_id, unit_price="11.00", stock_on_hand="15"
    )
    seller_headers = await _seller_headers(session_factory, pharmacy_id=pharmacy_id, email="seller-o1@example.com")

    order = await _place_order(client, headers, listing_id, quantity="1")
    seller_order = order["sellerOrders"][0]
    await _pay_for(client, headers, session_factory, order, seller_order, amount="11.00", email="admin-o1@example.com")
    await client.post(f"/api/v1/seller-orders/{seller_order['id']}/fulfilment/start", headers=seller_headers)
    await client.post(f"/api/v1/seller-orders/{seller_order['id']}/ready", headers=seller_headers)

    approver_id = await make_user_with_role(session_factory, "BACK_OFFICE_APPROVER", email="approver-o1@example.com")
    approver_token = await token_for(
        approver_id, roles=["BACK_OFFICE_APPROVER"], permissions=["ORDER_CANCEL_OVERRIDE", "ORDER_TIMELINE_READ"]
    )
    approver_headers = auth_header(approver_token)

    resp = await client.post(
        f"/api/v1/back-office/orders/{order['orderId']}/cancel?sellerOrderId={seller_order['id']}",
        json={"reasonCode": "REGULATORY_RECALL", "comments": "Escalated by support."},
        headers=approver_headers,
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["cancellation"]["requesterType"] == "BACK_OFFICE"
    assert data["sellerOrder"]["commercialStatus"] == "CANCELLED"
    assert Decimal(str(data["cancellation"]["refundableAmount"])) == Decimal("11.00")

    # A caller without the override permission is refused.
    reviewer_id = await make_user_with_role(session_factory, "BACK_OFFICE_REVIEWER", email="reviewer-o1@example.com")
    reviewer_token = await token_for(reviewer_id, roles=["BACK_OFFICE_REVIEWER"], permissions=["ORDER_READ"])
    forbidden = await client.post(
        f"/api/v1/back-office/orders/{order['orderId']}/cancel",
        json={"reasonCode": "REGULATORY_RECALL"},
        headers=auth_header(reviewer_token),
    )
    assert forbidden.status_code == 403


async def test_scheduled_tasks_expire_unpaid_orders_and_release_stock(client, session_factory):
    customer_id, headers = await _customer_headers(session_factory, email="expiry1@example.com")
    _, _, listing_id = await _bootstrap_pharmacy_with_listing(
        session_factory, owner_user_id=customer_id, unit_price="10.00", stock_on_hand="25"
    )

    order = await _place_order(client, headers, listing_id, quantity="5")
    seller_order = order["sellerOrders"][0]
    assert seller_order["inventoryStatus"] == "RESERVED"

    from sqlalchemy import select

    from app.modules.orders.domain.models import OrderCheckoutSession, SellerOrder
    from app.modules.pharmacies.domain.models import PharmacyInventoryBalance

    # Push both deadlines into the past rather than waiting out the real
    # 15/30-minute windows.
    past = datetime.datetime.now(datetime.UTC) - datetime.timedelta(minutes=5)
    async with session_factory() as session:
        row = (
            await session.execute(select(SellerOrder).where(SellerOrder.id == uuid.UUID(seller_order["id"])))
        ).scalar_one()
        row.payment_deadline = past
        checkout = (
            await session.execute(
                select(OrderCheckoutSession).where(OrderCheckoutSession.customer_user_id == customer_id)
            )
        ).scalar_one()
        checkout.status = "READY"  # a second, still-open checkout to expire
        checkout.expires_at = past
        await session.commit()

    from app.modules.orders.application import scheduled_tasks

    counts = await scheduled_tasks.run_once()
    assert counts["seller_orders_expired"] == 1
    assert counts["checkouts_expired"] == 1

    async with session_factory() as session:
        row = (
            await session.execute(select(SellerOrder).where(SellerOrder.id == uuid.UUID(seller_order["id"])))
        ).scalar_one()
        assert row.commercial_status == "EXPIRED"
        assert row.inventory_status == "RELEASED"
        balance = (
            await session.execute(
                select(PharmacyInventoryBalance).where(PharmacyInventoryBalance.listing_id == listing_id)
            )
        ).scalar_one()
        assert balance.reserved_quantity == Decimal("0")
        assert balance.available_quantity == Decimal("25")

    detail = (await client.get(f"/api/v1/orders/{order['orderId']}", headers=headers)).json()["data"]
    assert detail["status"] == "CANCELLED"

    actions = (await client.get(f"/api/v1/orders/{order['orderId']}/required-actions", headers=headers)).json()["data"][
        "requiredActions"
    ]
    assert [a["status"] for a in actions] == ["CANCELLED"]

    # Idempotent: a second tick finds nothing left to do.
    assert (await scheduled_tasks.run_once())["seller_orders_expired"] == 0


async def test_scheduled_tasks_reconcile_a_drifted_parent_status(client, session_factory):
    customer_id, headers = await _customer_headers(session_factory, email="reconcile1@example.com")
    _, _, listing_id = await _bootstrap_pharmacy_with_listing(session_factory, owner_user_id=customer_id)

    order = await _place_order(client, headers, listing_id, quantity="1")

    from sqlalchemy import select

    from app.modules.orders.domain.models import Order

    # Simulate drift a partially-failed request or a manual DB fix could
    # leave behind: the parent claims CONFIRMED while its only child is
    # still AWAITING_PAYMENT.
    async with session_factory() as session:
        row = (await session.execute(select(Order).where(Order.id == uuid.UUID(order["orderId"])))).scalar_one()
        row.status = "CONFIRMED"
        row.active_seller_order_count = 0
        await session.commit()

    from app.modules.orders.application import scheduled_tasks

    counts = await scheduled_tasks.run_once()
    assert counts["orders_reconciled"] >= 1

    async with session_factory() as session:
        row = (await session.execute(select(Order).where(Order.id == uuid.UUID(order["orderId"])))).scalar_one()
        assert row.status == "ACTION_REQUIRED"
        assert row.active_seller_order_count == 1


# --- Iteration 4: prescription orders ----------------------------------------


async def _issue_prescription(
    session_factory,
    *,
    patient_id: uuid.UUID,
    medication_catalogue_item_id: uuid.UUID,
    authorised_quantity: str = "10",
    quantity_unit_code: str = "TABLET",
    clinical_status: str = "ISSUED",
    expires_in_days: int = 30,
) -> tuple[uuid.UUID, uuid.UUID, str]:
    """Creates an ISSUED prescription with one active item and its balance,
    directly against Prescriptions' real tables.

    Same rationale as `_bootstrap_pharmacy_with_listing`: driving the whole
    draft -> validate -> sign -> issue flow through Prescriptions' own API
    would make every test here a Prescriptions test. What matters for Orders
    is that the rows the adapter reads and mutates are genuinely the real
    ones, which they are — the claim/dispensation paths below all run
    through `DispensingService` against these balances.
    """
    from app.modules.prescriptions.domain.models import (
        Prescription,
        PrescriptionItem,
        PrescriptionItemBalance,
        PrescriptionSignature,
    )

    now = datetime.datetime.now(datetime.UTC)
    prescriber_user_id = uuid.uuid4()
    async with session_factory() as session:
        prescription_id = uuid.uuid4()
        number = f"RX-{uuid.uuid4().hex[:10].upper()}"
        prescription = Prescription(
            id=prescription_id,
            prescription_number=number,
            root_prescription_id=prescription_id,
            patient_id=patient_id,
            prescriber_provider_id=uuid.uuid4(),
            prescriber_user_id=prescriber_user_id,
            prescription_type="STANDARD",
            intent="ORIGINAL_ORDER",
            clinical_status=clinical_status,
            fulfilment_status="NOT_DISPENSED",
            jurisdiction_country_code="MZ",
            valid_from=now - datetime.timedelta(days=1),
            expires_at=now + datetime.timedelta(days=expires_in_days),
            issued_at=now - datetime.timedelta(days=1),
            # `prescription_issue_fields_check` requires all three of
            # number/issued_at/hash on anything past the draft statuses.
            canonical_payload_hash="hash",
            created_by=prescriber_user_id,
        )
        session.add(prescription)
        await session.flush()

        item = PrescriptionItem(
            prescription_id=prescription.id,
            sequence_number=1,
            medication_catalogue_item_id=medication_catalogue_item_id,
            medication_catalogue_version=1,
            medication_snapshot={"genericName": "Amoxicillin", "brandName": "Amoxil"},
            active_ingredients_snapshot=[{"code": "AMOX", "strength": "500mg"}],
            route_code="ORAL",
            frequency_text="Three times daily",
            authorised_quantity=float(authorised_quantity),
            quantity_unit_code=quantity_unit_code,
            authorised_fills=1,
            patient_directions="Take one tablet three times a day.",
            item_status="ACTIVE",
        )
        session.add(item)
        await session.flush()

        session.add(
            PrescriptionItemBalance(
                prescription_item_id=item.id,
                authorised_quantity=float(authorised_quantity),
                authorised_fills=1,
            )
        )
        # `approve_review` refuses without `signature_confirmed`, and the
        # pharmacist confirming a signature that doesn't exist would be a
        # test asserting something untrue.
        session.add(
            PrescriptionSignature(
                prescription_id=prescription.id,
                canonical_payload_hash="hash",
                signature_value="sig",
                signature_algorithm="RS256",
                signing_key_id="key-1",
                signer_user_id=prescriber_user_id,
                signer_provider_id=prescription.prescriber_provider_id,
                signed_at=now - datetime.timedelta(days=1),
                verification_status="VALID",
            )
        )
        await session.commit()
        return prescription.id, item.id, number


async def _listing_catalogue_item_id(session_factory, listing_id: uuid.UUID) -> uuid.UUID:
    from sqlalchemy import select

    from app.modules.pharmacies.domain.models import PharmacyListing

    async with session_factory() as session:
        listing = (await session.execute(select(PharmacyListing).where(PharmacyListing.id == listing_id))).scalar_one()
        return listing.medication_catalogue_item_id


async def _pharmacist_headers(session_factory, *, pharmacy_id, email: str) -> dict:
    staff_id = await make_user_with_role(session_factory, "PHARMACY_ADMIN", email=email)
    await _assign_pharmacy_staff(session_factory, pharmacy_id=pharmacy_id, user_id=staff_id, role="PHARMACIST")
    token = await token_for(staff_id, roles=["PHARMACY_ADMIN"], permissions=ORDER_SELLER_PERMISSIONS)
    return auth_header(token)


async def _place_prescription_order(
    client, session_factory, headers, *, customer_id, email_prefix: str, quantity: str = "2"
):
    """Bootstraps a prescription-only listing, issues a matching
    prescription, attaches it, and places the order.
    """
    pharmacy_id, branch_id, listing_id = await _bootstrap_pharmacy_with_listing(
        session_factory,
        owner_user_id=customer_id,
        unit_price="40.00",
        prescription_classification="PRESCRIPTION_ONLY",
    )
    catalogue_item_id = await _listing_catalogue_item_id(session_factory, listing_id)
    prescription_id, prescription_item_id, number = await _issue_prescription(
        session_factory, patient_id=customer_id, medication_catalogue_item_id=catalogue_item_id
    )

    create_resp = await client.post(
        "/api/v1/order-checkouts", json=_checkout_request(listing_id, quantity=quantity), headers=headers
    )
    assert create_resp.status_code == 200, create_resp.text
    checkout = create_resp.json()["data"]
    assert checkout["items"][0]["status"] == "ACTION_REQUIRED"

    attach = await client.post(
        f"/api/v1/order-checkouts/{checkout['id']}/items/{checkout['items'][0]['id']}/prescription",
        json={"prescriptionId": str(prescription_id)},
        headers=headers,
    )
    assert attach.status_code == 200, attach.text
    attached = attach.json()["data"]
    assert attached["status"] == "READY"
    assert attached["items"][0]["status"] == "VALID"
    assert attached["items"][0]["prescriptionId"] == str(prescription_id)

    submit = await client.post(f"/api/v1/order-checkouts/{checkout['id']}/submit", headers=headers)
    assert submit.status_code == 200, submit.text
    order = submit.json()["data"]
    return {
        "order": order,
        "pharmacy_id": pharmacy_id,
        "branch_id": branch_id,
        "listing_id": listing_id,
        "prescription_id": prescription_id,
        "prescription_item_id": prescription_item_id,
        "prescription_number": number,
        "catalogue_item_id": catalogue_item_id,
    }


async def test_prescription_order_runs_the_full_attach_accept_claim_dispense_flow(client, session_factory):
    customer_id, headers = await _customer_headers(session_factory, email="rxbuyer1@example.com")
    placed = await _place_prescription_order(
        client, session_factory, headers, customer_id=customer_id, email_prefix="rx1", quantity="2"
    )
    order = placed["order"]
    seller_order = order["sellerOrders"][0]

    # Placement stops at AWAITING_SELLER: stock is held, but nothing is
    # payable until a pharmacist has reviewed the prescription.
    assert seller_order["commercialStatus"] == "AWAITING_SELLER"
    assert seller_order["prescriptionStatus"] == "PENDING_REVIEW"
    assert seller_order["inventoryStatus"] == "RESERVED"

    actions = (await client.get(f"/api/v1/orders/{order['orderId']}/required-actions", headers=headers)).json()["data"][
        "requiredActions"
    ]
    assert [a["actionType"] for a in actions] == ["SELLER_RESPONSE_REQUIRED"]
    assert actions[0]["audience"] == "PHARMACIST"
    assert actions[0]["actionPayload"]["prescriptionNumbers"] == [placed["prescription_number"]]

    allocations = (
        await client.get(f"/api/v1/orders/{order['orderId']}/prescription-allocations", headers=headers)
    ).json()["data"]["allocations"]
    assert len(allocations) == 1
    assert allocations[0]["status"] == "PENDING_REVIEW"
    assert allocations[0]["prescriptionId"] == str(placed["prescription_id"])
    assert Decimal(str(allocations[0]["allocatedQuantity"])) == Decimal("2")

    pharmacist_headers = await _pharmacist_headers(
        session_factory, pharmacy_id=placed["pharmacy_id"], email="rxpharm1@example.com"
    )
    accept = await client.post(
        f"/api/v1/seller-orders/{seller_order['id']}/accept",
        json={
            "patientIdentityConfirmed": True,
            "signatureConfirmed": True,
            "pharmacistAttestation": True,
            "comments": "Verified against the signed original.",
        },
        headers=pharmacist_headers,
    )
    assert accept.status_code == 200, accept.text
    accepted = accept.json()["data"]
    assert accepted["commercialStatus"] == "AWAITING_PAYMENT"
    assert accepted["prescriptionStatus"] == "APPROVED"

    # Acceptance closes the pharmacist's action and opens the customer's.
    actions = (await client.get(f"/api/v1/orders/{order['orderId']}/required-actions", headers=headers)).json()["data"][
        "requiredActions"
    ]
    by_type = {a["actionType"]: a for a in actions}
    assert by_type["SELLER_RESPONSE_REQUIRED"]["status"] == "RESOLVED"
    assert by_type["PAYMENT_REQUIRED"]["status"] == "OPEN"

    await _pay_for(client, headers, session_factory, order, seller_order, amount="80.00", email="rxadmin1@example.com")

    from sqlalchemy import select

    from app.modules.prescriptions.domain.models import PrescriptionItemBalance

    # Claiming happens at picking, not at payment.
    async with session_factory() as session:
        balance = (
            await session.execute(
                select(PrescriptionItemBalance).where(
                    PrescriptionItemBalance.prescription_item_id == placed["prescription_item_id"]
                )
            )
        ).scalar_one()
        assert Decimal(str(balance.active_claimed_quantity)) == Decimal("0")

    start = await client.post(
        f"/api/v1/seller-orders/{seller_order['id']}/fulfilment/start", headers=pharmacist_headers
    )
    assert start.status_code == 200, start.text
    assert start.json()["data"]["prescriptionStatus"] == "CLAIMED"

    async with session_factory() as session:
        balance = (
            await session.execute(
                select(PrescriptionItemBalance).where(
                    PrescriptionItemBalance.prescription_item_id == placed["prescription_item_id"]
                )
            )
        ).scalar_one()
        assert Decimal(str(balance.active_claimed_quantity)) == Decimal("2")
        assert Decimal(str(balance.available_quantity)) == Decimal("8")

    ready = await client.post(f"/api/v1/seller-orders/{seller_order['id']}/ready", headers=pharmacist_headers)
    assert ready.status_code == 200, ready.text

    collected = await client.post(f"/api/v1/seller-orders/{seller_order['id']}/collected", headers=pharmacist_headers)
    assert collected.status_code == 200, collected.text
    final = collected.json()["data"]
    assert final["commercialStatus"] == "COMPLETED"
    assert final["prescriptionStatus"] == "DISPENSED"

    # The handover is the dispensing event: the claim is consumed and the
    # prescription itself now says it has been dispensed.
    from app.modules.prescriptions.domain.models import Prescription

    async with session_factory() as session:
        balance = (
            await session.execute(
                select(PrescriptionItemBalance).where(
                    PrescriptionItemBalance.prescription_item_id == placed["prescription_item_id"]
                )
            )
        ).scalar_one()
        assert Decimal(str(balance.active_claimed_quantity)) == Decimal("0")
        assert Decimal(str(balance.net_dispensed_quantity)) == Decimal("2")
        prescription = (
            await session.execute(select(Prescription).where(Prescription.id == placed["prescription_id"]))
        ).scalar_one()
        assert prescription.fulfilment_status == "PARTIALLY_DISPENSED"

    allocations = (
        await client.get(f"/api/v1/orders/{order['orderId']}/prescription-allocations", headers=headers)
    ).json()["data"]["allocations"]
    assert allocations[0]["status"] == "DISPENSED"
    assert Decimal(str(allocations[0]["dispensedQuantity"])) == Decimal("2")
    assert allocations[0]["dispensationId"] is not None

    # Every prescription-side reference is on the back-office timeline.
    admin_id = await make_user_with_role(session_factory, "BACK_OFFICE_REVIEWER", email="rxtimeline1@example.com")
    admin_token = await token_for(admin_id, roles=["BACK_OFFICE_REVIEWER"], permissions=["ORDER_TIMELINE_READ"])
    timeline = await client.get(
        f"/api/v1/back-office/orders/{order['orderId']}/timeline", headers=auth_header(admin_token)
    )
    assert timeline.status_code == 200, timeline.text
    reference_types = {r["referenceType"] for r in timeline.json()["data"]["externalReferences"]}
    assert {"PRESCRIPTION", "PRESCRIPTION_REVIEW", "DISPENSE_CLAIM", "DISPENSATION"} <= reference_types


async def test_attach_prescription_rejects_another_patients_prescription(client, session_factory):
    customer_id, headers = await _customer_headers(session_factory, email="rxbuyer2@example.com")
    other_patient_id = await make_user_with_role(session_factory, "PATIENT", email="rxother2@example.com")
    _, _, listing_id = await _bootstrap_pharmacy_with_listing(
        session_factory, owner_user_id=customer_id, prescription_classification="PRESCRIPTION_ONLY"
    )
    catalogue_item_id = await _listing_catalogue_item_id(session_factory, listing_id)
    prescription_id, _, _ = await _issue_prescription(
        session_factory, patient_id=other_patient_id, medication_catalogue_item_id=catalogue_item_id
    )

    checkout = (
        await client.post("/api/v1/order-checkouts", json=_checkout_request(listing_id), headers=headers)
    ).json()["data"]
    resp = await client.post(
        f"/api/v1/order-checkouts/{checkout['id']}/items/{checkout['items'][0]['id']}/prescription",
        json={"prescriptionId": str(prescription_id)},
        headers=headers,
    )
    # 404, not 403: confirming the prescription exists would leak that
    # somebody else holds it (spec 26).
    assert resp.status_code == 404
    assert resp.json()["error"]["code"] == "ORDER_PRESCRIPTION_NOT_FOUND"


async def test_attach_prescription_rejects_quantity_over_what_is_authorised(client, session_factory):
    customer_id, headers = await _customer_headers(session_factory, email="rxbuyer3@example.com")
    _, _, listing_id = await _bootstrap_pharmacy_with_listing(
        session_factory, owner_user_id=customer_id, prescription_classification="PRESCRIPTION_ONLY"
    )
    catalogue_item_id = await _listing_catalogue_item_id(session_factory, listing_id)
    prescription_id, _, _ = await _issue_prescription(
        session_factory,
        patient_id=customer_id,
        medication_catalogue_item_id=catalogue_item_id,
        authorised_quantity="3",
    )

    checkout = (
        await client.post("/api/v1/order-checkouts", json=_checkout_request(listing_id, quantity="5"), headers=headers)
    ).json()["data"]
    resp = await client.post(
        f"/api/v1/order-checkouts/{checkout['id']}/items/{checkout['items'][0]['id']}/prescription",
        json={"prescriptionId": str(prescription_id)},
        headers=headers,
    )
    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "ORDER_PRESCRIPTION_QUANTITY_EXCEEDED"


async def test_attach_prescription_rejects_a_prescription_for_a_different_medication(client, session_factory):
    customer_id, headers = await _customer_headers(session_factory, email="rxbuyer4@example.com")
    _, _, listing_id = await _bootstrap_pharmacy_with_listing(
        session_factory, owner_user_id=customer_id, prescription_classification="PRESCRIPTION_ONLY"
    )
    # A perfectly valid prescription of the patient's own — for something
    # else. Which line applies is resolved server-side from the listing's
    # catalogue item, so there is no line to match.
    prescription_id, _, _ = await _issue_prescription(
        session_factory, patient_id=customer_id, medication_catalogue_item_id=uuid.uuid4()
    )

    checkout = (
        await client.post("/api/v1/order-checkouts", json=_checkout_request(listing_id), headers=headers)
    ).json()["data"]
    resp = await client.post(
        f"/api/v1/order-checkouts/{checkout['id']}/items/{checkout['items'][0]['id']}/prescription",
        json={"prescriptionId": str(prescription_id)},
        headers=headers,
    )
    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "ORDER_PRESCRIPTION_ITEM_NOT_FOUND"


async def test_attach_prescription_rejects_a_cancelled_prescription(client, session_factory):
    customer_id, headers = await _customer_headers(session_factory, email="rxbuyer5@example.com")
    _, _, listing_id = await _bootstrap_pharmacy_with_listing(
        session_factory, owner_user_id=customer_id, prescription_classification="PRESCRIPTION_ONLY"
    )
    catalogue_item_id = await _listing_catalogue_item_id(session_factory, listing_id)
    prescription_id, _, _ = await _issue_prescription(
        session_factory,
        patient_id=customer_id,
        medication_catalogue_item_id=catalogue_item_id,
        clinical_status="CANCELLED",
    )

    checkout = (
        await client.post("/api/v1/order-checkouts", json=_checkout_request(listing_id), headers=headers)
    ).json()["data"]
    resp = await client.post(
        f"/api/v1/order-checkouts/{checkout['id']}/items/{checkout['items'][0]['id']}/prescription",
        json={"prescriptionId": str(prescription_id)},
        headers=headers,
    )
    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "ORDER_PRESCRIPTION_NOT_DISPENSABLE"


async def test_non_pharmacist_branch_staff_cannot_accept_a_prescription_order(client, session_factory):
    customer_id, headers = await _customer_headers(session_factory, email="rxbuyer6@example.com")
    placed = await _place_prescription_order(
        client, session_factory, headers, customer_id=customer_id, email_prefix="rx6"
    )
    seller_order = placed["order"]["sellerOrders"][0]

    # An ordinary PHARMACY_ADMIN staff assignment — scoped to the right
    # pharmacy, holding SELLER_ORDER_ACCEPT — is still not a pharmacist.
    clerk_headers = await _seller_headers(
        session_factory, pharmacy_id=placed["pharmacy_id"], email="rxclerk6@example.com"
    )
    resp = await client.post(
        f"/api/v1/seller-orders/{seller_order['id']}/accept",
        json={"patientIdentityConfirmed": True, "signatureConfirmed": True, "pharmacistAttestation": True},
        headers=clerk_headers,
    )
    assert resp.status_code == 403
    assert resp.json()["error"]["code"] == "ORDER_PRESCRIPTION_PHARMACIST_REQUIRED"


async def test_accept_without_full_attestation_is_refused(client, session_factory):
    customer_id, headers = await _customer_headers(session_factory, email="rxbuyer7@example.com")
    placed = await _place_prescription_order(
        client, session_factory, headers, customer_id=customer_id, email_prefix="rx7"
    )
    seller_order = placed["order"]["sellerOrders"][0]
    pharmacist_headers = await _pharmacist_headers(
        session_factory, pharmacy_id=placed["pharmacy_id"], email="rxpharm7@example.com"
    )

    resp = await client.post(
        f"/api/v1/seller-orders/{seller_order['id']}/accept",
        json={"patientIdentityConfirmed": True, "signatureConfirmed": False, "pharmacistAttestation": True},
        headers=pharmacist_headers,
    )
    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "ORDER_PRESCRIPTION_ATTESTATION_REQUIRED"

    # Refused cleanly: nothing moved.
    detail = (await client.get(f"/api/v1/orders/{placed['order']['orderId']}", headers=headers)).json()["data"]
    assert detail["sellerOrders"][0]["commercialStatus"] == "AWAITING_SELLER"
    assert detail["sellerOrders"][0]["prescriptionStatus"] == "PENDING_REVIEW"


async def test_pharmacist_rejection_releases_stock_and_never_claims_the_prescription(client, session_factory):
    customer_id, headers = await _customer_headers(session_factory, email="rxbuyer8@example.com")
    placed = await _place_prescription_order(
        client, session_factory, headers, customer_id=customer_id, email_prefix="rx8", quantity="3"
    )
    seller_order = placed["order"]["sellerOrders"][0]
    pharmacist_headers = await _pharmacist_headers(
        session_factory, pharmacy_id=placed["pharmacy_id"], email="rxpharm8@example.com"
    )

    resp = await client.post(
        f"/api/v1/seller-orders/{seller_order['id']}/reject",
        json={"reasonCode": "PRESCRIPTION_ILLEGIBLE", "customerMessage": "Please ask your prescriber to reissue."},
        headers=pharmacist_headers,
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["commercialStatus"] == "REJECTED"
    assert resp.json()["data"]["prescriptionStatus"] == "REJECTED"

    from sqlalchemy import select

    from app.modules.pharmacies.domain.models import PharmacyInventoryBalance
    from app.modules.prescriptions.domain.models import PrescriptionItemBalance

    async with session_factory() as session:
        balance = (
            await session.execute(
                select(PharmacyInventoryBalance).where(PharmacyInventoryBalance.listing_id == placed["listing_id"])
            )
        ).scalar_one()
        assert balance.reserved_quantity == Decimal("0")
        # The prescription was never claimed, so the patient can still take
        # it elsewhere with its full authorised quantity intact.
        prescription_balance = (
            await session.execute(
                select(PrescriptionItemBalance).where(
                    PrescriptionItemBalance.prescription_item_id == placed["prescription_item_id"]
                )
            )
        ).scalar_one()
        assert Decimal(str(prescription_balance.available_quantity)) == Decimal("10")


async def test_cancelling_a_claimed_prescription_order_releases_the_claim(client, session_factory):
    customer_id, headers = await _customer_headers(session_factory, email="rxbuyer9@example.com")
    placed = await _place_prescription_order(
        client, session_factory, headers, customer_id=customer_id, email_prefix="rx9", quantity="2"
    )
    order = placed["order"]
    seller_order = order["sellerOrders"][0]
    pharmacist_headers = await _pharmacist_headers(
        session_factory, pharmacy_id=placed["pharmacy_id"], email="rxpharm9@example.com"
    )

    await client.post(
        f"/api/v1/seller-orders/{seller_order['id']}/accept",
        json={"patientIdentityConfirmed": True, "signatureConfirmed": True, "pharmacistAttestation": True},
        headers=pharmacist_headers,
    )
    await _pay_for(client, headers, session_factory, order, seller_order, amount="80.00", email="rxadmin9@example.com")
    start = await client.post(
        f"/api/v1/seller-orders/{seller_order['id']}/fulfilment/start", headers=pharmacist_headers
    )
    assert start.status_code == 200, start.text

    from sqlalchemy import select

    from app.modules.prescriptions.domain.models import PrescriptionDispenseClaim, PrescriptionItemBalance

    async with session_factory() as session:
        claimed = (
            await session.execute(
                select(PrescriptionItemBalance).where(
                    PrescriptionItemBalance.prescription_item_id == placed["prescription_item_id"]
                )
            )
        ).scalar_one()
        assert Decimal(str(claimed.active_claimed_quantity)) == Decimal("2")

    # The seller cancels mid-pick (a customer no longer can from PROCESSING).
    cancel = await client.post(
        f"/api/v1/seller-orders/{seller_order['id']}/cancel",
        json={"reasonCode": "OUT_OF_STOCK", "internalComments": "Damaged in storage."},
        headers=pharmacist_headers,
    )
    assert cancel.status_code == 200, cancel.text
    steps = cancel.json()["data"]["cancellation"]["compensationPlan"]["steps"]
    assert any(step["step"] == "RELEASE_PRESCRIPTION_CLAIM" for step in steps)

    async with session_factory() as session:
        released = (
            await session.execute(
                select(PrescriptionItemBalance).where(
                    PrescriptionItemBalance.prescription_item_id == placed["prescription_item_id"]
                )
            )
        ).scalar_one()
        # Back to fully available — the patient can have this dispensed
        # somewhere else.
        assert Decimal(str(released.active_claimed_quantity)) == Decimal("0")
        assert Decimal(str(released.net_dispensed_quantity)) == Decimal("0")
        claim = (
            await session.execute(
                select(PrescriptionDispenseClaim).where(
                    PrescriptionDispenseClaim.prescription_id == placed["prescription_id"]
                )
            )
        ).scalar_one()
        assert claim.status == "RELEASED"

    allocations = (
        await client.get(f"/api/v1/orders/{order['orderId']}/prescription-allocations", headers=headers)
    ).json()["data"]["allocations"]
    assert allocations[0]["status"] == "RELEASED"


async def test_scheduled_task_expires_a_prescription_order_no_pharmacist_answered(client, session_factory):
    customer_id, headers = await _customer_headers(session_factory, email="rxbuyer10@example.com")
    placed = await _place_prescription_order(
        client, session_factory, headers, customer_id=customer_id, email_prefix="rx10", quantity="4"
    )
    order = placed["order"]
    seller_order = order["sellerOrders"][0]

    from sqlalchemy import select

    from app.modules.orders.domain.models import OrderPrescriptionAllocation, SellerOrder
    from app.modules.pharmacies.domain.models import PharmacyInventoryBalance

    # Wind the pharmacist's clock past its deadline.
    async with session_factory() as session:
        row = (
            await session.execute(select(SellerOrder).where(SellerOrder.id == uuid.UUID(seller_order["id"])))
        ).scalar_one()
        row.action_deadline = datetime.datetime.now(datetime.UTC) - datetime.timedelta(minutes=5)
        await session.commit()

    from app.modules.orders.application import scheduled_tasks

    counts = await scheduled_tasks.run_once()
    assert counts["unanswered_seller_orders_expired"] == 1

    async with session_factory() as session:
        row = (
            await session.execute(select(SellerOrder).where(SellerOrder.id == uuid.UUID(seller_order["id"])))
        ).scalar_one()
        assert row.commercial_status == "EXPIRED"
        assert row.inventory_status == "RELEASED"
        assert row.prescription_status == "EXPIRED"
        balance = (
            await session.execute(
                select(PharmacyInventoryBalance).where(PharmacyInventoryBalance.listing_id == placed["listing_id"])
            )
        ).scalar_one()
        assert balance.reserved_quantity == Decimal("0")
        allocation = (
            await session.execute(
                select(OrderPrescriptionAllocation).where(
                    OrderPrescriptionAllocation.seller_order_id == uuid.UUID(seller_order["id"])
                )
            )
        ).scalar_one()
        assert allocation.status == "EXPIRED"

    # Idempotent: a second tick finds nothing left to expire.
    assert (await scheduled_tasks.run_once())["unanswered_seller_orders_expired"] == 0


async def test_accept_is_not_available_for_an_otc_order(client, session_factory):
    customer_id, headers = await _customer_headers(session_factory, email="rxbuyer11@example.com")
    pharmacy_id, _, listing_id = await _bootstrap_pharmacy_with_listing(session_factory, owner_user_id=customer_id)
    order = await _place_order(client, headers, listing_id, quantity="1")
    seller_order = order["sellerOrders"][0]
    pharmacist_headers = await _pharmacist_headers(
        session_factory, pharmacy_id=pharmacy_id, email="rxpharm11@example.com"
    )

    resp = await client.post(
        f"/api/v1/seller-orders/{seller_order['id']}/accept",
        json={"patientIdentityConfirmed": True, "signatureConfirmed": True, "pharmacistAttestation": True},
        headers=pharmacist_headers,
    )
    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "SELLER_ORDER_ACTION_NOT_ALLOWED"
    assert resp.json()["error"]["details"]["allowedFrom"] == ["AWAITING_SELLER"]


# --- Outbox delivery (P1-3) ---------------------------------------------------
#
# `_deliver` was `return None` until 2026-08-01: rows were marked PROCESSED and
# no customer was ever notified. These assert the notification actually reaches
# the mock adapter, so a regression to a silent dispatcher fails the suite.


async def test_outbox_delivers_order_placed_notification_to_the_customer(client, session_factory):
    from app.core.notifications import get_email_adapter
    from app.modules.orders.application.outbox_dispatcher import dispatch_once

    customer_id, headers = await _customer_headers(session_factory, email="notify-placed@example.com")
    _, _, listing_id = await _bootstrap_pharmacy_with_listing(
        session_factory, owner_user_id=customer_id, unit_price="30.00"
    )
    order = await _place_order(client, headers, listing_id, quantity="2")

    sent_before = len(get_email_adapter().sent)
    processed = await dispatch_once()
    assert processed > 0

    delivered = get_email_adapter().sent[sent_before:]
    placed = [m for m in delivered if m.template_code == "ORDER_PLACED"]
    assert placed, f"no ORDER_PLACED email delivered; got {[m.template_code for m in delivered]}"
    assert placed[0].destination == "notify-placed@example.com"
    assert placed[0].parameters["orderNumber"] == order["orderNumber"]


async def test_outbox_resolves_the_customer_from_a_seller_order_only_payload(client, session_factory):
    """`SellerOrderConfirmed` carries no `orderId`/`customerUserId` — the
    dispatcher has to walk seller_order -> order -> customer to address it.
    """
    from app.core.notifications import get_email_adapter
    from app.modules.orders.application.outbox_dispatcher import dispatch_once

    customer_id, headers = await _customer_headers(session_factory, email="notify-confirmed@example.com")
    _, _, listing_id = await _bootstrap_pharmacy_with_listing(
        session_factory, owner_user_id=customer_id, unit_price="30.00"
    )
    order = await _place_order(client, headers, listing_id, quantity="2")
    seller_order = order["sellerOrders"][0]

    await _pay_for(
        client,
        headers,
        session_factory,
        order,
        seller_order,
        amount="60.00",
        email="notify-confirmed-admin@example.com",
    )

    sent_before = len(get_email_adapter().sent)
    await dispatch_once()

    delivered = get_email_adapter().sent[sent_before:]
    confirmed = [m for m in delivered if m.template_code == "ORDER_CONFIRMED"]
    assert confirmed, f"no ORDER_CONFIRMED email delivered; got {[m.template_code for m in delivered]}"
    assert confirmed[0].destination == "notify-confirmed@example.com"


async def test_outbox_stays_silent_for_audit_only_events(client, session_factory):
    """`OrderCheckoutCreated` has no customer-facing template — it must be
    processed successfully without sending anything.
    """
    from app.core.notifications import get_email_adapter
    from app.modules.orders.application.outbox_dispatcher import dispatch_once

    customer_id, headers = await _customer_headers(session_factory, email="notify-silent@example.com")
    _, _, listing_id = await _bootstrap_pharmacy_with_listing(
        session_factory, owner_user_id=customer_id, unit_price="30.00"
    )
    create_resp = await client.post("/api/v1/order-checkouts", json=_checkout_request(listing_id), headers=headers)
    assert create_resp.status_code == 200, create_resp.text

    sent_before = len(get_email_adapter().sent)
    await dispatch_once()

    delivered = [m for m in get_email_adapter().sent[sent_before:] if m.destination == "notify-silent@example.com"]
    assert delivered == []


# --- ALL_OR_NOTHING checkout mode -------------------------------------------


async def _reserved_quantity(session_factory, listing_id) -> Decimal:
    from app.modules.pharmacies.domain.models import PharmacyInventoryBalance

    async with session_factory() as session:
        balance = await session.get(PharmacyInventoryBalance, listing_id)
        return Decimal(str(balance.reserved_quantity))


async def test_all_or_nothing_checkout_places_every_seller_order(client, session_factory):
    customer_id, headers = await _customer_headers(session_factory, email="aon1@example.com")
    _, branch_a, listing_a = await _bootstrap_pharmacy_with_listing(
        session_factory, owner_user_id=customer_id, unit_price="20.00"
    )
    _, branch_b, listing_b = await _bootstrap_pharmacy_with_listing(
        session_factory, owner_user_id=customer_id, unit_price="30.00"
    )

    body = {
        "countryCode": "MZ",
        "currency": "MZN",
        "checkoutMode": "ALL_OR_NOTHING",
        "items": [
            {"listingId": str(listing_a), "quantity": "1", "fulfilmentMode": "COLLECTION"},
            {"listingId": str(listing_b), "quantity": "2", "fulfilmentMode": "COLLECTION"},
        ],
    }
    create_resp = await client.post("/api/v1/order-checkouts", json=body, headers=headers)
    assert create_resp.status_code == 200, create_resp.text
    checkout = create_resp.json()["data"]
    assert checkout["checkoutMode"] == "ALL_OR_NOTHING"

    submit_resp = await client.post(f"/api/v1/order-checkouts/{checkout['id']}/submit", headers=headers)
    assert submit_resp.status_code == 200, submit_resp.text
    order = submit_resp.json()["data"]
    assert {so["branchId"] for so in order["sellerOrders"]} == {str(branch_a), str(branch_b)}
    assert {so["commercialStatus"] for so in order["sellerOrders"]} == {"AWAITING_PAYMENT"}


async def test_all_or_nothing_places_nothing_when_one_seller_cannot_be_stocked(client, session_factory):
    """The mode's whole point: BEST_EFFORT would place branch A and record
    branch B as REJECTED. ALL_OR_NOTHING must place neither, and must not
    leave A's stock reserved for an order that does not exist.
    """
    customer_id, headers = await _customer_headers(session_factory, email="aon2@example.com")
    _, _, listing_a = await _bootstrap_pharmacy_with_listing(
        session_factory, owner_user_id=customer_id, unit_price="20.00", stock_on_hand="100"
    )
    _, _, listing_b = await _bootstrap_pharmacy_with_listing(
        session_factory, owner_user_id=customer_id, unit_price="30.00", stock_on_hand="1"
    )

    body = {
        "countryCode": "MZ",
        "currency": "MZN",
        "checkoutMode": "ALL_OR_NOTHING",
        "items": [
            {"listingId": str(listing_a), "quantity": "2", "fulfilmentMode": "COLLECTION"},
            {"listingId": str(listing_b), "quantity": "5", "fulfilmentMode": "COLLECTION"},
        ],
    }
    create_resp = await client.post("/api/v1/order-checkouts", json=body, headers=headers)
    assert create_resp.status_code == 200, create_resp.text
    checkout = create_resp.json()["data"]

    submit_resp = await client.post(f"/api/v1/order-checkouts/{checkout['id']}/submit", headers=headers)
    assert submit_resp.status_code == 409, submit_resp.text
    assert submit_resp.json()["error"]["code"] == "ORDER_CHECKOUT_ALL_OR_NOTHING_UNAVAILABLE"

    # No order at all, and the healthy branch's stock is back on the shelf —
    # `get_db` commits on an expected `AppError`, so the release has to be
    # explicit rather than relying on a rollback.
    orders = await client.get("/api/v1/orders/me", headers=headers)
    assert orders.json()["data"]["meta"]["total"] == 0
    assert await _reserved_quantity(session_factory, listing_a) == Decimal("0")
    assert await _reserved_quantity(session_factory, listing_b) == Decimal("0")

    # The checkout survives, so the customer can adjust and retry.
    fetched = await client.get(f"/api/v1/order-checkouts/{checkout['id']}", headers=headers)
    assert fetched.status_code == 200, fetched.text
    assert fetched.json()["data"]["status"] in {"READY", "ACTION_REQUIRED"}


async def test_all_or_nothing_refuses_to_place_while_any_line_is_unplaceable(client, session_factory):
    """A prescription-required line with nothing attached is silently dropped
    under BEST_EFFORT. Dropping it here would hand the customer a partial
    basket, which is exactly what the mode forbids."""
    customer_id, headers = await _customer_headers(session_factory, email="aon3@example.com")
    _, _, listing_otc = await _bootstrap_pharmacy_with_listing(session_factory, owner_user_id=customer_id)
    _, _, listing_pom = await _bootstrap_pharmacy_with_listing(
        session_factory, owner_user_id=customer_id, prescription_classification="PRESCRIPTION_ONLY"
    )

    body = {
        "countryCode": "MZ",
        "currency": "MZN",
        "checkoutMode": "ALL_OR_NOTHING",
        "items": [
            {"listingId": str(listing_otc), "quantity": "1", "fulfilmentMode": "COLLECTION"},
            {"listingId": str(listing_pom), "quantity": "1", "fulfilmentMode": "COLLECTION"},
        ],
    }
    create_resp = await client.post("/api/v1/order-checkouts", json=body, headers=headers)
    assert create_resp.status_code == 200, create_resp.text
    checkout = create_resp.json()["data"]
    assert checkout["status"] == "ACTION_REQUIRED"

    submit_resp = await client.post(f"/api/v1/order-checkouts/{checkout['id']}/submit", headers=headers)
    assert submit_resp.status_code == 409, submit_resp.text
    assert submit_resp.json()["error"]["code"] == "ORDER_CHECKOUT_ALL_OR_NOTHING_UNAVAILABLE"
    assert await _reserved_quantity(session_factory, listing_otc) == Decimal("0")


async def test_unknown_checkout_mode_is_still_rejected(client, session_factory):
    customer_id, headers = await _customer_headers(session_factory, email="aon4@example.com")
    _, _, listing_id = await _bootstrap_pharmacy_with_listing(session_factory, owner_user_id=customer_id)

    body = _checkout_request(listing_id) | {"checkoutMode": "SOMETHING_ELSE"}
    resp = await client.post("/api/v1/order-checkouts", json=body, headers=headers)
    assert resp.status_code == 422, resp.text
    assert resp.json()["error"]["code"] == "ORDER_CHECKOUT_MODE_NOT_SUPPORTED"
