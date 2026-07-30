"""orders module prescription allocations

Revision ID: 1dd72551861f
Revises: 2b9146a5c674
Create Date: 2026-07-30 19:02:29.664947

Iteration 4 (prescription orders): `order_prescription_allocations` (spec
19.12) plus the two nullable prescription columns on
`order_checkout_items` that let a customer pin a prescribed line to the
prescription line authorising it. Additive on top of Nutrition's
`2b9146a5c674`, which was the shared dev DB's head when this was written.

Two autogenerate artifacts were stripped by hand, both already documented
by every earlier migration in this repo:

- `create_foreign_key('fk_pharmacy_order_inventory_reservation', ...)` on
  `pharmacy_orders` — pre-existing drift in Pharmacies' own dormant schema
  (the model declares the FK with `use_alter=True`; the original Pharmacies
  migration never added it). Not this module's drift to fix.
- `drop_index('ux_nutrition_open_engagement_scope')` — Nutrition's
  hand-written COALESCE partial unique index, which declarative `Index()`
  can't express, so autogenerate proposes dropping it on every run.
  Dropping it would silently disable `NUTRITION_ENGAGEMENT_ALREADY_EXISTS`.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = '1dd72551861f'
down_revision: Union[str, Sequence[str], None] = '2b9146a5c674'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table('order_prescription_allocations',
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('order_id', sa.UUID(), nullable=False),
    sa.Column('seller_order_id', sa.UUID(), nullable=False),
    sa.Column('order_item_id', sa.UUID(), nullable=False),
    sa.Column('prescription_id', sa.UUID(), nullable=False),
    sa.Column('prescription_item_id', sa.UUID(), nullable=False),
    sa.Column('prescription_number', sa.String(length=60), nullable=False),
    sa.Column('access_grant_id', sa.UUID(), nullable=True),
    sa.Column('pharmacy_review_id', sa.UUID(), nullable=True),
    sa.Column('dispense_claim_id', sa.UUID(), nullable=True),
    sa.Column('dispensation_id', sa.UUID(), nullable=True),
    sa.Column('status', sa.String(length=40), nullable=False),
    sa.Column('allocated_quantity', sa.Numeric(precision=18, scale=6), nullable=False),
    sa.Column('dispensed_quantity', sa.Numeric(precision=18, scale=6), nullable=False),
    sa.Column('quantity_unit_code', sa.String(length=80), nullable=False),
    sa.Column('prescription_snapshot', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('version', sa.BigInteger(), nullable=False),
    sa.CheckConstraint("status IN ('PENDING_REVIEW','APPROVED','CLAIMED','DISPENSED','REJECTED','RELEASED','EXPIRED')", name='order_prescription_allocation_status_check'),
    sa.CheckConstraint("status NOT IN ('CLAIMED','DISPENSED') OR dispense_claim_id IS NOT NULL", name='order_prescription_allocation_claim_check'),
    sa.CheckConstraint('allocated_quantity > 0 AND dispensed_quantity >= 0 AND dispensed_quantity <= allocated_quantity', name='order_prescription_allocation_quantity_check'),
    sa.ForeignKeyConstraint(['order_id'], ['orders.id'], ),
    sa.ForeignKeyConstraint(['order_item_id'], ['order_items.id'], ),
    sa.ForeignKeyConstraint(['seller_order_id'], ['seller_orders.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('order_item_id', name='ux_order_prescription_allocation_item')
    )
    op.create_index('ix_order_prescription_allocations_order', 'order_prescription_allocations', ['order_id', 'seller_order_id'], unique=False)
    op.create_index('ix_order_prescription_allocations_prescription', 'order_prescription_allocations', ['prescription_id', 'status'], unique=False)
    op.add_column('order_checkout_items', sa.Column('prescription_id', sa.UUID(), nullable=True))
    op.add_column('order_checkout_items', sa.Column('prescription_item_id', sa.UUID(), nullable=True))
    op.create_check_constraint(
        'checkout_item_prescription_check',
        'order_checkout_items',
        '(prescription_id IS NULL AND prescription_item_id IS NULL) '
        'OR (prescription_id IS NOT NULL AND prescription_item_id IS NOT NULL)',
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_constraint('checkout_item_prescription_check', 'order_checkout_items', type_='check')
    op.drop_column('order_checkout_items', 'prescription_item_id')
    op.drop_column('order_checkout_items', 'prescription_id')
    op.drop_index('ix_order_prescription_allocations_prescription', table_name='order_prescription_allocations')
    op.drop_index('ix_order_prescription_allocations_order', table_name='order_prescription_allocations')
    op.drop_table('order_prescription_allocations')
