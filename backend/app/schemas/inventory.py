from datetime import datetime
from decimal import Decimal
from enum import Enum
import uuid

from pydantic import BaseModel, Field, field_validator

from app.models.enums import ItemCategory, ItemUnit


class StockStatus(str, Enum):
    OUT_OF_STOCK = "OUT_OF_STOCK"
    LOW_STOCK = "LOW_STOCK"
    IN_STOCK = "IN_STOCK"


class InventorySortBy(str, Enum):
    NAME = "name"
    QUANTITY = "quantity"
    CREATED_AT = "created_at"
    UPDATED_AT = "updated_at"


class SortOrder(str, Enum):
    ASC = "asc"
    DESC = "desc"


def compute_stock_status(quantity: Decimal, minimum_stock: Decimal) -> StockStatus:
    if quantity == 0:
        return StockStatus.OUT_OF_STOCK
    if quantity <= minimum_stock:
        return StockStatus.LOW_STOCK
    return StockStatus.IN_STOCK


def _strip_string(value: object) -> object:
    if isinstance(value, str):
        return value.strip()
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

    _strip_name = field_validator("name", mode="before")(_strip_string)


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

    _strip_name = field_validator("name", mode="before")(_strip_string)


class QuantityUpdateRequest(BaseModel):
    delta: Decimal = Field(max_digits=12, decimal_places=3, allow_inf_nan=False)


class InventoryItemResponse(BaseModel):
    id: uuid.UUID
    household_id: uuid.UUID
    name: str
    category: ItemCategory
    quantity: Decimal
    unit: ItemUnit
    minimum_stock: Decimal
    stock_status: StockStatus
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
