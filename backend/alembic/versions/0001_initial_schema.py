"""Initial schema: users, households, household_members, inventory_items.

Revision ID: 0001_initial_schema
Revises:
Create Date: 2026-12-29 09:25:00
"""
from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = "0001_initial_schema"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("email", sa.String(length=255), nullable=False),
        sa.Column("full_name", sa.String(length=120), nullable=False),
        sa.Column("password_hash", sa.String(length=255), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_users"),
    )
    op.create_index("ix_users_email", "users", ["email"], unique=True)

    op.create_table(
        "households",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("length(trim(name)) > 0", name="non_empty_name"),
        sa.PrimaryKeyConstraint("id", name="pk_households"),
    )

    op.create_table(
        "household_members",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("household_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("role", sa.String(length=20), server_default="MEMBER", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("role IN ('OWNER', 'MEMBER')", name="valid_role"),
        sa.ForeignKeyConstraint(
            ["household_id"],
            ["households.id"],
            name="fk_household_members_household_id_households",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name="fk_household_members_user_id_users",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_household_members"),
        sa.UniqueConstraint("household_id", "user_id", name="uq_household_members_household_user"),
    )
    op.create_index("ix_household_members_household_id", "household_members", ["household_id"], unique=False)
    op.create_index("ix_household_members_user_id", "household_members", ["user_id"], unique=False)

    op.create_table(
        "inventory_items",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("household_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=150), nullable=False),
        sa.Column("category", sa.String(length=30), nullable=False),
        sa.Column("quantity", sa.Numeric(precision=12, scale=3), server_default="0", nullable=False),
        sa.Column("unit", sa.String(length=20), nullable=False),
        sa.Column("minimum_stock", sa.Numeric(precision=12, scale=3), server_default="0", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("length(trim(name)) > 0", name="non_empty_name"),
        sa.CheckConstraint("quantity >= 0", name="non_negative_quantity"),
        sa.CheckConstraint("minimum_stock >= 0", name="non_negative_minimum_stock"),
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
            name="fk_inventory_items_household_id_households",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_inventory_items"),
    )
    op.create_index("ix_inventory_items_household_id", "inventory_items", ["household_id"], unique=False)
    op.create_index(
        "ix_inventory_items_household_category",
        "inventory_items",
        ["household_id", "category"],
        unique=False,
    )
    op.create_index(
        "ix_inventory_items_household_updated_at",
        "inventory_items",
        ["household_id", "updated_at"],
        unique=False,
    )
    op.create_index(
        "ix_inventory_items_household_name",
        "inventory_items",
        ["household_id", "name"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_inventory_items_household_name", table_name="inventory_items")
    op.drop_index("ix_inventory_items_household_updated_at", table_name="inventory_items")
    op.drop_index("ix_inventory_items_household_category", table_name="inventory_items")
    op.drop_index("ix_inventory_items_household_id", table_name="inventory_items")
    op.drop_table("inventory_items")

    op.drop_index("ix_household_members_user_id", table_name="household_members")
    op.drop_index("ix_household_members_household_id", table_name="household_members")
    op.drop_table("household_members")

    op.drop_table("households")

    op.drop_index("ix_users_email", table_name="users")
    op.drop_table("users")
