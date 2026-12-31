"""Add restocked_at and restocked_inventory_item_id to shopping_list_items.

Revision ID: 0010_shopping_list_restock
Revises: 0009_auth_sessions_and_invites
Create Date: 2026-12-31 21:55:00
"""
from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = "0010_shopping_list_restock"
down_revision: str | None = "0009_auth_sessions_and_invites"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _ensure_sqlite_pending_unique_index() -> None:
    """Restore expression-based partial unique index dropped by SQLite batch rebuild.

    SQLAlchemy's SQLite reflection skips expression-based indexes during
    `batch_alter_table`. PostgreSQL alters columns in place so it keeps the index.
    """
    bind = op.get_bind()
    if bind.dialect.name == "sqlite":
        op.execute(
            sa.text(
                "CREATE UNIQUE INDEX IF NOT EXISTS uq_shopping_list_items_pending_hh_lower_name "
                "ON shopping_list_items (household_id, lower(name)) "
                "WHERE is_purchased = 0"
            )
        )


def upgrade() -> None:
    with op.batch_alter_table("shopping_list_items") as batch_op:
        batch_op.add_column(sa.Column("restocked_at", sa.DateTime(timezone=True), nullable=True))
        batch_op.add_column(sa.Column("restocked_inventory_item_id", sa.Uuid(), nullable=True))
        batch_op.create_index(
            "ix_shopping_list_items_restocked_inventory_item_id",
            ["restocked_inventory_item_id"],
            unique=False,
        )
        batch_op.create_foreign_key(
            "fk_shopping_list_items_restocked_inv_item",
            "inventory_items",
            ["restocked_inventory_item_id"],
            ["id"],
            ondelete="SET NULL",
        )
    _ensure_sqlite_pending_unique_index()


def downgrade() -> None:
    with op.batch_alter_table("shopping_list_items") as batch_op:
        batch_op.drop_constraint(
            "fk_shopping_list_items_restocked_inv_item",
            type_="foreignkey",
        )
        batch_op.drop_index("ix_shopping_list_items_restocked_inventory_item_id")
        batch_op.drop_column("restocked_inventory_item_id")
        batch_op.drop_column("restocked_at")
    _ensure_sqlite_pending_unique_index()
