from datetime import datetime
import uuid

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, String, UniqueConstraint, Uuid, text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin
from app.models.enums import (
    ALLOWED_INVITATION_STATUSES,
    ALLOWED_ROLES,
    HouseholdRole,
    InvitationStatus,
)

_ROLE_VALUES_SQL = ", ".join(f"'{role}'" for role in ALLOWED_ROLES)
_INV_STATUS_SQL = ", ".join(f"'{st}'" for st in ALLOWED_INVITATION_STATUSES)


class HouseholdInvitation(TimestampMixin, Base):
    """Stores hashed, expiring invitations for joining a household with explicit consent."""

    __tablename__ = "household_invitations"
    __table_args__ = (
        UniqueConstraint("token_hash", name="uq_household_invitations_token_hash"),
        CheckConstraint(f"role IN ({_ROLE_VALUES_SQL})", name="valid_role"),
        CheckConstraint(f"status IN ({_INV_STATUS_SQL})", name="valid_status"),
        CheckConstraint("length(trim(email)) > 0", name="non_empty_email"),
        Index("ix_household_invitations_household_status", "household_id", "status"),
        Index("ix_household_invitations_email_status", "email", "status"),
        Index(
            "uq_household_invitations_pending_hh_lower_email",
            "household_id",
            text("lower(email)"),
            unique=True,
            postgresql_where=text("status = 'PENDING'"),
            sqlite_where=text("status = 'PENDING'"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    household_id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        ForeignKey("households.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    invited_by: Mapped[uuid.UUID | None] = mapped_column(
        Uuid,
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    email: Mapped[str] = mapped_column(String(255), nullable=False)
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True, index=True)
    role: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default=HouseholdRole.MEMBER.value,
        server_default=HouseholdRole.MEMBER.value,
    )
    status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default=InvitationStatus.PENDING.value,
        server_default=InvitationStatus.PENDING.value,
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    accepted_by: Mapped[uuid.UUID | None] = mapped_column(
        Uuid,
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
