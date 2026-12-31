from datetime import date, datetime
from decimal import Decimal
import uuid

from sqlalchemy import (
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
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin
from app.models.enums import (
    ALLOWED_CATEGORIES,
    ALLOWED_CONSUMPTION_TRENDS,
    ALLOWED_PREDICTION_CONFIDENCES,
    ALLOWED_REJECT_REASONS,
    ALLOWED_SUGGESTION_STATUSES,
    ALLOWED_UNITS,
    ConsumptionTrend,
    PredictionConfidence,
    SuggestionStatus,
)

_CATEGORY_VALUES_SQL = ", ".join(f"'{c}'" for c in ALLOWED_CATEGORIES)
_UNIT_VALUES_SQL = ", ".join(f"'{u}'" for u in ALLOWED_UNITS)
_CONFIDENCE_VALUES_SQL = ", ".join(f"'{c}'" for c in ALLOWED_PREDICTION_CONFIDENCES)
_TREND_VALUES_SQL = ", ".join(f"'{t}'" for t in ALLOWED_CONSUMPTION_TRENDS)
_SUGGESTION_STATUS_SQL = ", ".join(f"'{s}'" for s in ALLOWED_SUGGESTION_STATUSES)
_REJECT_REASON_SQL = ", ".join(f"'{r}'" for r in ALLOWED_REJECT_REASONS)


class ConsumptionPrediction(Base):
    """Rolling consumption prediction snapshot stored separately from actual records."""

    __tablename__ = "consumption_predictions"
    __table_args__ = (
        CheckConstraint("length(trim(item_name)) > 0", name="non_empty_item_name"),
        CheckConstraint(f"category IN ({_CATEGORY_VALUES_SQL})", name="valid_category"),
        CheckConstraint(f"unit IN ({_UNIT_VALUES_SQL})", name="valid_unit"),
        CheckConstraint(f"confidence IN ({_CONFIDENCE_VALUES_SQL})", name="valid_confidence"),
        CheckConstraint(f"trend_direction IN ({_TREND_VALUES_SQL})", name="valid_trend"),
        CheckConstraint("records_used >= 0", name="non_negative_records_used"),
        CheckConstraint("window_days >= 1", name="positive_window_days"),
        CheckConstraint(
            "predicted_daily_quantity IS NULL OR predicted_daily_quantity >= 0",
            name="non_negative_predicted_daily",
        ),
        CheckConstraint(
            "actual_quantity IS NULL OR actual_quantity >= 0",
            name="non_negative_actual_qty",
        ),
        Index("ix_consumption_predictions_household_date", "household_id", "prediction_date"),
        Index("ix_consumption_predictions_household_item", "household_id", "inventory_item_id"),
        Index(
            "uq_consumption_predictions_hh_item_date",
            "household_id",
            "inventory_item_id",
            "prediction_date",
            unique=True,
            postgresql_where=text("inventory_item_id IS NOT NULL"),
            sqlite_where=text("inventory_item_id IS NOT NULL"),
        ),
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
    item_name: Mapped[str] = mapped_column(String(150), nullable=False)
    category: Mapped[str] = mapped_column(String(30), nullable=False)
    unit: Mapped[str] = mapped_column(String(20), nullable=False)
    prediction_date: Mapped[date] = mapped_column(Date, nullable=False)
    window_days: Mapped[int] = mapped_column(Integer, nullable=False, default=90)
    records_used: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    unique_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    span_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    total_consumed: Mapped[Decimal | None] = mapped_column(Numeric(12, 3), nullable=True)
    last_consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    days_since_last_consumption: Mapped[int | None] = mapped_column(Integer, nullable=True)
    inactive_detected: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("false"),
    )
    outliers_excluded_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default="0",
    )

    predicted_daily_quantity: Mapped[Decimal | None] = mapped_column(Numeric(12, 3), nullable=True)
    predicted_weekly_quantity: Mapped[Decimal | None] = mapped_column(Numeric(12, 3), nullable=True)
    moving_avg_daily: Mapped[Decimal | None] = mapped_column(Numeric(12, 3), nullable=True)
    weighted_avg_daily: Mapped[Decimal | None] = mapped_column(Numeric(12, 3), nullable=True)
    avg_interval_days: Mapped[float | None] = mapped_column(Float, nullable=True)
    coefficient_of_variation: Mapped[float | None] = mapped_column(Float, nullable=True)
    weekday_factor: Mapped[float | None] = mapped_column(Float, nullable=True)

    trend_direction: Mapped[str] = mapped_column(
        String(25),
        nullable=False,
        default=ConsumptionTrend.INSUFFICIENT_DATA.value,
    )
    trend_change_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    behavior_shift_detected: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    confidence: Mapped[str] = mapped_column(
        String(25),
        nullable=False,
        default=PredictionConfidence.INSUFFICIENT_DATA.value,
    )
    confidence_reason: Mapped[str] = mapped_column(Text, nullable=False)
    estimated_days_remaining: Mapped[float | None] = mapped_column(Float, nullable=True)

    # Learning feedback columns populated when actual confirmed consumption is logged
    actual_quantity: Mapped[Decimal | None] = mapped_column(Numeric(12, 3), nullable=True)
    error_amount: Mapped[Decimal | None] = mapped_column(Numeric(12, 3), nullable=True)
    user_corrected: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    evaluated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )


class ConsumptionSuggestion(TimestampMixin, Base):
    """Optional user-confirmed consumption prompt (never auto-deducts stock)."""

    __tablename__ = "consumption_suggestions"
    __table_args__ = (
        CheckConstraint("length(trim(item_name)) > 0", name="non_empty_item_name"),
        CheckConstraint("suggested_quantity > 0", name="positive_suggested_quantity"),
        CheckConstraint(
            "confirmed_quantity IS NULL OR confirmed_quantity > 0",
            name="positive_confirmed_quantity",
        ),
        CheckConstraint(f"category IN ({_CATEGORY_VALUES_SQL})", name="valid_category"),
        CheckConstraint(f"unit IN ({_UNIT_VALUES_SQL})", name="valid_unit"),
        CheckConstraint(f"confidence IN ({_CONFIDENCE_VALUES_SQL})", name="valid_confidence"),
        CheckConstraint(f"status IN ({_SUGGESTION_STATUS_SQL})", name="valid_status"),
        CheckConstraint(
            f"reject_reason IS NULL OR reject_reason IN ({_REJECT_REASON_SQL})",
            name="valid_reject_reason",
        ),
        UniqueConstraint(
            "household_id",
            "inventory_item_id",
            "suggestion_date",
            name="uq_consumption_suggestions_hh_item_date",
        ),
        Index("ix_consumption_suggestions_household_status", "household_id", "status"),
        Index("ix_consumption_suggestions_household_date", "household_id", "suggestion_date"),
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
    prediction_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid,
        ForeignKey("consumption_predictions.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    consumption_record_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid,
        ForeignKey("consumption_records.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    responded_by: Mapped[uuid.UUID | None] = mapped_column(
        Uuid,
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    item_name: Mapped[str] = mapped_column(String(150), nullable=False)
    category: Mapped[str] = mapped_column(String(30), nullable=False)
    unit: Mapped[str] = mapped_column(String(20), nullable=False)
    suggested_quantity: Mapped[Decimal] = mapped_column(Numeric(12, 3), nullable=False)
    confirmed_quantity: Mapped[Decimal | None] = mapped_column(Numeric(12, 3), nullable=True)
    suggestion_date: Mapped[date] = mapped_column(Date, nullable=False)
    status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default=SuggestionStatus.PENDING.value,
        server_default=SuggestionStatus.PENDING.value,
    )
    confidence: Mapped[str] = mapped_column(String(25), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    reject_reason: Mapped[str | None] = mapped_column(String(30), nullable=True)
    reject_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    responded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
