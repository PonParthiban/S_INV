from datetime import datetime
from decimal import Decimal
import uuid

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Numeric, String, Text, Uuid, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.enums import ALLOWED_AUDIT_REASONS, ALLOWED_UNITS

_UNIT_VALUES_SQL = ", ".join(f"'{u}'" for u in ALLOWED_UNITS)
_AUDIT_REASON_SQL = ", ".join(f"'{r}'" for r in ALLOWED_AUDIT_REASONS)


class StockAudit(Base):
    """Immutable audit trail for physical stock counts and reconciliations."""

    __tablename__ = "stock_audits"
    __table_args__ = (
        CheckConstraint("length(trim(item_name)) > 0", name="non_empty_item_name"),
        CheckConstraint("recorded_quantity >= 0", name="non_negative_recorded_qty"),
        CheckConstraint("physical_quantity >= 0", name="non_negative_physical_qty"),
        CheckConstraint(f"unit IN ({_UNIT_VALUES_SQL})", name="valid_unit"),
        CheckConstraint(f"reason IN ({_AUDIT_REASON_SQL})", name="valid_reason"),
        Index("ix_stock_audits_household_audited_at", "household_id", "audited_at"),
        Index("ix_stock_audits_household_item", "household_id", "inventory_item_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    household_id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        ForeignKey("households.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    inventory_item_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid,
        ForeignKey("inventory_items.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    audited_by: Mapped[uuid.UUID | None] = mapped_column(
        Uuid,
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    consumption_record_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid,
        ForeignKey("consumption_records.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    item_name: Mapped[str] = mapped_column(String(150), nullable=False)
    unit: Mapped[str] = mapped_column(String(20), nullable=False)
    recorded_quantity: Mapped[Decimal] = mapped_column(Numeric(12, 3), nullable=False)
    physical_quantity: Mapped[Decimal] = mapped_column(Numeric(12, 3), nullable=False)
    difference: Mapped[Decimal] = mapped_column(Numeric(12, 3), nullable=False)
    reason: Mapped[str] = mapped_column(String(30), nullable=False)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    audited_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
