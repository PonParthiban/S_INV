from datetime import datetime
from decimal import Decimal
import uuid
from typing import TYPE_CHECKING

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Numeric,
    String,
    Text,
    Uuid,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from app.models.enums import (
    ALLOWED_CATEGORIES,
    ALLOWED_CONSUMPTION_SOURCES,
    ALLOWED_UNITS,
    ConsumptionSource,
)

if TYPE_CHECKING:
    from app.models.household import Household

_CATEGORY_VALUES_SQL = ", ".join(f"'{category}'" for category in ALLOWED_CATEGORIES)
_UNIT_VALUES_SQL = ", ".join(f"'{unit}'" for unit in ALLOWED_UNITS)
_SOURCE_VALUES_SQL = ", ".join(f"'{source}'" for source in ALLOWED_CONSUMPTION_SOURCES)


class ConsumptionRecord(Base):
    __tablename__ = "consumption_records"
    __table_args__ = (
        CheckConstraint("length(trim(item_name)) > 0", name="non_empty_item_name"),
        CheckConstraint("quantity_consumed > 0", name="positive_quantity"),
        CheckConstraint(f"category IN ({_CATEGORY_VALUES_SQL})", name="valid_category"),
        CheckConstraint(f"unit IN ({_UNIT_VALUES_SQL})", name="valid_unit"),
        CheckConstraint(f"source IN ({_SOURCE_VALUES_SQL})", name="valid_source"),
        Index("ix_consumption_records_household_consumed_at", "household_id", "consumed_at"),
        Index("ix_consumption_records_household_category", "household_id", "category"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    household_id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        ForeignKey("households.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    # Nullable with ON DELETE SET NULL so history survives inventory item deletion.
    inventory_item_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid,
        ForeignKey("inventory_items.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    item_name: Mapped[str] = mapped_column(String(150), nullable=False)
    category: Mapped[str] = mapped_column(String(30), nullable=False)
    quantity_consumed: Mapped[Decimal] = mapped_column(Numeric(12, 3), nullable=False)
    unit: Mapped[str] = mapped_column(String(20), nullable=False)
    consumed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    # Nullable with ON DELETE SET NULL so history survives user deletion.
    recorded_by: Mapped[uuid.UUID | None] = mapped_column(
        Uuid,
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    source: Mapped[str] = mapped_column(
        String(25),
        nullable=False,
        default=ConsumptionSource.MANUAL.value,
        server_default=ConsumptionSource.MANUAL.value,
    )
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    household: Mapped["Household"] = relationship(back_populates="consumption_records")
