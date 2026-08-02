"""pharmacy order inventory reservation fk

Revision ID: c4b1e07a92f3
Revises: f371c684b2d4
Create Date: 2026-08-01 19:12:00.000000

Pays off long-standing schema drift in Pharmacies' dormant cart/order tables.

`PharmacyOrder.inventory_reservation_id` has always declared
`ForeignKey(..., use_alter=True, name='fk_pharmacy_order_inventory_reservation')`
because `pharmacy_orders` and `pharmacy_inventory_reservations` reference each
other circularly (spec 22.19's closing `ALTER TABLE`) — but the original
Pharmacies migration never emitted the matching `op.create_foreign_key`. The
constraint therefore existed in the model and not in the database, so every
`--autogenerate` run proposed creating it, and three separate migrations
(Orders x2, Nutrition x1) each stripped the proposal by hand.

This migration creates the constraint for real, which:

- makes `alembic check` pass, so it can become a CI gate;
- removes the recurring hand-strip tax from every future migration;
- restores the referential guarantee the model always claimed.

Safe to apply: both tables are dormant (no repository or service writes to
them — they are superseded by the Orders module), so there are no rows that
could violate the new constraint. See the "Dormant, Orders-superseded tables"
section in `app/modules/pharmacies/domain/models.py` before building on them.
"""
from typing import Sequence, Union

from alembic import op

# revision identifiers, used by Alembic.
revision: str = 'c4b1e07a92f3'
down_revision: Union[str, Sequence[str], None] = 'f371c684b2d4'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_foreign_key(
        'fk_pharmacy_order_inventory_reservation',
        'pharmacy_orders',
        'pharmacy_inventory_reservations',
        ['inventory_reservation_id'],
        ['id'],
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_constraint(
        'fk_pharmacy_order_inventory_reservation',
        'pharmacy_orders',
        type_='foreignkey',
    )
