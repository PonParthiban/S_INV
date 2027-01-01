"""Add Priority 3 AI assistant conversations, messages, and action proposals.

Revision ID: 0012_priority3_ai_assistant
Revises: 0011_priority2_consumption_intel
Create Date: 2026-12-31 22:45:00
"""
from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = "0012_priority3_ai_assistant"
down_revision: str | None = "0011_priority2_consumption_intel"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "assistant_conversations",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("household_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("title", sa.String(length=120), nullable=False),
        sa.Column("summary", sa.Text(), nullable=True),
        sa.Column("summary_message_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("length(trim(title)) > 0", name="non_empty_title"),
        sa.ForeignKeyConstraint(
            ["household_id"],
            ["households.id"],
            name="fk_assistant_conversations_household_id_households",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name="fk_assistant_conversations_user_id_users",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_assistant_conversations"),
    )
    op.create_index(
        "ix_assistant_conversations_household_id",
        "assistant_conversations",
        ["household_id"],
        unique=False,
    )
    op.create_index(
        "ix_assistant_conversations_user_id",
        "assistant_conversations",
        ["user_id"],
        unique=False,
    )
    op.create_index(
        "ix_assistant_conversations_hh_user_updated",
        "assistant_conversations",
        ["household_id", "user_id", "updated_at"],
        unique=False,
    )

    op.create_table(
        "assistant_messages",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("conversation_id", sa.Uuid(), nullable=False),
        sa.Column("household_id", sa.Uuid(), nullable=False),
        sa.Column("role", sa.String(length=20), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("tool_calls_json", sa.JSON(), nullable=True),
        sa.Column("structured_data_json", sa.JSON(), nullable=True),
        sa.Column("provider", sa.String(length=40), nullable=True),
        sa.Column("model", sa.String(length=100), nullable=True),
        sa.Column("tokens_used", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint(
            "role IN ('user', 'assistant', 'tool', 'system')",
            name="valid_role",
        ),
        sa.ForeignKeyConstraint(
            ["conversation_id"],
            ["assistant_conversations.id"],
            name="fk_assistant_messages_conversation_id_assistant_conversations",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["household_id"],
            ["households.id"],
            name="fk_assistant_messages_household_id_households",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_assistant_messages"),
    )
    op.create_index(
        "ix_assistant_messages_conversation_id",
        "assistant_messages",
        ["conversation_id"],
        unique=False,
    )
    op.create_index(
        "ix_assistant_messages_household_id",
        "assistant_messages",
        ["household_id"],
        unique=False,
    )
    op.create_index(
        "ix_assistant_messages_conv_created",
        "assistant_messages",
        ["conversation_id", "created_at"],
        unique=False,
    )

    op.create_table(
        "assistant_action_proposals",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("conversation_id", sa.Uuid(), nullable=False),
        sa.Column("message_id", sa.Uuid(), nullable=True),
        sa.Column("household_id", sa.Uuid(), nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=False),
        sa.Column("confirmed_by", sa.Uuid(), nullable=True),
        sa.Column("action_type", sa.String(length=40), nullable=False),
        sa.Column("payload_json", sa.JSON(), nullable=False),
        sa.Column("payload_hash", sa.String(length=64), nullable=False),
        sa.Column("summary_text", sa.String(length=300), nullable=False),
        sa.Column("status", sa.String(length=20), server_default="PENDING", nullable=False),
        sa.Column("idempotency_key", sa.String(length=120), nullable=False),
        sa.Column("result_json", sa.JSON(), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint(
            "action_type IN ('ADD_SHOPPING_ITEM', 'REMOVE_SHOPPING_ITEM', 'UPDATE_INVENTORY_QUANTITY', 'CREATE_CONSUMPTION_RECORD')",
            name="valid_action_type",
        ),
        sa.CheckConstraint(
            "status IN ('PENDING', 'CONFIRMED', 'REJECTED', 'EXPIRED', 'FAILED')",
            name="valid_status",
        ),
        sa.ForeignKeyConstraint(
            ["confirmed_by"],
            ["users.id"],
            name="fk_assistant_action_proposals_confirmed_by_users",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["conversation_id"],
            ["assistant_conversations.id"],
            name="fk_assistant_action_proposals_conversation_id_assistant_conversations",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["created_by"],
            ["users.id"],
            name="fk_assistant_action_proposals_created_by_users",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["household_id"],
            ["households.id"],
            name="fk_assistant_action_proposals_household_id_households",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["message_id"],
            ["assistant_messages.id"],
            name="fk_assistant_action_proposals_message_id_assistant_messages",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_assistant_action_proposals"),
        sa.UniqueConstraint(
            "household_id",
            "idempotency_key",
            name="uq_assistant_actions_household_idempotency_key",
        ),
    )
    op.create_index(
        "ix_assistant_action_proposals_conversation_id",
        "assistant_action_proposals",
        ["conversation_id"],
        unique=False,
    )
    op.create_index(
        "ix_assistant_action_proposals_message_id",
        "assistant_action_proposals",
        ["message_id"],
        unique=False,
    )
    op.create_index(
        "ix_assistant_action_proposals_household_id",
        "assistant_action_proposals",
        ["household_id"],
        unique=False,
    )
    op.create_index(
        "ix_assistant_action_proposals_created_by",
        "assistant_action_proposals",
        ["created_by"],
        unique=False,
    )
    op.create_index(
        "ix_assistant_actions_conv_status",
        "assistant_action_proposals",
        ["conversation_id", "status"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_assistant_actions_conv_status", table_name="assistant_action_proposals")
    op.drop_index("ix_assistant_action_proposals_created_by", table_name="assistant_action_proposals")
    op.drop_index("ix_assistant_action_proposals_household_id", table_name="assistant_action_proposals")
    op.drop_index("ix_assistant_action_proposals_message_id", table_name="assistant_action_proposals")
    op.drop_index("ix_assistant_action_proposals_conversation_id", table_name="assistant_action_proposals")
    op.drop_table("assistant_action_proposals")

    op.drop_index("ix_assistant_messages_conv_created", table_name="assistant_messages")
    op.drop_index("ix_assistant_messages_household_id", table_name="assistant_messages")
    op.drop_index("ix_assistant_messages_conversation_id", table_name="assistant_messages")
    op.drop_table("assistant_messages")

    op.drop_index("ix_assistant_conversations_hh_user_updated", table_name="assistant_conversations")
    op.drop_index("ix_assistant_conversations_user_id", table_name="assistant_conversations")
    op.drop_index("ix_assistant_conversations_household_id", table_name="assistant_conversations")
    op.drop_table("assistant_conversations")
