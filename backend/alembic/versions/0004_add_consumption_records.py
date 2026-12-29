"""Add consumption_records table.

Revision ID: 0004_add_consumption_records
Revises: 0003_add_shopping_list_items
Create Date: 2026-12-29 10:10:00
"""
from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = "0004_add_consumption_records"
down_revision: str | None = "0003_add_shopping_list_items"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "consumption_records",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("household_id", sa.Uuid(), nullable=False),
        sa.Column("inventory_item_id", sa.Uuid(), nullable=True),
        sa.Column("item_name", sa.String(length=150), nullable=False),
        sa.Column("category", sa.String(length=30), nullable=False),
        sa.Column("quantity_consumed", sa.Numeric(precision=12, scale=3), nullable=False),
        sa.Column("unit", sa.String(length=20), nullable=False),
        sa.Column("consumed_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("length(trim(item_name)) > 0", name="non_empty_item_name"),
        sa.CheckConstraint("quantity_consumed > 0", name="positive_quantity"),
        sa.CheckConstraint(
            "category IN ('Grains', 'Dairy', 'Produce', 'Spices', 'Oils', 'Snacks', 'Beverages', 'Other')",
            name="valid_category",
        ),
        sa.CheckConstraint(
            "unit IN ('pcs', 'packets', 'g', 'kg', 'ml', 'L')",
            name="valid_unit",
        ),
        sa.ForeignKeyConstraint(
            ["household_id"],
            ["households.id"],
            name="fk_consumption_records_household_id_households",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["inventory_item_id"],
            ["inventory_items.id"],
            name="fk_consumption_records_inventory_item_id_inventory_items",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_consumption_records"),
    )
    op.create_index(
        "ix_consumption_records_household_id",
        "consumption_records",
        ["household_id"],
        unique=False,
    )
    op.create_index(
        "ix_consumption_records_inventory_item_id",
        "consumption_records",
        ["inventory_item_id"],
        unique=False,
    )
    op.create_index(
        "ix_consumption_records_household_consumed_at",
        "consumption_records",
        ["household_id", "consumed_at"],
        unique=False,
    )
    op.create_index(
        "ix_consumption_records_household_category",
        "consumption_records",
        ["household_id", "category"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_consumption_records_household_category", table_name="consumption_records")
    op.drop_index("ix_consumption_records_household_consumed_at", table_name="consumption_records")
    op.drop_index("ix_consumption_records_inventory_item_id", table_name="consumption_records")
    op.drop_index("ix_consumption_records_household_id", table_name="consumption_records")
    op.drop_table("consumption_records")
