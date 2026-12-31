from datetime import date, datetime
from decimal import Decimal
from enum import Enum
import uuid

from pydantic import BaseModel, Field, field_validator

from app.models.enums import (
    ConsumptionSource,
    ConsumptionTrend,
    ItemCategory,
    ItemUnit,
    PredictionConfidence,
    SuggestionRejectReason,
    SuggestionStatus,
)


class ConsumptionSortBy(str, Enum):
    CONSUMED_AT = "consumed_at"
    ITEM_NAME = "item_name"
    QUANTITY_CONSUMED = "quantity_consumed"
    CREATED_AT = "created_at"


class AnalyticsPeriod(str, Enum):
    DAILY = "daily"
    WEEKLY = "weekly"
    MONTHLY = "monthly"


class SuggestionAction(str, Enum):
    CONFIRM = "CONFIRM"
    EDIT = "EDIT"
    REJECT = "REJECT"
    IGNORE = "IGNORE"


def _strip_optional(value: object) -> object:
    if isinstance(value, str):
        trimmed = value.strip()
        return trimmed if trimmed else None
    return value


class ConsumptionCreateRequest(BaseModel):
    inventory_item_id: uuid.UUID
    quantity_consumed: Decimal = Field(
        gt=0,
        max_digits=12,
        decimal_places=3,
        allow_inf_nan=False,
    )
    consumed_at: datetime | None = None
    notes: str | None = Field(default=None, max_length=500)
    reject_reason: SuggestionRejectReason | None = None
    reject_note: str | None = Field(default=None, max_length=500)

    _strip_notes = field_validator("notes", mode="before")(_strip_optional)
    _strip_reject_note = field_validator("reject_note", mode="before")(_strip_optional)


class ConsumptionRecordResponse(BaseModel):
    id: uuid.UUID
    household_id: uuid.UUID
    inventory_item_id: uuid.UUID | None
    recorded_by: uuid.UUID | None = None
    item_name: str
    category: ItemCategory
    quantity_consumed: Decimal
    unit: ItemUnit
    consumed_at: datetime
    source: ConsumptionSource = ConsumptionSource.MANUAL
    notes: str | None
    created_at: datetime


class ConsumptionListResponse(BaseModel):
    items: list[ConsumptionRecordResponse]
    total: int
    page: int
    page_size: int
    total_pages: int


class TopConsumedItem(BaseModel):
    item_name: str
    unit: ItemUnit
    total_quantity: Decimal
    record_count: int


class ConsumptionSummaryResponse(BaseModel):
    total_records: int
    quantity_by_unit: dict[str, Decimal]
    category_counts: dict[str, int]
    top_items: list[TopConsumedItem]


class ItemIntelligenceResponse(BaseModel):
    inventory_item_id: uuid.UUID | None
    item_name: str
    category: ItemCategory
    unit: ItemUnit
    records_used: int
    unique_days: int
    span_days: int
    total_consumed: Decimal
    last_consumed_at: datetime | None
    avg_interval_days: float | None
    frequency_per_week: float | None
    moving_avg_daily: Decimal | None
    weighted_avg_daily: Decimal | None
    avg_daily_consumption: Decimal | None
    avg_weekly_consumption: Decimal | None
    predicted_daily_quantity: Decimal | None
    predicted_weekly_quantity: Decimal | None
    weekday_factor: float | None
    coefficient_of_variation: float | None
    trend_direction: ConsumptionTrend
    trend_change_pct: float | None
    behavior_shift_detected: bool
    confidence: PredictionConfidence
    confidence_reason: str
    current_stock: Decimal | None
    estimated_days_remaining: float | None
    estimated_depletion_date: date | None = None
    days_since_last_consumption: int | None = None
    inactive_detected: bool = False
    outliers_excluded_count: int = 0
    pattern_label: str


class ConsumptionAnalyticsResponse(BaseModel):
    period: AnalyticsPeriod
    window_days: int
    as_of_date: date
    total_records: int
    tracked_items_count: int
    behavior_shifts_count: int
    items: list[ItemIntelligenceResponse]


class ConsumptionPredictionsResponse(BaseModel):
    as_of_date: date
    generated_at: datetime | None = None
    items: list[ItemIntelligenceResponse]


class ConsumptionTrendBucket(BaseModel):
    label: str
    start_date: date
    end_date: date
    actual_quantity: Decimal
    predicted_quantity: Decimal | None = None


class ConsumptionTrendSeries(BaseModel):
    inventory_item_id: uuid.UUID | None
    item_name: str
    unit: ItemUnit
    confidence: PredictionConfidence
    inactive_detected: bool = False
    buckets: list[ConsumptionTrendBucket]


class ConsumptionTrendsResponse(BaseModel):
    period: AnalyticsPeriod
    as_of_date: date
    series: list[ConsumptionTrendSeries]


class PredictionHistoryRecordResponse(BaseModel):
    id: uuid.UUID
    inventory_item_id: uuid.UUID | None
    item_name: str
    category: ItemCategory
    unit: ItemUnit
    prediction_date: date
    window_days: int
    records_used: int
    predicted_daily_quantity: Decimal | None
    predicted_weekly_quantity: Decimal | None
    moving_avg_daily: Decimal | None
    weighted_avg_daily: Decimal | None
    trend_direction: ConsumptionTrend
    trend_change_pct: float | None
    behavior_shift_detected: bool
    confidence: PredictionConfidence
    confidence_reason: str
    estimated_days_remaining: float | None
    actual_quantity: Decimal | None
    error_amount: Decimal | None
    user_corrected: bool
    evaluated_at: datetime | None
    created_at: datetime


class PredictionAccuracySummary(BaseModel):
    evaluated_count: int
    mean_absolute_error: float | None
    mean_percentage_error: float | None
    correction_count: int


class PredictionHistoryResponse(BaseModel):
    items: list[PredictionHistoryRecordResponse]
    accuracy: PredictionAccuracySummary


class ConsumptionSuggestionResponse(BaseModel):
    id: uuid.UUID
    household_id: uuid.UUID
    inventory_item_id: uuid.UUID | None
    prediction_id: uuid.UUID | None
    consumption_record_id: uuid.UUID | None
    responded_by: uuid.UUID | None
    item_name: str
    category: ItemCategory
    unit: ItemUnit
    suggested_quantity: Decimal
    confirmed_quantity: Decimal | None
    suggestion_date: date
    status: SuggestionStatus
    confidence: PredictionConfidence
    message: str
    reject_reason: SuggestionRejectReason | None = None
    reject_note: str | None = None
    responded_at: datetime | None
    created_at: datetime
    updated_at: datetime


class SuggestionRespondRequest(BaseModel):
    action: SuggestionAction
    quantity_consumed: Decimal | None = Field(
        default=None,
        gt=0,
        max_digits=12,
        decimal_places=3,
        allow_inf_nan=False,
    )
    consumed_at: datetime | None = None
    notes: str | None = Field(default=None, max_length=500)
    reject_reason: SuggestionRejectReason | None = None
    reject_note: str | None = Field(default=None, max_length=500)

    _strip_notes = field_validator("notes", mode="before")(_strip_optional)
    _strip_reject_note = field_validator("reject_note", mode="before")(_strip_optional)


class SuggestionRespondResponse(BaseModel):
    suggestion: ConsumptionSuggestionResponse
    consumption_record: ConsumptionRecordResponse | None = None
