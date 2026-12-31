"""Add Priority 2 consumption intelligence metadata, reject feedback, stock audits, and depletion notification type.

Revision ID: 0011_priority2_consumption_intel
Revises: 0010_shopping_list_restock
Create Date: 2026-12-31 22:15:00
"""
from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = "0011_priority2_consumption_intel"
down_revision: str | None = "0010_shopping_list_restock"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # 1. Complete prediction snapshot metadata
    with op.batch_alter_table("consumption_predictions") as batch_op:
        batch_op.add_column(sa.Column("unique_days", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("span_days", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("total_consumed", sa.Numeric(12, 3), nullable=True))
        batch_op.add_column(sa.Column("last_consumed_at", sa.DateTime(timezone=True), nullable=True))
        batch_op.add_column(sa.Column("days_since_last_consumption", sa.Integer(), nullable=True))
        batch_op.add_column(
            sa.Column("inactive_detected", sa.Boolean(), server_default=sa.false(), nullable=False)
        )
        batch_op.add_column(
            sa.Column("outliers_excluded_count", sa.Integer(), server_default="0", nullable=False)
        )

    # 2. Suggestion rejection feedback
    with op.batch_alter_table("consumption_suggestions") as batch_op:
        batch_op.add_column(sa.Column("reject_reason", sa.String(length=30), nullable=True))
        batch_op.add_column(sa.Column("reject_note", sa.Text(), nullable=True))
        batch_op.create_check_constraint(
            "valid_reject_reason",
            "reject_reason IS NULL OR reject_reason IN ('TOO_HIGH', 'TOO_LOW', 'NOT_CONSUMED', 'SPOILED_DISCARDED', 'TRANSFERRED', 'OTHER')",
        )

    # 3. Consumption source tracking
    with op.batch_alter_table("consumption_records") as batch_op:
        batch_op.add_column(
            sa.Column("source", sa.String(length=25), server_default="MANUAL", nullable=False)
        )
        batch_op.create_check_constraint(
            "valid_source",
            "source IN ('MANUAL', 'SUGGESTION', 'QUICK_ADJUST', 'STOCK_AUDIT')",
        )

    # 4. Allow PREDICTED_DEPLETION notification type
    with op.batch_alter_table("notifications") as batch_op:
        batch_op.drop_constraint("valid_type", type_="check")
        batch_op.create_check_constraint(
            "valid_type",
            "type IN ('EXPIRY', 'LOW_STOCK', 'OUT_OF_STOCK', 'PREDICTED_DEPLETION')",
        )

    # 5. Physical stock audit trail table
    op.create_table(
        "stock_audits",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("household_id", sa.Uuid(), nullable=False),
        sa.Column("inventory_item_id", sa.Uuid(), nullable=True),
        sa.Column("audited_by", sa.Uuid(), nullable=True),
        sa.Column("consumption_record_id", sa.Uuid(), nullable=True),
        sa.Column("item_name", sa.String(length=150), nullable=False),
        sa.Column("unit", sa.String(length=20), nullable=False),
        sa.Column("recorded_quantity", sa.Numeric(12, 3), nullable=False),
        sa.Column("physical_quantity", sa.Numeric(12, 3), nullable=False),
        sa.Column("difference", sa.Numeric(12, 3), nullable=False),
        sa.Column("reason", sa.String(length=30), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("audited_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("length(trim(item_name)) > 0", name="non_empty_item_name"),
        sa.CheckConstraint("recorded_quantity >= 0", name="non_negative_recorded_qty"),
        sa.CheckConstraint("physical_quantity >= 0", name="non_negative_physical_qty"),
        sa.CheckConstraint("unit IN ('pcs', 'packets', 'g', 'kg', 'ml', 'L')", name="valid_unit"),
        sa.CheckConstraint(
            "reason IN ('CONSUMED', 'SPOILED_EXPIRED', 'TRANSFERRED', 'MEASUREMENT_CORRECTION', 'UNKNOWN_OTHER')",
            name="valid_reason",
        ),
        sa.ForeignKeyConstraint(
            ["audited_by"],
            ["users.id"],
            name="fk_stock_audits_audited_by_users",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["consumption_record_id"],
            ["consumption_records.id"],
            name="fk_stock_audits_consumption_record_id_consumption_records",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["household_id"],
            ["households.id"],
            name="fk_stock_audits_household_id_households",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["inventory_item_id"],
            ["inventory_items.id"],
            name="fk_stock_audits_inventory_item_id_inventory_items",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_stock_audits"),
    )
    op.create_index("ix_stock_audits_household_id", "stock_audits", ["household_id"], unique=False)
    op.create_index(
        "ix_stock_audits_inventory_item_id", "stock_audits", ["inventory_item_id"], unique=False
    )
    op.create_index("ix_stock_audits_audited_by", "stock_audits", ["audited_by"], unique=False)
    op.create_index(
        "ix_stock_audits_consumption_record_id",
        "stock_audits",
        ["consumption_record_id"],
        unique=False,
    )
    op.create_index(
        "ix_stock_audits_household_audited_at",
        "stock_audits",
        ["household_id", "audited_at"],
        unique=False,
    )
    op.create_index(
        "ix_stock_audits_household_item",
        "stock_audits",
        ["household_id", "inventory_item_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_stock_audits_household_item", table_name="stock_audits")
    op.drop_index("ix_stock_audits_household_audited_at", table_name="stock_audits")
    op.drop_index("ix_stock_audits_consumption_record_id", table_name="stock_audits")
    op.drop_index("ix_stock_audits_audited_by", table_name="stock_audits")
    op.drop_index("ix_stock_audits_inventory_item_id", table_name="stock_audits")
    op.drop_index("ix_stock_audits_household_id", table_name="stock_audits")
    op.drop_table("stock_audits")

    with op.batch_alter_table("notifications") as batch_op:
        batch_op.drop_constraint("valid_type", type_="check")
        batch_op.create_check_constraint(
            "valid_type",
            "type IN ('EXPIRY', 'LOW_STOCK', 'OUT_OF_STOCK')",
        )

    with op.batch_alter_table("consumption_records") as batch_op:
        batch_op.drop_constraint("valid_source", type_="check")
        batch_op.drop_column("source")

    with op.batch_alter_table("consumption_suggestions") as batch_op:
        batch_op.drop_constraint("valid_reject_reason", type_="check")
        batch_op.drop_column("reject_note")
        batch_op.drop_column("reject_reason")

    with op.batch_alter_table("consumption_predictions") as batch_op:
        batch_op.drop_column("outliers_excluded_count")
        batch_op.drop_column("inactive_detected")
        batch_op.drop_column("days_since_last_consumption")
        batch_op.drop_column("last_consumed_at")
        batch_op.drop_column("total_consumed")
        batch_op.drop_column("span_days")
        batch_op.drop_column("unique_days")
