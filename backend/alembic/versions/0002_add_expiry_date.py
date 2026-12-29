"""Add optional expiry_date column to inventory_items.

Revision ID: 0002_add_expiry_date
Revises: 0001_initial_schema
Create Date: 2026-12-29 10:02:00
"""
from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = "0002_add_expiry_date"
down_revision: str | None = "0001_initial_schema"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "inventory_items",
        sa.Column("expiry_date", sa.Date(), nullable=True),
    )
    op.create_index(
        "ix_inventory_items_household_expiry_date",
        "inventory_items",
        ["household_id", "expiry_date"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_inventory_items_household_expiry_date", table_name="inventory_items")
    op.drop_column("inventory_items", "expiry_date")
