"""nutrition recipe templates versions ingredients

Revision ID: f371c684b2d4
Revises: 1dd72551861f
Create Date: 2026-07-30 19:38:47.034629

Iteration 3's recipe half: `nutrition_recipe_templates`,
`nutrition_recipe_versions`, and `nutrition_recipe_ingredients` (spec 15,
23.9), plus the `nutrition_recipe_number_seq` sequence the business-number
generator reads with `nextval()` — added by hand below, since autogenerate
never emits sequence DDL (same as this module's engagement/assessment
sequences in `10a93276c24b`).

The same two autogenerate artifacts every migration in this repo has to
strip were removed by hand again:

- `create_foreign_key('fk_pharmacy_order_inventory_reservation', ...)` on
  `pharmacy_orders` — pre-existing drift in Pharmacies' own dormant schema,
  not this module's to fix.
- `drop_index('ux_nutrition_open_engagement_scope')` — this module's own
  hand-written COALESCE partial unique index, which declarative `Index()`
  can't express, so autogenerate proposes dropping it every run. Dropping
  it would silently disable `NUTRITION_ENGAGEMENT_ALREADY_EXISTS`.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = 'f371c684b2d4'
down_revision: Union[str, Sequence[str], None] = '1dd72551861f'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.execute("CREATE SEQUENCE IF NOT EXISTS nutrition_recipe_number_seq START 1")
    op.create_table('nutrition_recipe_templates',
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('recipe_number', sa.String(length=60), nullable=False),
    sa.Column('owner_provider_id', sa.UUID(), nullable=False),
    sa.Column('owner_user_id', sa.UUID(), nullable=False),
    sa.Column('title', sa.String(length=300), nullable=False),
    sa.Column('summary', sa.Text(), nullable=True),
    sa.Column('cuisine_code', sa.String(length=80), nullable=True),
    sa.Column('tags', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('status', sa.String(length=30), nullable=False),
    sa.Column('visibility_scope', sa.String(length=30), nullable=False),
    sa.Column('current_version_id', sa.UUID(), nullable=True),
    sa.Column('published_version_id', sa.UUID(), nullable=True),
    sa.Column('created_by', sa.UUID(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('archived_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('version', sa.BigInteger(), nullable=False),
    sa.CheckConstraint("status IN ('ACTIVE','ARCHIVED')", name='nutrition_recipe_status_check'),
    sa.CheckConstraint("visibility_scope IN ('PRIVATE','ORGANISATION','PLATFORM')", name='nutrition_recipe_visibility_check'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('recipe_number')
    )
    op.create_index('ix_nutrition_recipes_owner', 'nutrition_recipe_templates', ['owner_provider_id', 'status', sa.literal_column('created_at DESC')], unique=False)
    op.create_index('ix_nutrition_recipes_published', 'nutrition_recipe_templates', ['visibility_scope', sa.literal_column('updated_at DESC')], unique=False, postgresql_where=sa.text("published_version_id IS NOT NULL AND status = 'ACTIVE'"))
    op.create_table('nutrition_recipe_versions',
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('recipe_id', sa.UUID(), nullable=False),
    sa.Column('version_number', sa.Integer(), nullable=False),
    sa.Column('status', sa.String(length=30), nullable=False),
    sa.Column('servings', sa.Numeric(precision=18, scale=6), nullable=False),
    sa.Column('serving_size_value', sa.Numeric(precision=18, scale=6), nullable=True),
    sa.Column('serving_size_unit_code', sa.String(length=80), nullable=True),
    sa.Column('preparation_time_minutes', sa.Integer(), nullable=True),
    sa.Column('method_steps', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('nutrient_summary', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('computation_snapshot', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('allergen_summary', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('submitted_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('submitted_by', sa.UUID(), nullable=True),
    sa.Column('moderated_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('moderated_by', sa.UUID(), nullable=True),
    sa.Column('moderation_reason_code', sa.String(length=120), nullable=True),
    sa.Column('moderation_comments', sa.Text(), nullable=True),
    sa.Column('published_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('superseded_by_version_id', sa.UUID(), nullable=True),
    sa.Column('created_by', sa.UUID(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('version', sa.BigInteger(), nullable=False),
    sa.CheckConstraint("status <> 'PUBLISHED' OR (published_at IS NOT NULL AND nutrient_summary <> '{}'::jsonb)", name='nutrition_recipe_version_published_check'),
    sa.CheckConstraint("status <> 'REJECTED' OR moderation_reason_code IS NOT NULL", name='nutrition_recipe_version_rejection_check'),
    sa.CheckConstraint("status IN ('DRAFT','PENDING_MODERATION','REJECTED','PUBLISHED','SUPERSEDED','ARCHIVED')", name='nutrition_recipe_version_status_check'),
    sa.CheckConstraint('preparation_time_minutes IS NULL OR preparation_time_minutes >= 0', name='nutrition_recipe_version_prep_time_check'),
    sa.CheckConstraint('serving_size_value IS NULL OR serving_size_value > 0', name='nutrition_recipe_version_serving_size_check'),
    sa.CheckConstraint('servings > 0', name='nutrition_recipe_version_servings_check'),
    sa.ForeignKeyConstraint(['recipe_id'], ['nutrition_recipe_templates.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('recipe_id', 'version_number', name='ux_nutrition_recipe_version_number')
    )
    op.create_index('ix_nutrition_recipe_versions_recipe', 'nutrition_recipe_versions', ['recipe_id', sa.literal_column('version_number DESC')], unique=False)
    op.create_index('ux_nutrition_recipe_open_draft', 'nutrition_recipe_versions', ['recipe_id'], unique=True, postgresql_where=sa.text("status IN ('DRAFT', 'PENDING_MODERATION')"))
    op.create_table('nutrition_recipe_ingredients',
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('recipe_version_id', sa.UUID(), nullable=False),
    sa.Column('sequence_number', sa.Integer(), nullable=False),
    sa.Column('food_catalogue_item_id', sa.UUID(), nullable=False),
    sa.Column('food_catalogue_version', sa.BigInteger(), nullable=False),
    sa.Column('food_snapshot', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('quantity', sa.Numeric(precision=18, scale=6), nullable=False),
    sa.Column('quantity_unit_code', sa.String(length=80), nullable=False),
    sa.Column('canonical_quantity_g', sa.Numeric(precision=18, scale=6), nullable=True),
    sa.Column('preparation_note', sa.String(length=500), nullable=True),
    sa.Column('is_optional', sa.Boolean(), nullable=False),
    sa.Column('nutrient_contribution', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('allergens', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('version', sa.BigInteger(), nullable=False),
    sa.CheckConstraint('canonical_quantity_g IS NULL OR canonical_quantity_g > 0', name='nutrition_recipe_ingredient_canonical_check'),
    sa.CheckConstraint('quantity > 0', name='nutrition_recipe_ingredient_quantity_check'),
    sa.CheckConstraint('sequence_number > 0', name='nutrition_recipe_ingredient_sequence_check'),
    sa.ForeignKeyConstraint(['recipe_version_id'], ['nutrition_recipe_versions.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('recipe_version_id', 'food_catalogue_item_id', name='ux_nutrition_recipe_ingredient_food'),
    sa.UniqueConstraint('recipe_version_id', 'sequence_number', name='ux_nutrition_recipe_ingredient_sequence')
    )
    op.create_index('ix_nutrition_recipe_ingredients_version', 'nutrition_recipe_ingredients', ['recipe_version_id', 'sequence_number'], unique=False)


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index('ix_nutrition_recipe_ingredients_version', table_name='nutrition_recipe_ingredients')
    op.drop_table('nutrition_recipe_ingredients')
    op.drop_index('ux_nutrition_recipe_open_draft', table_name='nutrition_recipe_versions', postgresql_where=sa.text("status IN ('DRAFT', 'PENDING_MODERATION')"))
    op.drop_index('ix_nutrition_recipe_versions_recipe', table_name='nutrition_recipe_versions')
    op.drop_table('nutrition_recipe_versions')
    op.drop_index('ix_nutrition_recipes_published', table_name='nutrition_recipe_templates', postgresql_where=sa.text("published_version_id IS NOT NULL AND status = 'ACTIVE'"))
    op.drop_index('ix_nutrition_recipes_owner', table_name='nutrition_recipe_templates')
    op.drop_table('nutrition_recipe_templates')
    op.execute("DROP SEQUENCE IF EXISTS nutrition_recipe_number_seq")
