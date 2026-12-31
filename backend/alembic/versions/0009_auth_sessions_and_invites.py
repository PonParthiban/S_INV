"""Add refresh_token_sessions and household_invitations tables.

Revision ID: 0009_auth_sessions_and_invites
Revises: 0008_hardening_unique_indexes
Create Date: 2026-12-31 20:35:00
"""
from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = "0009_auth_sessions_and_invites"
down_revision: str | None = "0008_hardening_unique_indexes"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "refresh_token_sessions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("family_id", sa.Uuid(), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("csrf_token_hash", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("replaced_by_id", sa.Uuid(), nullable=True),
        sa.Column("revocation_reason", sa.String(length=40), nullable=True),
        sa.ForeignKeyConstraint(
            ["replaced_by_id"],
            ["refresh_token_sessions.id"],
            name="fk_refresh_token_sessions_replaced_by_id_refresh_token_sessions",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name="fk_refresh_token_sessions_user_id_users",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_refresh_token_sessions"),
        sa.UniqueConstraint("token_hash", name="uq_refresh_token_sessions_token_hash"),
    )
    op.create_index(
        "ix_refresh_token_sessions_user_id",
        "refresh_token_sessions",
        ["user_id"],
        unique=False,
    )
    op.create_index(
        "ix_refresh_token_sessions_token_hash",
        "refresh_token_sessions",
        ["token_hash"],
        unique=True,
    )
    op.create_index(
        "ix_refresh_token_sessions_user_active",
        "refresh_token_sessions",
        ["user_id", "revoked_at"],
        unique=False,
    )
    op.create_index(
        "ix_refresh_token_sessions_family_id",
        "refresh_token_sessions",
        ["family_id"],
        unique=False,
    )
    op.create_index(
        "ix_refresh_token_sessions_expires_at",
        "refresh_token_sessions",
        ["expires_at"],
        unique=False,
    )

    op.create_table(
        "household_invitations",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("household_id", sa.Uuid(), nullable=False),
        sa.Column("invited_by", sa.Uuid(), nullable=True),
        sa.Column("email", sa.String(length=255), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("role", sa.String(length=20), server_default="MEMBER", nullable=False),
        sa.Column("status", sa.String(length=20), server_default="PENDING", nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("accepted_by", sa.Uuid(), nullable=True),
        sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("role IN ('OWNER', 'MEMBER')", name="valid_role"),
        sa.CheckConstraint(
            "status IN ('PENDING', 'ACCEPTED', 'REVOKED', 'EXPIRED')",
            name="valid_status",
        ),
        sa.CheckConstraint("length(trim(email)) > 0", name="non_empty_email"),
        sa.ForeignKeyConstraint(
            ["accepted_by"],
            ["users.id"],
            name="fk_household_invitations_accepted_by_users",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["household_id"],
            ["households.id"],
            name="fk_household_invitations_household_id_households",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["invited_by"],
            ["users.id"],
            name="fk_household_invitations_invited_by_users",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_household_invitations"),
        sa.UniqueConstraint("token_hash", name="uq_household_invitations_token_hash"),
    )
    op.create_index(
        "ix_household_invitations_household_id",
        "household_invitations",
        ["household_id"],
        unique=False,
    )
    op.create_index(
        "ix_household_invitations_invited_by",
        "household_invitations",
        ["invited_by"],
        unique=False,
    )
    op.create_index(
        "ix_household_invitations_token_hash",
        "household_invitations",
        ["token_hash"],
        unique=True,
    )
    op.create_index(
        "ix_household_invitations_household_status",
        "household_invitations",
        ["household_id", "status"],
        unique=False,
    )
    op.create_index(
        "ix_household_invitations_email_status",
        "household_invitations",
        ["email", "status"],
        unique=False,
    )
    op.create_index(
        "uq_household_invitations_pending_hh_lower_email",
        "household_invitations",
        ["household_id", sa.text("lower(email)")],
        unique=True,
        postgresql_where=sa.text("status = 'PENDING'"),
        sqlite_where=sa.text("status = 'PENDING'"),
    )


def downgrade() -> None:
    op.drop_index(
        "uq_household_invitations_pending_hh_lower_email",
        table_name="household_invitations",
    )
    op.drop_index("ix_household_invitations_email_status", table_name="household_invitations")
    op.drop_index("ix_household_invitations_household_status", table_name="household_invitations")
    op.drop_index("ix_household_invitations_token_hash", table_name="household_invitations")
    op.drop_index("ix_household_invitations_invited_by", table_name="household_invitations")
    op.drop_index("ix_household_invitations_household_id", table_name="household_invitations")
    op.drop_table("household_invitations")

    op.drop_index("ix_refresh_token_sessions_expires_at", table_name="refresh_token_sessions")
    op.drop_index("ix_refresh_token_sessions_family_id", table_name="refresh_token_sessions")
    op.drop_index("ix_refresh_token_sessions_user_active", table_name="refresh_token_sessions")
    op.drop_index("ix_refresh_token_sessions_token_hash", table_name="refresh_token_sessions")
    op.drop_index("ix_refresh_token_sessions_user_id", table_name="refresh_token_sessions")
    op.drop_table("refresh_token_sessions")
