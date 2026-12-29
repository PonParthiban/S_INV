from datetime import date, datetime
from decimal import Decimal
import uuid
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    Uuid,
    false,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin
from app.models.enums import (
    ALLOWED_DOCUMENT_TYPES,
    ALLOWED_PROCESSING_STATUSES,
    DocumentProcessingStatus,
    DocumentType,
)

if TYPE_CHECKING:
    from app.models.household import Household

_DOC_TYPE_SQL = ", ".join(f"'{t}'" for t in ALLOWED_DOCUMENT_TYPES)
_STATUS_SQL = ", ".join(f"'{s}'" for s in ALLOWED_PROCESSING_STATUSES)


class DocumentImport(TimestampMixin, Base):
    __tablename__ = "document_imports"
    __table_args__ = (
        CheckConstraint(f"document_type IN ({_DOC_TYPE_SQL})", name="valid_document_type"),
        CheckConstraint(f"processing_status IN ({_STATUS_SQL})", name="valid_processing_status"),
        CheckConstraint("file_size_bytes > 0", name="positive_file_size"),
        CheckConstraint("page_count >= 1", name="positive_page_count"),
        CheckConstraint(
            "((NOT is_applied) AND applied_at IS NULL) OR (is_applied AND applied_at IS NOT NULL)",
            name="applied_at_consistency",
        ),
        Index("ix_document_imports_household_status", "household_id", "processing_status"),
        Index("ix_document_imports_household_type", "household_id", "document_type"),
        Index("ix_document_imports_household_created_at", "household_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    household_id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        ForeignKey("households.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    uploaded_by: Mapped[uuid.UUID | None] = mapped_column(
        Uuid,
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    original_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    stored_filename: Mapped[str] = mapped_column(String(120), nullable=False, unique=True)
    content_type: Mapped[str] = mapped_column(String(64), nullable=False)
    file_size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    page_count: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    document_type: Mapped[str] = mapped_column(
        String(30),
        nullable=False,
        default=DocumentType.UNKNOWN.value,
        server_default=DocumentType.UNKNOWN.value,
    )
    processing_status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default=DocumentProcessingStatus.PENDING.value,
        server_default=DocumentProcessingStatus.PENDING.value,
    )
    extracted_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    extracted_data: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    ocr_engine: Mapped[str | None] = mapped_column(String(40), nullable=True)
    ocr_confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_applied: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=false(),
    )
    applied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    applied_summary: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)

    household: Mapped["Household"] = relationship(back_populates="document_imports")
    receipt_prices: Mapped[list["ReceiptPrice"]] = relationship(
        back_populates="document_import",
        cascade="all, delete-orphan",
    )


class ReceiptPrice(Base):
    """Stores receipt line-item price history separately from inventory quantities."""

    __tablename__ = "receipt_prices"
    __table_args__ = (
        CheckConstraint("quantity IS NULL OR quantity > 0", name="positive_quantity"),
        CheckConstraint("unit_price IS NULL OR unit_price >= 0", name="non_negative_unit_price"),
        CheckConstraint("line_total IS NULL OR line_total >= 0", name="non_negative_line_total"),
        Index("ix_receipt_prices_household_item", "household_id", "inventory_item_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    household_id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        ForeignKey("households.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    document_import_id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        ForeignKey("document_imports.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    inventory_item_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid,
        ForeignKey("inventory_items.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    item_name: Mapped[str] = mapped_column(String(150), nullable=False)
    store_name: Mapped[str | None] = mapped_column(String(150), nullable=True)
    purchase_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    quantity: Mapped[Decimal | None] = mapped_column(Numeric(12, 3), nullable=True)
    unit: Mapped[str | None] = mapped_column(String(20), nullable=True)
    unit_price: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    line_total: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    document_import: Mapped["DocumentImport"] = relationship(back_populates="receipt_prices")
