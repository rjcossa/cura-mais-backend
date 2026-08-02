"""Fulfilment-status derivation from item balances (spec sections 11.4, 14.6).

A pure, deterministic function of the balance counters only — no I/O, no
side effects — following `app.modules.orders.application.parent_status`'s
precedent, so the rule can be unit-tested without persistence and so no
caller has to re-derive it by hand.

It exists because three call sites need the same answer and only one of
them used to compute it: `DispensingService` recalculated properly after
every dispensation and reversal, while `BackOfficeService.unblock_dispensing`
and `RecallService.lift_recall` both assigned `NOT_DISPENSED` unconditionally
— so unblocking a partially-dispensed prescription silently erased the fact
that it had been dispensed at all, and a patient's remaining balance stopped
matching its headline status. The balances themselves were always correct;
only the derived status was wrong.

Read the counters, never the `available_quantity`/`available_fills`
generated columns: a balance mutated earlier in the same transaction has
those columns expired by SQLAlchemy, and touching one outside an awaited
call raises `MissingGreenlet` under async SQLAlchemy (this module's handoff
§2.1.10 documents the bug that taught the codebase this).

An item with no balance row is treated as "not exhausted" rather than
skipped: absence means nothing has been claimed or dispensed against it,
so the prescription cannot be fully dispensed.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol


class BalanceCounters(Protocol):
    """The three base counters every balance row carries.

    A Protocol rather than the ORM class so this function stays free of
    persistence — `PrescriptionItemBalance` satisfies it structurally.
    """

    authorised_quantity: float
    active_claimed_quantity: float
    net_dispensed_quantity: float


def derive_fulfilment_status(balances: Sequence[BalanceCounters | None]) -> str:
    """Return the fulfilment status implied by one prescription's balances.

    `balances` is one entry per **active** item, in any order, `None` where
    the item has no balance row. Callers filter out cancelled/superseded
    items themselves — an inactive item's remaining quantity says nothing
    about whether the prescription is fulfilled.
    """
    any_dispensed = False
    all_exhausted = True

    for balance in balances:
        if balance is None:
            all_exhausted = False
            continue
        net_dispensed = float(balance.net_dispensed_quantity)
        claimed = float(balance.active_claimed_quantity)
        available = float(balance.authorised_quantity) - claimed - net_dispensed
        if net_dispensed > 0:
            any_dispensed = True
        if available > 0 or claimed > 0:
            all_exhausted = False

    if all_exhausted and any_dispensed:
        return "FULLY_DISPENSED"
    if any_dispensed:
        return "PARTIALLY_DISPENSED"
    return "NOT_DISPENSED"
