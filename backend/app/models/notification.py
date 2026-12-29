from datetime import datetime
import uuid
from typing import TYPE_CHECKING

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    false,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin
from app.models.enums import ALLOWED_NOTIFICATION_TYPES

if TYPE_CHECKING:
    from app.models.household import Household

_TYPE_VALUES_SQL = ", ".join(f"'{t}'" for t in ALLOWED_NOTIFICATION_TYPES)


class Notification(TimestampMixin, Base):
    __tablename__ = "notifications"
    __table_args__ = (
        UniqueConstraint("household_id", "dedup_key", name="uq_notifications_household_dedup_key"),
        CheckConstraint(f"type IN ({_TYPE_VALUES_SQL})", name="valid_type"),
        CheckConstraint("length(trim(title)) > 0", name="non_empty_title"),
        CheckConstraint("length(trim(message)) > 0", name="non_empty_message"),
        CheckConstraint(
            "((NOT is_read) AND read_at IS NULL) OR (is_read AND read_at IS NOT NULL)",
            name="read_at_consistency",
        ),
        Index("ix_notifications_household_is_read", "household_id", "is_read"),
        Index("ix_notifications_household_type", "household_id", "type"),
        Index("ix_notifications_household_created_at", "household_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    household_id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        ForeignKey("households.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    type: Mapped[str] = mapped_column(String(20), nullable=False)
    dedup_key: Mapped[str] = mapped_column(String(160), nullable=False)
    title: Mapped[str] = mapped_column(String(160), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    inventory_item_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid,
        ForeignKey("inventory_items.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    is_read: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=false(),
    )
    read_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    household: Mapped["Household"] = relationship(back_populates="notifications")
