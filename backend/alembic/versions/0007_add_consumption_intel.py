"""Add recorded_by to consumption_records and create consumption intelligence tables.

Revision ID: 0007_add_consumption_intel
Revises: 0006_add_document_imports
Create Date: 2026-12-29 14:48:00
"""
from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = "0007_add_consumption_intel"
down_revision: str | None = "0006_add_document_imports"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("consumption_records") as batch_op:
        batch_op.add_column(sa.Column("recorded_by", sa.Uuid(), nullable=True))
        batch_op.create_index("ix_consumption_records_recorded_by", ["recorded_by"], unique=False)
        batch_op.create_foreign_key(
            "fk_consumption_records_recorded_by_users",
            "users",
            ["recorded_by"],
            ["id"],
            ondelete="SET NULL",
        )

    op.create_table(
        "consumption_predictions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("household_id", sa.Uuid(), nullable=False),
        sa.Column("inventory_item_id", sa.Uuid(), nullable=True),
        sa.Column("item_name", sa.String(length=150), nullable=False),
        sa.Column("category", sa.String(length=30), nullable=False),
        sa.Column("unit", sa.String(length=20), nullable=False),
        sa.Column("prediction_date", sa.Date(), nullable=False),
        sa.Column("window_days", sa.Integer(), server_default="90", nullable=False),
        sa.Column("records_used", sa.Integer(), server_default="0", nullable=False),
        sa.Column("predicted_daily_quantity", sa.Numeric(precision=12, scale=3), nullable=True),
        sa.Column("predicted_weekly_quantity", sa.Numeric(precision=12, scale=3), nullable=True),
        sa.Column("moving_avg_daily", sa.Numeric(precision=12, scale=3), nullable=True),
        sa.Column("weighted_avg_daily", sa.Numeric(precision=12, scale=3), nullable=True),
        sa.Column("avg_interval_days", sa.Float(), nullable=True),
        sa.Column("coefficient_of_variation", sa.Float(), nullable=True),
        sa.Column("weekday_factor", sa.Float(), nullable=True),
        sa.Column("trend_direction", sa.String(length=25), server_default="INSUFFICIENT_DATA", nullable=False),
        sa.Column("trend_change_pct", sa.Float(), nullable=True),
        sa.Column("behavior_shift_detected", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("confidence", sa.String(length=25), server_default="INSUFFICIENT_DATA", nullable=False),
        sa.Column("confidence_reason", sa.Text(), nullable=False),
        sa.Column("estimated_days_remaining", sa.Float(), nullable=True),
        sa.Column("actual_quantity", sa.Numeric(precision=12, scale=3), nullable=True),
        sa.Column("error_amount", sa.Numeric(precision=12, scale=3), nullable=True),
        sa.Column("user_corrected", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("evaluated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("length(trim(item_name)) > 0", name="non_empty_item_name"),
        sa.CheckConstraint(
            "category IN ('Grains', 'Dairy', 'Produce', 'Spices', 'Oils', 'Snacks', 'Beverages', 'Other')",
            name="valid_category",
        ),
        sa.CheckConstraint(
            "unit IN ('pcs', 'packets', 'g', 'kg', 'ml', 'L')",
            name="valid_unit",
        ),
        sa.CheckConstraint(
            "confidence IN ('HIGH', 'MEDIUM', 'LOW', 'INSUFFICIENT_DATA')",
            name="valid_confidence",
        ),
        sa.CheckConstraint(
            "trend_direction IN ('INCREASING', 'DECREASING', 'STABLE', 'INSUFFICIENT_DATA')",
            name="valid_trend",
        ),
        sa.CheckConstraint("records_used >= 0", name="non_negative_records_used"),
        sa.CheckConstraint("window_days >= 1", name="positive_window_days"),
        sa.CheckConstraint(
            "predicted_daily_quantity IS NULL OR predicted_daily_quantity >= 0",
            name="non_negative_predicted_daily",
        ),
        sa.CheckConstraint(
            "actual_quantity IS NULL OR actual_quantity >= 0",
            name="non_negative_actual_qty",
        ),
        sa.ForeignKeyConstraint(
            ["household_id"],
            ["households.id"],
            name="fk_consumption_predictions_household_id_households",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["inventory_item_id"],
            ["inventory_items.id"],
            name="fk_consumption_predictions_inventory_item_id_inventory_items",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_consumption_predictions"),
    )
    op.create_index(
        "ix_consumption_predictions_household_id",
        "consumption_predictions",
        ["household_id"],
        unique=False,
    )
    op.create_index(
        "ix_consumption_predictions_inventory_item_id",
        "consumption_predictions",
        ["inventory_item_id"],
        unique=False,
    )
    op.create_index(
        "ix_consumption_predictions_household_date",
        "consumption_predictions",
        ["household_id", "prediction_date"],
        unique=False,
    )
    op.create_index(
        "ix_consumption_predictions_household_item",
        "consumption_predictions",
        ["household_id", "inventory_item_id"],
        unique=False,
    )

    op.create_table(
        "consumption_suggestions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("household_id", sa.Uuid(), nullable=False),
        sa.Column("inventory_item_id", sa.Uuid(), nullable=True),
        sa.Column("prediction_id", sa.Uuid(), nullable=True),
        sa.Column("consumption_record_id", sa.Uuid(), nullable=True),
        sa.Column("responded_by", sa.Uuid(), nullable=True),
        sa.Column("item_name", sa.String(length=150), nullable=False),
        sa.Column("category", sa.String(length=30), nullable=False),
        sa.Column("unit", sa.String(length=20), nullable=False),
        sa.Column("suggested_quantity", sa.Numeric(precision=12, scale=3), nullable=False),
        sa.Column("confirmed_quantity", sa.Numeric(precision=12, scale=3), nullable=True),
        sa.Column("suggestion_date", sa.Date(), nullable=False),
        sa.Column("status", sa.String(length=20), server_default="PENDING", nullable=False),
        sa.Column("confidence", sa.String(length=25), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("responded_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("length(trim(item_name)) > 0", name="non_empty_item_name"),
        sa.CheckConstraint("suggested_quantity > 0", name="positive_suggested_quantity"),
        sa.CheckConstraint(
            "confirmed_quantity IS NULL OR confirmed_quantity > 0",
            name="positive_confirmed_quantity",
        ),
        sa.CheckConstraint(
            "category IN ('Grains', 'Dairy', 'Produce', 'Spices', 'Oils', 'Snacks', 'Beverages', 'Other')",
            name="valid_category",
        ),
        sa.CheckConstraint(
            "unit IN ('pcs', 'packets', 'g', 'kg', 'ml', 'L')",
            name="valid_unit",
        ),
        sa.CheckConstraint(
            "confidence IN ('HIGH', 'MEDIUM', 'LOW', 'INSUFFICIENT_DATA')",
            name="valid_confidence",
        ),
        sa.CheckConstraint(
            "status IN ('PENDING', 'CONFIRMED', 'EDITED', 'REJECTED', 'IGNORED')",
            name="valid_status",
        ),
        sa.ForeignKeyConstraint(
            ["household_id"],
            ["households.id"],
            name="fk_consumption_suggestions_household_id_households",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["inventory_item_id"],
            ["inventory_items.id"],
            name="fk_consumption_suggestions_inventory_item_id_inventory_items",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["prediction_id"],
            ["consumption_predictions.id"],
            name="fk_cons_suggestions_prediction_id",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["consumption_record_id"],
            ["consumption_records.id"],
            name="fk_cons_suggestions_record_id",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["responded_by"],
            ["users.id"],
            name="fk_consumption_suggestions_responded_by_users",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_consumption_suggestions"),
        sa.UniqueConstraint(
            "household_id",
            "inventory_item_id",
            "suggestion_date",
            name="uq_consumption_suggestions_hh_item_date",
        ),
    )
    op.create_index(
        "ix_consumption_suggestions_household_id",
        "consumption_suggestions",
        ["household_id"],
        unique=False,
    )
    op.create_index(
        "ix_consumption_suggestions_inventory_item_id",
        "consumption_suggestions",
        ["inventory_item_id"],
        unique=False,
    )
    op.create_index(
        "ix_consumption_suggestions_prediction_id",
        "consumption_suggestions",
        ["prediction_id"],
        unique=False,
    )
    op.create_index(
        "ix_consumption_suggestions_consumption_record_id",
        "consumption_suggestions",
        ["consumption_record_id"],
        unique=False,
    )
    op.create_index(
        "ix_consumption_suggestions_responded_by",
        "consumption_suggestions",
        ["responded_by"],
        unique=False,
    )
    op.create_index(
        "ix_consumption_suggestions_household_status",
        "consumption_suggestions",
        ["household_id", "status"],
        unique=False,
    )
    op.create_index(
        "ix_consumption_suggestions_household_date",
        "consumption_suggestions",
        ["household_id", "suggestion_date"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_consumption_suggestions_household_date", table_name="consumption_suggestions")
    op.drop_index("ix_consumption_suggestions_household_status", table_name="consumption_suggestions")
    op.drop_index("ix_consumption_suggestions_responded_by", table_name="consumption_suggestions")
    op.drop_index("ix_consumption_suggestions_consumption_record_id", table_name="consumption_suggestions")
    op.drop_index("ix_consumption_suggestions_prediction_id", table_name="consumption_suggestions")
    op.drop_index("ix_consumption_suggestions_inventory_item_id", table_name="consumption_suggestions")
    op.drop_index("ix_consumption_suggestions_household_id", table_name="consumption_suggestions")
    op.drop_table("consumption_suggestions")

    op.drop_index("ix_consumption_predictions_household_item", table_name="consumption_predictions")
    op.drop_index("ix_consumption_predictions_household_date", table_name="consumption_predictions")
    op.drop_index("ix_consumption_predictions_inventory_item_id", table_name="consumption_predictions")
    op.drop_index("ix_consumption_predictions_household_id", table_name="consumption_predictions")
    op.drop_table("consumption_predictions")

    with op.batch_alter_table("consumption_records") as batch_op:
        batch_op.drop_constraint("fk_consumption_records_recorded_by_users", type_="foreignkey")
        batch_op.drop_index("ix_consumption_records_recorded_by")
        batch_op.drop_column("recorded_by")
