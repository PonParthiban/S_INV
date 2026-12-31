from datetime import date, datetime
from decimal import Decimal
import uuid

from pydantic import BaseModel


class ReceiptPriceResponse(BaseModel):
    id: uuid.UUID
    household_id: uuid.UUID
    document_import_id: uuid.UUID
    inventory_item_id: uuid.UUID | None
    item_name: str
    store_name: str | None
    purchase_date: date | None
    quantity: Decimal | None
    unit: str | None
    unit_price: Decimal | None
    line_total: Decimal | None
    created_at: datetime


class ReceiptPriceListResponse(BaseModel):
    items: list[ReceiptPriceResponse]
    total: int
    page: int
    page_size: int
    total_pages: int


class StoreSpendSummary(BaseModel):
    store_name: str
    record_count: int
    total_spend: Decimal


class PriceSummaryResponse(BaseModel):
    total_records: int
    distinct_items: int
    distinct_stores: int
    total_spend: Decimal
    top_stores: list[StoreSpendSummary]
    latest_purchases: list[ReceiptPriceResponse]


class ItemPriceStats(BaseModel):
    record_count: int
    min_unit_price: Decimal | None
    max_unit_price: Decimal | None
    avg_unit_price: Decimal | None
    latest_unit_price: Decimal | None
    latest_purchase_date: date | None
    latest_store_name: str | None


class ItemPriceHistoryResponse(BaseModel):
    item_name: str
    stats: ItemPriceStats
    entries: list[ReceiptPriceResponse]
