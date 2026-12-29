"""Add shopping_list_items table.

Revision ID: 0003_add_shopping_list_items
Revises: 0002_add_expiry_date
Create Date: 2026-12-29 10:06:00
"""
from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = "0003_add_shopping_list_items"
down_revision: str | None = "0002_add_expiry_date"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "shopping_list_items",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("household_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=150), nullable=False),
        sa.Column("category", sa.String(length=30), nullable=False),
        sa.Column("quantity", sa.Numeric(precision=12, scale=3), server_default="1", nullable=False),
        sa.Column("unit", sa.String(length=20), nullable=False),
        sa.Column("is_purchased", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("purchased_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("length(trim(name)) > 0", name="non_empty_name"),
        sa.CheckConstraint("quantity > 0", name="positive_quantity"),
        sa.CheckConstraint(
            "category IN ('Grains', 'Dairy', 'Produce', 'Spices', 'Oils', 'Snacks', 'Beverages', 'Other')",
            name="valid_category",
        ),
        sa.CheckConstraint(
            "unit IN ('pcs', 'packets', 'g', 'kg', 'ml', 'L')",
            name="valid_unit",
        ),
        sa.CheckConstraint(
            "((NOT is_purchased) AND purchased_at IS NULL) OR (is_purchased AND purchased_at IS NOT NULL)",
            name="purchased_at_consistency",
        ),
        sa.ForeignKeyConstraint(
            ["household_id"],
            ["households.id"],
            name="fk_shopping_list_items_household_id_households",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_shopping_list_items"),
    )
    op.create_index(
        "ix_shopping_list_items_household_id",
        "shopping_list_items",
        ["household_id"],
        unique=False,
    )
    op.create_index(
        "ix_shopping_list_items_household_purchased",
        "shopping_list_items",
        ["household_id", "is_purchased"],
        unique=False,
    )
    op.create_index(
        "ix_shopping_list_items_household_category",
        "shopping_list_items",
        ["household_id", "category"],
        unique=False,
    )
    op.create_index(
        "ix_shopping_list_items_household_created_at",
        "shopping_list_items",
        ["household_id", "created_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_shopping_list_items_household_created_at", table_name="shopping_list_items")
    op.drop_index("ix_shopping_list_items_household_category", table_name="shopping_list_items")
    op.drop_index("ix_shopping_list_items_household_purchased", table_name="shopping_list_items")
    op.drop_index("ix_shopping_list_items_household_id", table_name="shopping_list_items")
    op.drop_table("shopping_list_items")
