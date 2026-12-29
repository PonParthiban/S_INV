from datetime import datetime
from decimal import Decimal
from enum import Enum
import uuid

from pydantic import BaseModel, Field, field_validator

from app.models.enums import ItemCategory, ItemUnit


class ConsumptionSortBy(str, Enum):
    CONSUMED_AT = "consumed_at"
    ITEM_NAME = "item_name"
    QUANTITY_CONSUMED = "quantity_consumed"
    CREATED_AT = "created_at"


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

    _strip_notes = field_validator("notes", mode="before")(_strip_optional)


class ConsumptionRecordResponse(BaseModel):
    id: uuid.UUID
    household_id: uuid.UUID
    inventory_item_id: uuid.UUID | None
    item_name: str
    category: ItemCategory
    quantity_consumed: Decimal
    unit: ItemUnit
    consumed_at: datetime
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
