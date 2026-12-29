from datetime import datetime
from decimal import Decimal
from enum import Enum
import uuid

from pydantic import BaseModel, Field, field_validator

from app.models.enums import ItemCategory, ItemUnit


class ShoppingListSortBy(str, Enum):
    CREATED_AT = "created_at"
    NAME = "name"


def _strip_required(value: object) -> object:
    if isinstance(value, str):
        return value.strip()
    return value


def _strip_optional(value: object) -> object:
    if isinstance(value, str):
        trimmed = value.strip()
        return trimmed if trimmed else None
    return value


class ShoppingListItemCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=150)
    category: ItemCategory
    quantity: Decimal = Field(
        default=Decimal("1"),
        gt=0,
        max_digits=12,
        decimal_places=3,
        allow_inf_nan=False,
    )
    unit: ItemUnit
    notes: str | None = Field(default=None, max_length=500)

    _strip_name = field_validator("name", mode="before")(_strip_required)
    _strip_notes = field_validator("notes", mode="before")(_strip_optional)


class ShoppingListItemUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=150)
    category: ItemCategory | None = None
    quantity: Decimal | None = Field(
        default=None,
        gt=0,
        max_digits=12,
        decimal_places=3,
        allow_inf_nan=False,
    )
    unit: ItemUnit | None = None
    is_purchased: bool | None = None
    notes: str | None = Field(default=None, max_length=500)

    _strip_name = field_validator("name", mode="before")(_strip_required)
    _strip_notes = field_validator("notes", mode="before")(_strip_optional)


class ShoppingListItemResponse(BaseModel):
    id: uuid.UUID
    household_id: uuid.UUID
    name: str
    category: ItemCategory
    quantity: Decimal
    unit: ItemUnit
    is_purchased: bool
    purchased_at: datetime | None
    notes: str | None
    created_at: datetime
    updated_at: datetime


class ShoppingListResponse(BaseModel):
    items: list[ShoppingListItemResponse]
    total: int
    page: int
    page_size: int
    total_pages: int


class ShoppingListSummaryResponse(BaseModel):
    total_items: int
    pending_count: int
    purchased_count: int
    category_counts: dict[str, int]
