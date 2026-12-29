"""Add notifications table.

Revision ID: 0005_add_notifications
Revises: 0004_add_consumption_records
Create Date: 2026-12-29 10:14:00
"""
from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = "0005_add_notifications"
down_revision: str | None = "0004_add_consumption_records"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "notifications",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("household_id", sa.Uuid(), nullable=False),
        sa.Column("type", sa.String(length=20), nullable=False),
        sa.Column("dedup_key", sa.String(length=160), nullable=False),
        sa.Column("title", sa.String(length=160), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("inventory_item_id", sa.Uuid(), nullable=True),
        sa.Column("is_read", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("type IN ('EXPIRY', 'LOW_STOCK', 'OUT_OF_STOCK')", name="valid_type"),
        sa.CheckConstraint("length(trim(title)) > 0", name="non_empty_title"),
        sa.CheckConstraint("length(trim(message)) > 0", name="non_empty_message"),
        sa.CheckConstraint(
            "((NOT is_read) AND read_at IS NULL) OR (is_read AND read_at IS NOT NULL)",
            name="read_at_consistency",
        ),
        sa.ForeignKeyConstraint(
            ["household_id"],
            ["households.id"],
            name="fk_notifications_household_id_households",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["inventory_item_id"],
            ["inventory_items.id"],
            name="fk_notifications_inventory_item_id_inventory_items",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_notifications"),
        sa.UniqueConstraint("household_id", "dedup_key", name="uq_notifications_household_dedup_key"),
    )
    op.create_index("ix_notifications_household_id", "notifications", ["household_id"], unique=False)
    op.create_index(
        "ix_notifications_inventory_item_id",
        "notifications",
        ["inventory_item_id"],
        unique=False,
    )
    op.create_index(
        "ix_notifications_household_is_read",
        "notifications",
        ["household_id", "is_read"],
        unique=False,
    )
    op.create_index(
        "ix_notifications_household_type",
        "notifications",
        ["household_id", "type"],
        unique=False,
    )
    op.create_index(
        "ix_notifications_household_created_at",
        "notifications",
        ["household_id", "created_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_notifications_household_created_at", table_name="notifications")
    op.drop_index("ix_notifications_household_type", table_name="notifications")
    op.drop_index("ix_notifications_household_is_read", table_name="notifications")
    op.drop_index("ix_notifications_inventory_item_id", table_name="notifications")
    op.drop_index("ix_notifications_household_id", table_name="notifications")
    op.drop_table("notifications")
