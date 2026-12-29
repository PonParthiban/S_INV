"""Add document_imports and receipt_prices tables.

Revision ID: 0006_add_document_imports
Revises: 0005_add_notifications
Create Date: 2026-12-29 10:25:00
"""
from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = "0006_add_document_imports"
down_revision: str | None = "0005_add_notifications"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "document_imports",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("household_id", sa.Uuid(), nullable=False),
        sa.Column("uploaded_by", sa.Uuid(), nullable=True),
        sa.Column("original_filename", sa.String(length=255), nullable=False),
        sa.Column("stored_filename", sa.String(length=120), nullable=False),
        sa.Column("content_type", sa.String(length=64), nullable=False),
        sa.Column("file_size_bytes", sa.Integer(), nullable=False),
        sa.Column("page_count", sa.Integer(), server_default="1", nullable=False),
        sa.Column("document_type", sa.String(length=30), server_default="UNKNOWN", nullable=False),
        sa.Column("processing_status", sa.String(length=20), server_default="PENDING", nullable=False),
        sa.Column("extracted_text", sa.Text(), nullable=True),
        sa.Column("extracted_data", sa.JSON(), nullable=True),
        sa.Column("ocr_engine", sa.String(length=40), nullable=True),
        sa.Column("ocr_confidence", sa.Float(), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("is_applied", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("applied_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("applied_summary", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint(
            "document_type IN ('RECEIPT', 'HANDWRITTEN_LIST', 'UNKNOWN')",
            name="valid_document_type",
        ),
        sa.CheckConstraint(
            "processing_status IN ('PENDING', 'PROCESSING', 'COMPLETED', 'FAILED')",
            name="valid_processing_status",
        ),
        sa.CheckConstraint("file_size_bytes > 0", name="positive_file_size"),
        sa.CheckConstraint("page_count >= 1", name="positive_page_count"),
        sa.CheckConstraint(
            "((NOT is_applied) AND applied_at IS NULL) OR (is_applied AND applied_at IS NOT NULL)",
            name="applied_at_consistency",
        ),
        sa.ForeignKeyConstraint(
            ["household_id"],
            ["households.id"],
            name="fk_document_imports_household_id_households",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["uploaded_by"],
            ["users.id"],
            name="fk_document_imports_uploaded_by_users",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_document_imports"),
        sa.UniqueConstraint("stored_filename", name="uq_document_imports_stored_filename"),
    )
    op.create_index("ix_document_imports_household_id", "document_imports", ["household_id"], unique=False)
    op.create_index("ix_document_imports_uploaded_by", "document_imports", ["uploaded_by"], unique=False)
    op.create_index(
        "ix_document_imports_household_status",
        "document_imports",
        ["household_id", "processing_status"],
        unique=False,
    )
    op.create_index(
        "ix_document_imports_household_type",
        "document_imports",
        ["household_id", "document_type"],
        unique=False,
    )
    op.create_index(
        "ix_document_imports_household_created_at",
        "document_imports",
        ["household_id", "created_at"],
        unique=False,
    )

    op.create_table(
        "receipt_prices",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("household_id", sa.Uuid(), nullable=False),
        sa.Column("document_import_id", sa.Uuid(), nullable=False),
        sa.Column("inventory_item_id", sa.Uuid(), nullable=True),
        sa.Column("item_name", sa.String(length=150), nullable=False),
        sa.Column("store_name", sa.String(length=150), nullable=True),
        sa.Column("purchase_date", sa.Date(), nullable=True),
        sa.Column("quantity", sa.Numeric(precision=12, scale=3), nullable=True),
        sa.Column("unit", sa.String(length=20), nullable=True),
        sa.Column("unit_price", sa.Numeric(precision=12, scale=2), nullable=True),
        sa.Column("line_total", sa.Numeric(precision=12, scale=2), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("quantity IS NULL OR quantity > 0", name="positive_quantity"),
        sa.CheckConstraint("unit_price IS NULL OR unit_price >= 0", name="non_negative_unit_price"),
        sa.CheckConstraint("line_total IS NULL OR line_total >= 0", name="non_negative_line_total"),
        sa.ForeignKeyConstraint(
            ["household_id"],
            ["households.id"],
            name="fk_receipt_prices_household_id_households",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["document_import_id"],
            ["document_imports.id"],
            name="fk_receipt_prices_document_import_id_document_imports",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["inventory_item_id"],
            ["inventory_items.id"],
            name="fk_receipt_prices_inventory_item_id_inventory_items",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_receipt_prices"),
    )
    op.create_index("ix_receipt_prices_household_id", "receipt_prices", ["household_id"], unique=False)
    op.create_index("ix_receipt_prices_document_import_id", "receipt_prices", ["document_import_id"], unique=False)
    op.create_index("ix_receipt_prices_inventory_item_id", "receipt_prices", ["inventory_item_id"], unique=False)
    op.create_index(
        "ix_receipt_prices_household_item",
        "receipt_prices",
        ["household_id", "inventory_item_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_receipt_prices_household_item", table_name="receipt_prices")
    op.drop_index("ix_receipt_prices_inventory_item_id", table_name="receipt_prices")
    op.drop_index("ix_receipt_prices_document_import_id", table_name="receipt_prices")
    op.drop_index("ix_receipt_prices_household_id", table_name="receipt_prices")
    op.drop_table("receipt_prices")

    op.drop_index("ix_document_imports_household_created_at", table_name="document_imports")
    op.drop_index("ix_document_imports_household_type", table_name="document_imports")
    op.drop_index("ix_document_imports_household_status", table_name="document_imports")
    op.drop_index("ix_document_imports_uploaded_by", table_name="document_imports")
    op.drop_index("ix_document_imports_household_id", table_name="document_imports")
    op.drop_table("document_imports")
