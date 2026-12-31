from datetime import datetime
from decimal import Decimal
import uuid
from typing import TYPE_CHECKING

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Numeric,
    String,
    Text,
    Uuid,
    false,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin
from app.models.enums import ALLOWED_CATEGORIES, ALLOWED_UNITS

if TYPE_CHECKING:
    from app.models.household import Household

_CATEGORY_VALUES_SQL = ", ".join(f"'{category}'" for category in ALLOWED_CATEGORIES)
_UNIT_VALUES_SQL = ", ".join(f"'{unit}'" for unit in ALLOWED_UNITS)


class ShoppingListItem(TimestampMixin, Base):
    __tablename__ = "shopping_list_items"
    __table_args__ = (
        CheckConstraint("length(trim(name)) > 0", name="non_empty_name"),
        CheckConstraint("quantity > 0", name="positive_quantity"),
        CheckConstraint(f"category IN ({_CATEGORY_VALUES_SQL})", name="valid_category"),
        CheckConstraint(f"unit IN ({_UNIT_VALUES_SQL})", name="valid_unit"),
        CheckConstraint(
            "((NOT is_purchased) AND purchased_at IS NULL) OR (is_purchased AND purchased_at IS NOT NULL)",
            name="purchased_at_consistency",
        ),
        Index("ix_shopping_list_items_household_purchased", "household_id", "is_purchased"),
        Index("ix_shopping_list_items_household_category", "household_id", "category"),
        Index("ix_shopping_list_items_household_created_at", "household_id", "created_at"),
        Index(
            "uq_shopping_list_items_pending_hh_lower_name",
            "household_id",
            text("lower(name)"),
            unique=True,
            postgresql_where=text("is_purchased = false"),
            sqlite_where=text("is_purchased = 0"),
        ),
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
        default=Decimal("1"),
        server_default="1",
    )
    unit: Mapped[str] = mapped_column(String(20), nullable=False)
    is_purchased: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=false(),
    )
    purchased_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    restocked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    restocked_inventory_item_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid,
        ForeignKey(
            "inventory_items.id",
            name="fk_shopping_list_items_restocked_inv_item",
            ondelete="SET NULL",
        ),
        nullable=True,
        index=True,
    )
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    household: Mapped["Household"] = relationship(back_populates="shopping_list_items")
