"""Prescriptions module integration for Orders (Orders spec section 22.4) —
Iteration 4.

Real adapter constructed fresh per call site with the caller's session,
exactly like `infrastructure/pharmacies_adapter.py`. The difference from
that one is *what* it calls: Pharmacies has no reservation service, so that
adapter writes to Pharmacies' tables directly through Pharmacies' own
repositories. Prescriptions **does** have the whole
grant -> review -> claim -> dispensation machinery already built and tested
(`application/document_access_service.py`, `pharmacy_service.py`,
`dispensing_service.py`), so this adapter drives those *services* rather
than their tables. The quantity/fill arithmetic that keeps a prescription
from being over-dispensed lives in `DispensingService` behind a row lock on
`prescription_item_balances`, and reimplementing it on the Orders side
would mean two writers racing for the same authorised quantity.

Three things worth knowing before changing this:

- **Orders is not a second source of clinical truth.** Every rule about
  whether a prescription may be dispensed — issued, unexpired, not blocked,
  enough authorised quantity left, pharmacist actually assigned to the
  branch — is enforced by Prescriptions and surfaced here as a translated
  `OrderError`. This adapter's own checks (`get_dispensable_prescription`)
  exist only so checkout can fail *early* with a useful message rather than
  at placement.
- **The access grant is created by Orders on the patient's behalf**, at
  placement, for the branch that will fulfil (purpose `DISPENSING`). The
  raw token `grant_access` returns is deliberately discarded: a token exists
  so a pharmacy can present it over HTTP to prove access, and this call is
  already in-process with the patient's own authenticated request. Storing
  it would create a bearer credential nothing needs.
- **A pharmacist, not just any branch staff.** `PharmacyReviewService` and
  `DispensingService` both require `is_pharmacist_authorised`, which checks
  the `PHARMACIST` assignment role specifically. Orders' seller endpoints
  otherwise accept any active staff assignment, so on prescription paths a
  warehouse clerk gets `ORDER_PRESCRIPTION_PHARMACIST_REQUIRED` (403) — that
  is the intended behaviour, not an accident of reuse.
"""

from __future__ import annotations

import datetime
import uuid
from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.modules.orders.domain.exceptions import OrderError
from app.modules.prescriptions.application.dispensing_service import (
    DispensationItemRequest,
    DispenseItemRequest,
    DispensingService,
)
from app.modules.prescriptions.application.document_access_service import DocumentAccessService
from app.modules.prescriptions.application.pharmacy_service import PharmacyReviewService
from app.modules.prescriptions.domain.exceptions import PrescriptionError
from app.modules.prescriptions.infrastructure.pharmacies_adapter import (
    PharmaciesAdapter as PrescriptionsPharmaciesAdapter,
)
from app.modules.prescriptions.infrastructure.repositories import (
    SqlAlchemyAccessGrantRepository,
    SqlAlchemyClarificationRepository,
    SqlAlchemyDispensationItemRepository,
    SqlAlchemyDispensationRepository,
    SqlAlchemyDispensationReversalRepository,
    SqlAlchemyDispenseClaimItemRepository,
    SqlAlchemyDispenseClaimRepository,
    SqlAlchemyDocumentRepository,
    SqlAlchemyItemBalanceRepository,
    SqlAlchemyOutboxRepository,
    SqlAlchemyPharmacyReviewRepository,
    SqlAlchemyPrescriptionItemRepository,
    SqlAlchemyPrescriptionRepository,
    SqlAlchemySignatureRepository,
    SqlAlchemyStatusHistoryRepository,
    SqlAlchemySubstitutionRepository,
)
from app.shared.documents.port import get_document_adapter
from app.shared.medication_catalogue.port import get_medication_catalogue_adapter

_DISPENSABLE_CLINICAL_STATUS = "ISSUED"
_BLOCKED_FULFILMENT_STATUS = "DISPENSING_BLOCKED"
_ACTIVE_ITEM_STATUS = "ACTIVE"


@dataclass(slots=True)
class PrescribedLine:
    """One dispensable line of a prescription, from Orders' point of view."""

    prescription_item_id: uuid.UUID
    medication_catalogue_item_id: uuid.UUID
    authorised_quantity: Decimal
    available_quantity: Decimal
    quantity_unit_code: str
    medication_snapshot: dict


@dataclass(slots=True)
class DispensablePrescription:
    prescription_id: uuid.UUID
    prescription_number: str
    patient_id: uuid.UUID
    expires_at: datetime.datetime | None
    lines: list[PrescribedLine]

    def line_for_medication(self, medication_catalogue_item_id: uuid.UUID) -> PrescribedLine | None:
        for line in self.lines:
            if line.medication_catalogue_item_id == medication_catalogue_item_id:
                return line
        return None

    def line_by_id(self, prescription_item_id: uuid.UUID) -> PrescribedLine | None:
        for line in self.lines:
            if line.prescription_item_id == prescription_item_id:
                return line
        return None


class PrescriptionsAdapter:
    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self._settings = settings
        self._prescriptions = SqlAlchemyPrescriptionRepository(session)
        self._items = SqlAlchemyPrescriptionItemRepository(session)
        self._balances = SqlAlchemyItemBalanceRepository(session)
        self._grants = SqlAlchemyAccessGrantRepository(session)
        self._reviews = SqlAlchemyPharmacyReviewRepository(session)
        self._claims = SqlAlchemyDispenseClaimRepository(session)
        outbox = SqlAlchemyOutboxRepository(session)
        pharmacies = PrescriptionsPharmaciesAdapter(session)

        self._access = DocumentAccessService(
            self._prescriptions,
            SqlAlchemyDocumentRepository(session),
            self._grants,
            outbox,
            get_document_adapter(),
            settings,
        )
        self._review_service = PharmacyReviewService(
            self._prescriptions,
            self._items,
            self._balances,
            self._grants,
            # `PharmacyReviewService` takes this for its token-presenting
            # `verify` path, which Orders never calls — this adapter is
            # already in-process on the patient's own request.
            SqlAlchemySignatureRepository(session),
            self._reviews,
            SqlAlchemyClarificationRepository(session),
            SqlAlchemySubstitutionRepository(session),
            get_medication_catalogue_adapter(),
            SqlAlchemyStatusHistoryRepository(session),
            outbox,
            pharmacies,
            settings,
        )
        self._dispensing = DispensingService(
            self._prescriptions,
            self._items,
            self._balances,
            self._reviews,
            self._grants,
            SqlAlchemySubstitutionRepository(session),
            self._claims,
            SqlAlchemyDispenseClaimItemRepository(session),
            SqlAlchemyDispensationRepository(session),
            SqlAlchemyDispensationItemRepository(session),
            SqlAlchemyDispensationReversalRepository(session),
            SqlAlchemyStatusHistoryRepository(session),
            outbox,
            pharmacies,
            settings,
        )
        self._pharmacies = pharmacies

    # --- reads ---------------------------------------------------------------

    async def get_dispensable_prescription(
        self, prescription_id: uuid.UUID, *, patient_id: uuid.UUID, now: datetime.datetime
    ) -> DispensablePrescription:
        """Resolves a prescription the given patient owns and that is
        dispensable *right now*, with per-line remaining quantities.

        A prescription belonging to somebody else raises the same
        `ORDER_PRESCRIPTION_NOT_FOUND` (404) as one that doesn't exist —
        spec 26's "404 for inaccessible resources to avoid enumeration",
        and the same rule Prescriptions' own patient-facing reads apply.

        Remaining quantity is computed from the balance's base counters
        (`authorised - active_claimed - net_dispensed`) rather than read
        from the `available_quantity` generated column, matching
        `DispensingService`'s own reason for doing so: a balance already
        mutated in this transaction has that column expired, and touching it
        would trigger a lazy load outside an awaited call.
        """
        prescription = await self._prescriptions.get_by_id(prescription_id)
        if prescription is None or prescription.patient_id != patient_id or prescription.deleted_at is not None:
            raise OrderError.for_code("ORDER_PRESCRIPTION_NOT_FOUND")
        if prescription.clinical_status != _DISPENSABLE_CLINICAL_STATUS:
            raise OrderError.for_code(
                "ORDER_PRESCRIPTION_NOT_DISPENSABLE", details={"clinicalStatus": prescription.clinical_status}
            )
        if prescription.fulfilment_status == _BLOCKED_FULFILMENT_STATUS:
            raise OrderError.for_code(
                "ORDER_PRESCRIPTION_NOT_DISPENSABLE", details={"fulfilmentStatus": prescription.fulfilment_status}
            )
        if prescription.expires_at is not None and prescription.expires_at <= now:
            raise OrderError.for_code(
                "ORDER_PRESCRIPTION_NOT_DISPENSABLE", details={"expiresAt": prescription.expires_at.isoformat()}
            )

        lines: list[PrescribedLine] = []
        for item in await self._items.list_for_prescription(prescription_id):
            if item.item_status != _ACTIVE_ITEM_STATUS:
                continue
            balance = await self._balances.get_for_item(item.id)
            if balance is None:
                available = Decimal(str(item.authorised_quantity))
            else:
                available = (
                    Decimal(str(balance.authorised_quantity))
                    - Decimal(str(balance.active_claimed_quantity))
                    - Decimal(str(balance.net_dispensed_quantity))
                )
            lines.append(
                PrescribedLine(
                    prescription_item_id=item.id,
                    medication_catalogue_item_id=item.medication_catalogue_item_id,
                    authorised_quantity=Decimal(str(item.authorised_quantity)),
                    available_quantity=available,
                    quantity_unit_code=item.quantity_unit_code,
                    medication_snapshot=item.medication_snapshot,
                )
            )

        return DispensablePrescription(
            prescription_id=prescription.id,
            prescription_number=prescription.prescription_number,
            patient_id=prescription.patient_id,
            expires_at=prescription.expires_at,
            lines=lines,
        )

    async def is_pharmacist(self, user_id: uuid.UUID, *, pharmacy_id: uuid.UUID, branch_id: uuid.UUID) -> bool:
        return await self._pharmacies.is_pharmacist_authorised(user_id, pharmacy_id=pharmacy_id, branch_id=branch_id)

    # --- writes --------------------------------------------------------------

    async def grant_dispensing_access(
        self,
        prescription_id: uuid.UUID,
        *,
        patient_id: uuid.UUID,
        pharmacy_id: uuid.UUID,
        branch_id: uuid.UUID,
        now: datetime.datetime,
    ) -> uuid.UUID:
        """Creates the `DISPENSING` access grant placement needs, and returns
        just its id — see the module docstring for why the raw token is
        dropped on the floor.

        The requested expiry is the module's own configured maximum
        (`prescription_access_grant_max_hours`), which `grant_access` clamps
        anyway. Anything shorter would risk the grant lapsing before the
        pharmacist gets to the queue, and the grant is scoped to one
        prescription, one pharmacy, and one branch regardless.

        Errors are translated even though checkout already validated the
        prescription: attachment and placement are separate requests, and a
        prescription cancelled or expired in between must surface as an
        Orders error, not as Prescriptions' vocabulary leaking out of an
        Orders endpoint.
        """
        with _translated_prescription_errors():
            grant, _raw_token = await self._access.grant_access(
                prescription_id,
                patient_id=patient_id,
                pharmacy_id=pharmacy_id,
                pharmacy_branch_id=branch_id,
                purpose="DISPENSING",
                expires_at=now + datetime.timedelta(hours=self._settings.prescription_access_grant_max_hours),
                now=now,
            )
        return grant.id

    async def review_and_approve(
        self,
        prescription_id: uuid.UUID,
        *,
        access_grant_id: uuid.UUID,
        pharmacy_id: uuid.UUID,
        branch_id: uuid.UUID,
        pharmacist_user_id: uuid.UUID,
        patient_identity_confirmed: bool,
        signature_confirmed: bool,
        comments: str | None,
        now: datetime.datetime,
    ) -> uuid.UUID:
        """The pharmacist's acceptance of a prescription seller order,
        recorded in Prescriptions as a real `PrescriptionPharmacyReview`.

        Opened and approved in one call because Orders exposes one decision
        point (`POST /seller-orders/{id}/accept`), not the two-step
        start-then-decide flow Prescriptions' own pharmacy API offers. A
        pharmacist who wants to open a review, request clarification, and
        decide later uses Prescriptions' own endpoints; this path is for the
        case where the decision is being made now, as part of accepting the
        order.
        """
        with _translated_prescription_errors():
            review = await self._review_service.create_review(
                prescription_id,
                access_grant_id=access_grant_id,
                pharmacy_id=pharmacy_id,
                pharmacy_branch_id=branch_id,
                pharmacist_user_id=pharmacist_user_id,
                patient_identity_confirmed=patient_identity_confirmed,
                signature_confirmed=signature_confirmed,
                now=now,
            )
            await self._review_service.approve_review(
                review.id,
                pharmacist_user_id=pharmacist_user_id,
                comments=comments,
                pharmacist_attestation=True,
                now=now,
            )
        return review.id

    async def reject_review(
        self,
        review_id: uuid.UUID,
        *,
        pharmacist_user_id: uuid.UUID,
        reason_code: str,
        comments: str | None,
        now: datetime.datetime,
    ) -> None:
        with _translated_prescription_errors():
            await self._review_service.reject_review(
                review_id,
                pharmacist_user_id=pharmacist_user_id,
                reason_code=reason_code,
                comments=comments,
                now=now,
            )

    async def claim(
        self,
        prescription_id: uuid.UUID,
        *,
        review_id: uuid.UUID,
        seller_order_id: uuid.UUID,
        pharmacy_id: uuid.UUID,
        branch_id: uuid.UUID,
        pharmacist_user_id: uuid.UUID,
        lines: list[tuple[uuid.UUID, Decimal, str]],
        now: datetime.datetime,
    ) -> uuid.UUID:
        """Reserves the prescribed quantities for this seller order.

        `pharmacy_order_id` on the claim is set to the *seller order* id —
        Prescriptions' column predates Orders and was named for Pharmacies'
        own dormant `pharmacy_orders` table, but it is an opaque UUID to
        Prescriptions, and the seller order is genuinely the fulfilling
        order here. Same class of naming wart as the Payments mock's
        `appointment_id` parameter (see `application/payment_service.py`).

        The claim's TTL is the module's configured maximum rather than its
        shorter default: a pharmacy claim made at counter-side dispensing
        lives for minutes, but one made when picking starts has to survive
        until the customer actually turns up to collect.
        """
        with _translated_prescription_errors("ORDER_PRESCRIPTION_CLAIM_FAILED"):
            claim = await self._dispensing.create_dispense_claim(
                prescription_id,
                review_id=review_id,
                pharmacy_order_id=seller_order_id,
                pharmacy_id=pharmacy_id,
                pharmacy_branch_id=branch_id,
                pharmacist_user_id=pharmacist_user_id,
                expires_in_seconds=self._settings.prescription_dispense_claim_max_seconds,
                items=[
                    DispenseItemRequest(
                        prescription_item_id=item_id,
                        quantity=float(quantity),
                        quantity_unit_code=unit_code,
                        substitution_request_id=None,
                    )
                    for item_id, quantity, unit_code in lines
                ],
                idempotency_key=f"order:{seller_order_id}",
                now=now,
            )
        return claim.id

    async def release_claim(self, claim_id: uuid.UUID, *, pharmacy_id: uuid.UUID, now: datetime.datetime) -> bool:
        """Returns the claimed quantities to the prescription's available
        balance. Returns `False` instead of raising when the claim is
        already gone (consumed, released, or expired), because every caller
        is a compensation path where "already unwound" is a success, not a
        conflict.
        """
        claim = await self._claims.get_by_id(claim_id)
        if claim is None or claim.status != "ACTIVE":
            return False
        await self._dispensing.release_dispense_claim(claim_id, pharmacy_id=pharmacy_id, now=now)
        return True

    async def record_dispensation(
        self,
        prescription_id: uuid.UUID,
        *,
        claim_id: uuid.UUID,
        seller_order_id: uuid.UUID,
        pharmacy_id: uuid.UUID,
        branch_id: uuid.UUID,
        pharmacist_user_id: uuid.UUID,
        lines: list[tuple[uuid.UUID, uuid.UUID, Decimal, str]],
        now: datetime.datetime,
    ) -> uuid.UUID:
        """Consumes the claim at handover. Quantities must match the claim
        exactly — `DispensingService` enforces that, and Orders never claims
        a different quantity than it sells, so the two agree by construction.
        """
        with _translated_prescription_errors("ORDER_PRESCRIPTION_DISPENSATION_FAILED"):
            dispensation = await self._dispensing.record_dispensation(
                prescription_id,
                dispense_claim_id=claim_id,
                pharmacy_order_id=seller_order_id,
                pharmacy_id=pharmacy_id,
                pharmacy_branch_id=branch_id,
                pharmacist_user_id=pharmacist_user_id,
                fulfilment_mode="COLLECTION",
                dispensed_at=now,
                pharmacist_attestation=True,
                items=[
                    DispensationItemRequest(
                        prescription_item_id=item_id,
                        dispensed_medication_catalogue_item_id=medication_id,
                        quantity=float(quantity),
                        quantity_unit_code=unit_code,
                        batch_number=None,
                        product_expiry_date=None,
                        substitution_request_id=None,
                    )
                    for item_id, medication_id, quantity, unit_code in lines
                ],
                idempotency_key=f"order:{seller_order_id}",
                now=now,
            )
        return dispensation.id


class _translated_prescription_errors:  # noqa: N801 — context manager, used lowercase like `contextlib` helpers
    """Re-raises a `PrescriptionError` as an `OrderError` so a caller of an
    Orders endpoint never sees another module's error vocabulary.

    The one code that is *not* flattened is the pharmacist-authorisation
    failure: "you are not a pharmacist at this branch" is a 403 the caller
    can act on, and collapsing it into a generic 409 would tell a warehouse
    clerk their order is in the wrong state rather than that they are the
    wrong person. Everything else keeps the original code and message in
    `details` so support can trace it without Orders having to mirror
    Prescriptions' whole registry.
    """

    def __init__(self, fallback_code: str = "ORDER_PRESCRIPTION_NOT_DISPENSABLE") -> None:
        self._fallback_code = fallback_code

    def __enter__(self) -> None:
        return None

    def __exit__(self, exc_type, exc, traceback) -> bool:
        if exc_type is None or not isinstance(exc, PrescriptionError):
            return False
        if exc.code == "PRESCRIPTION_PHARMACIST_NOT_AUTHORISED":
            raise OrderError.for_code("ORDER_PRESCRIPTION_PHARMACIST_REQUIRED") from exc
        raise OrderError.for_code(
            self._fallback_code, details={"prescriptionErrorCode": exc.code, "prescriptionMessage": exc.message}
        ) from exc
