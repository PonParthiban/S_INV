from datetime import datetime
import uuid
from typing import TYPE_CHECKING

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, String, UniqueConstraint, Uuid, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin
from app.models.enums import ALLOWED_ROLES, HouseholdRole

if TYPE_CHECKING:
    from app.models.consumption_record import ConsumptionRecord
    from app.models.document_import import DocumentImport
    from app.models.inventory_item import InventoryItem
    from app.models.notification import Notification
    from app.models.shopping_list_item import ShoppingListItem
    from app.models.user import User

_ROLE_VALUES_SQL = ", ".join(f"'{role}'" for role in ALLOWED_ROLES)


class Household(TimestampMixin, Base):
    __tablename__ = "households"
    __table_args__ = (
        CheckConstraint("length(trim(name)) > 0", name="non_empty_name"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(120), nullable=False)

    members: Mapped[list["HouseholdMember"]] = relationship(
        back_populates="household",
        cascade="all, delete-orphan",
    )
    inventory_items: Mapped[list["InventoryItem"]] = relationship(
        back_populates="household",
        cascade="all, delete-orphan",
    )
    shopping_list_items: Mapped[list["ShoppingListItem"]] = relationship(
        back_populates="household",
        cascade="all, delete-orphan",
    )
    consumption_records: Mapped[list["ConsumptionRecord"]] = relationship(
        back_populates="household",
        cascade="all, delete-orphan",
    )
    notifications: Mapped[list["Notification"]] = relationship(
        back_populates="household",
        cascade="all, delete-orphan",
    )
    document_imports: Mapped[list["DocumentImport"]] = relationship(
        back_populates="household",
        cascade="all, delete-orphan",
    )


class HouseholdMember(Base):
    __tablename__ = "household_members"
    __table_args__ = (
        UniqueConstraint("household_id", "user_id", name="uq_household_members_household_user"),
        CheckConstraint(f"role IN ({_ROLE_VALUES_SQL})", name="valid_role"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    household_id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        ForeignKey("households.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    role: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default=HouseholdRole.MEMBER.value,
        server_default=HouseholdRole.MEMBER.value,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    household: Mapped["Household"] = relationship(back_populates="members")
    user: Mapped["User"] = relationship(back_populates="memberships")
