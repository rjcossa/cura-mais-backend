"""Shared read-model -> response-DTO conversion helpers, used by more than
one Prescriptions route file — same convention `app.modules.nutrition.api.dto`
and `app.modules.orders.api.dto` already establish.

The fulfilment history is served to three audiences (patient, pharmacy,
back office) whose payloads differ only in *which dispensations* the query
service was asked for, never in shape. Converting in one place keeps them
from drifting apart into three slightly different notions of "remaining".
"""

from __future__ import annotations

from app.modules.prescriptions.application.fulfilment_query_service import FulfilmentHistory
from app.modules.prescriptions.application.schemas import (
    FulfilmentDispensationItemOut,
    FulfilmentDispensationOut,
    FulfilmentHistoryOut,
    FulfilmentItemOut,
)


def fulfilment_history_out(history: FulfilmentHistory) -> dict:
    out = FulfilmentHistoryOut(
        prescription_id=history.prescription_id,
        prescription_number=history.prescription_number,
        fulfilment_status=history.fulfilment_status,
        items=[
            FulfilmentItemOut(
                prescription_item_id=item.prescription_item_id,
                medication_snapshot=item.medication_snapshot,
                item_status=item.item_status,
                quantity_unit_code=item.quantity_unit_code,
                authorised_quantity=item.authorised_quantity,
                dispensed_quantity=item.dispensed_quantity,
                claimed_quantity=item.claimed_quantity,
                remaining_quantity=item.remaining_quantity,
                authorised_fills=item.authorised_fills,
                consumed_fills=item.consumed_fills,
                remaining_fills=item.remaining_fills,
            )
            for item in history.items
        ],
        dispensations=[
            FulfilmentDispensationOut(
                id=dispensation.id,
                dispensation_number=dispensation.dispensation_number,
                pharmacy_id=dispensation.pharmacy_id,
                pharmacy_branch_id=dispensation.pharmacy_branch_id,
                fulfilment_mode=dispensation.fulfilment_mode,
                dispensed_at=dispensation.dispensed_at,
                items=[
                    FulfilmentDispensationItemOut(
                        id=line.id,
                        prescription_item_id=line.prescription_item_id,
                        dispensed_medication_snapshot=line.dispensed_medication_snapshot,
                        dispensed_quantity=line.dispensed_quantity,
                        quantity_unit_code=line.quantity_unit_code,
                        reversed_quantity=line.reversed_quantity,
                        net_quantity=line.net_quantity,
                        batch_number=line.batch_number,
                        substituted=line.substituted,
                    )
                    for line in dispensation.items
                ],
            )
            for dispensation in history.dispensations
        ],
    )
    return out.model_dump(by_alias=True, mode="json")
