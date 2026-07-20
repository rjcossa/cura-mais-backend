"""Payments module port (Appointments spec sections 15, 18.4, 26.3, 29.5)
and a mock adapter standing in for it.

The Payments module (checkout, payment-provider integration, refunds)
doesn't exist yet as a real module — same rationale as
`app.shared.documents.port`: a narrow interface the real implementation
will satisfy later, with an in-memory mock behind it now so Appointments
can be built and tested end-to-end today.

**What's simplified in the mock:** a real payment gateway confirms or
fails a payment asynchronously via a webhook, which would land on a
command Appointments exposes for other modules (mirroring how
Onboarding's approval reacts to the mocked Provider/Institution ports).
Since there's no real gateway to ever call that webhook, this mock never
transitions a payment's status on its own —
`app.modules.appointments.application.payment_event_service.PaymentEventService`
is invoked directly instead, either by tests or by the back-office
"simulate payment outcome" endpoint (`api/backoffice_routes.py`), which
stands in for the missing webhook the same way Providers' affiliation
confirm/reject stands in for the missing Institution module.
"""

from __future__ import annotations

import datetime
import uuid
from dataclasses import dataclass
from typing import Protocol


@dataclass(slots=True)
class PaymentIntentResult:
    payment_reference: str
    checkout_url: str
    expires_at: datetime.datetime


@dataclass(slots=True)
class PaymentRecord:
    payment_reference: str
    appointment_id: uuid.UUID
    payer_user_id: uuid.UUID
    amount: float
    currency: str
    status: str = "PENDING"  # PENDING | PAID | FAILED | REFUNDED | PARTIALLY_REFUNDED


class PaymentPort(Protocol):
    async def request_payment(
        self,
        *,
        appointment_id: uuid.UUID,
        payer_user_id: uuid.UUID,
        amount: float,
        currency: str,
        deadline: datetime.datetime,
        idempotency_reference: str,
    ) -> PaymentIntentResult: ...

    async def request_refund(self, *, payment_reference: str, amount: float, reason: str) -> str:
        """Returns a refund reference."""
        ...

    async def request_adjustment(self, *, payment_reference: str, new_amount: float, currency: str) -> None: ...

    async def get_payment_status(self, payment_reference: str) -> str | None: ...


class MockPaymentAdapter:
    """In-memory stand-in for the Payments module. Process-lifetime only —
    fine for local development and tests, since no real money ever moves.
    """

    def __init__(self) -> None:
        self.payments: dict[str, PaymentRecord] = {}
        self._counter = 0

    async def request_payment(
        self,
        *,
        appointment_id: uuid.UUID,
        payer_user_id: uuid.UUID,
        amount: float,
        currency: str,
        deadline: datetime.datetime,
        idempotency_reference: str,
    ) -> PaymentIntentResult:
        reference = f"PAY-{idempotency_reference}"
        self.payments[reference] = PaymentRecord(
            payment_reference=reference,
            appointment_id=appointment_id,
            payer_user_id=payer_user_id,
            amount=amount,
            currency=currency,
        )
        return PaymentIntentResult(
            payment_reference=reference,
            checkout_url=f"https://mock-payments.local/checkout/{reference}",
            expires_at=deadline,
        )

    async def request_refund(self, *, payment_reference: str, amount: float, reason: str) -> str:
        record = self.payments.get(payment_reference)
        if record is not None:
            record.status = "REFUNDED" if amount >= record.amount else "PARTIALLY_REFUNDED"
        self._counter += 1
        return f"REFUND-{payment_reference}-{self._counter}"

    async def request_adjustment(self, *, payment_reference: str, new_amount: float, currency: str) -> None:
        record = self.payments.get(payment_reference)
        if record is not None:
            record.amount = new_amount
            record.currency = currency

    async def get_payment_status(self, payment_reference: str) -> str | None:
        record = self.payments.get(payment_reference)
        return record.status if record else None


_adapter: MockPaymentAdapter | None = None


def get_payment_adapter() -> PaymentPort:
    global _adapter
    if _adapter is None:
        _adapter = MockPaymentAdapter()
    return _adapter
