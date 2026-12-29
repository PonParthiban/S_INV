from datetime import date
from decimal import Decimal
import uuid
from typing import TYPE_CHECKING

from sqlalchemy import CheckConstraint, Date, ForeignKey, Index, Numeric, String, Uuid
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin
from app.models.enums import ALLOWED_CATEGORIES, ALLOWED_UNITS

if TYPE_CHECKING:
    from app.models.household import Household

_CATEGORY_VALUES_SQL = ", ".join(f"'{category}'" for category in ALLOWED_CATEGORIES)
_UNIT_VALUES_SQL = ", ".join(f"'{unit}'" for unit in ALLOWED_UNITS)


class InventoryItem(TimestampMixin, Base):
    __tablename__ = "inventory_items"
    __table_args__ = (
        CheckConstraint("length(trim(name)) > 0", name="non_empty_name"),
        CheckConstraint("quantity >= 0", name="non_negative_quantity"),
        CheckConstraint("minimum_stock >= 0", name="non_negative_minimum_stock"),
        CheckConstraint(f"category IN ({_CATEGORY_VALUES_SQL})", name="valid_category"),
        CheckConstraint(f"unit IN ({_UNIT_VALUES_SQL})", name="valid_unit"),
        Index("ix_inventory_items_household_category", "household_id", "category"),
        Index("ix_inventory_items_household_updated_at", "household_id", "updated_at"),
        Index("ix_inventory_items_household_name", "household_id", "name"),
        Index("ix_inventory_items_household_expiry_date", "household_id", "expiry_date"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    household_id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        ForeignKey("households.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    name: Mapped[str] = mapped_column(String(150), nullable=False)
    category: Mapped[str] = mapped_column(String(30), nullable=False)
    quantity: Mapped[Decimal] = mapped_column(
        Numeric(12, 3),
        nullable=False,
        default=Decimal("0"),
        server_default="0",
    )
    unit: Mapped[str] = mapped_column(String(20), nullable=False)
    minimum_stock: Mapped[Decimal] = mapped_column(
        Numeric(12, 3),
        nullable=False,
        default=Decimal("0"),
        server_default="0",
    )
    expiry_date: Mapped[date | None] = mapped_column(Date, nullable=True)

    household: Mapped["Household"] = relationship(back_populates="inventory_items")
