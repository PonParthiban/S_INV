from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from enum import Enum
import uuid

from pydantic import BaseModel, Field, field_validator

from app.models.enums import ItemCategory, ItemUnit, StockAuditReason


class StockStatus(str, Enum):
    OUT_OF_STOCK = "OUT_OF_STOCK"
    LOW_STOCK = "LOW_STOCK"
    IN_STOCK = "IN_STOCK"


class ExpiryStatus(str, Enum):
    EXPIRED = "EXPIRED"
    EXPIRING_TODAY = "EXPIRING_TODAY"
    EXPIRING_SOON = "EXPIRING_SOON"
    SAFE = "SAFE"
    NO_EXPIRY = "NO_EXPIRY"


class InventorySortBy(str, Enum):
    NAME = "name"
    QUANTITY = "quantity"
    CREATED_AT = "created_at"
    UPDATED_AT = "updated_at"
    EXPIRY_DATE = "expiry_date"


class SortOrder(str, Enum):
    ASC = "asc"
    DESC = "desc"


def get_server_today() -> date:
    """Return the current calendar date in UTC for consistent expiry checks."""
    return datetime.now(timezone.utc).date()


def compute_stock_status(quantity: Decimal, minimum_stock: Decimal) -> StockStatus:
    if quantity == 0:
        return StockStatus.OUT_OF_STOCK
    if quantity <= minimum_stock:
        return StockStatus.LOW_STOCK
    return StockStatus.IN_STOCK


def compute_expiry_status(expiry_date: date | None, today: date | None = None) -> ExpiryStatus:
    if expiry_date is None:
        return ExpiryStatus.NO_EXPIRY
    current = today if today is not None else get_server_today()
    if expiry_date < current:
        return ExpiryStatus.EXPIRED
    if expiry_date == current:
        return ExpiryStatus.EXPIRING_TODAY
    if expiry_date <= current + timedelta(days=7):
        return ExpiryStatus.EXPIRING_SOON
    return ExpiryStatus.SAFE


def _strip_string(value: object) -> object:
    if isinstance(value, str):
        return value.strip()
    return value


def _empty_string_to_none(value: object) -> object:
    if isinstance(value, str) and value.strip() == "":
        return None
    return value


class InventoryItemCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=150)
    category: ItemCategory
    quantity: Decimal = Field(ge=0, max_digits=12, decimal_places=3, allow_inf_nan=False)
    unit: ItemUnit
    minimum_stock: Decimal = Field(
        default=Decimal("0"),
        ge=0,
        max_digits=12,
        decimal_places=3,
        allow_inf_nan=False,
    )
    expiry_date: date | None = None

    _strip_name = field_validator("name", mode="before")(_strip_string)
    _normalize_expiry = field_validator("expiry_date", mode="before")(_empty_string_to_none)


class InventoryItemUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=150)
    category: ItemCategory | None = None
    quantity: Decimal | None = Field(
        default=None,
        ge=0,
        max_digits=12,
        decimal_places=3,
        allow_inf_nan=False,
    )
    unit: ItemUnit | None = None
    minimum_stock: Decimal | None = Field(
        default=None,
        ge=0,
        max_digits=12,
        decimal_places=3,
        allow_inf_nan=False,
    )
    expiry_date: date | None = None

    _strip_name = field_validator("name", mode="before")(_strip_string)
    _normalize_expiry = field_validator("expiry_date", mode="before")(_empty_string_to_none)


class QuantityUpdateRequest(BaseModel):
    delta: Decimal = Field(max_digits=12, decimal_places=3, allow_inf_nan=False)
    record_as_consumption: bool = False
    notes: str | None = Field(default=None, max_length=500)

    @field_validator("notes", mode="before")
    @classmethod
    def _clean_notes(cls, value: object) -> object:
        if isinstance(value, str):
            trimmed = value.strip()
            return trimmed if trimmed else None
        return value


class StockAuditRequest(BaseModel):
    physical_quantity: Decimal = Field(ge=0, max_digits=12, decimal_places=3, allow_inf_nan=False)
    reason: StockAuditReason
    notes: str | None = Field(default=None, max_length=500)

    @field_validator("notes", mode="before")
    @classmethod
    def _clean_notes(cls, value: object) -> object:
        if isinstance(value, str):
            trimmed = value.strip()
            return trimmed if trimmed else None
        return value


class StockAuditRecordResponse(BaseModel):
    id: uuid.UUID
    household_id: uuid.UUID
    inventory_item_id: uuid.UUID | None
    audited_by: uuid.UUID | None
    consumption_record_id: uuid.UUID | None
    item_name: str
    unit: ItemUnit
    recorded_quantity: Decimal
    physical_quantity: Decimal
    difference: Decimal
    reason: StockAuditReason
    notes: str | None
    audited_at: datetime


class InventoryItemResponse(BaseModel):
    id: uuid.UUID
    household_id: uuid.UUID
    name: str
    category: ItemCategory
    quantity: Decimal
    unit: ItemUnit
    minimum_stock: Decimal
    stock_status: StockStatus
    expiry_date: date | None
    expiry_status: ExpiryStatus
    created_at: datetime
    updated_at: datetime


class InventoryListResponse(BaseModel):
    items: list[InventoryItemResponse]
    total: int
    page: int
    page_size: int
    total_pages: int


class InventorySummaryResponse(BaseModel):
    total_items: int
    in_stock_count: int
    low_stock_count: int
    out_of_stock_count: int
    category_counts: dict[str, int]
    quantity_by_unit: dict[str, Decimal]
    recently_updated: list[InventoryItemResponse]


class ExpirySummaryResponse(BaseModel):
    as_of_date: date
    timezone: str = "UTC"
    total_with_expiry: int
    expired_count: int
    expiring_today_count: int
    expiring_within_3_days_count: int
    expiring_within_7_days_count: int
    expiring_within_30_days_count: int
    no_expiry_count: int
    upcoming_items: list[InventoryItemResponse]
