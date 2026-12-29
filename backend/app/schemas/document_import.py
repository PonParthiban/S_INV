from datetime import date, datetime
from decimal import Decimal
from enum import Enum
import uuid
from typing import Any

from pydantic import BaseModel, Field, field_validator

from app.models.enums import DocumentProcessingStatus, DocumentType, ItemCategory, ItemUnit


class ReceiptConfirmAction(str, Enum):
    INCREASE = "increase"
    CREATE = "create"
    SKIP = "skip"


class ImportDestination(str, Enum):
    INVENTORY = "INVENTORY"
    SHOPPING_LIST = "SHOPPING_LIST"


class ExtractedItem(BaseModel):
    name: str = Field(min_length=1, max_length=150)
    category: ItemCategory | None = None
    quantity: Decimal | None = Field(default=None, gt=0, max_digits=12, decimal_places=3, allow_inf_nan=False)
    unit: ItemUnit | None = None
    unit_price: Decimal | None = Field(default=None, ge=0, max_digits=12, decimal_places=2, allow_inf_nan=False)
    line_total: Decimal | None = Field(default=None, ge=0, max_digits=12, decimal_places=2, allow_inf_nan=False)
    notes: str | None = Field(default=None, max_length=500)
    confidence: float | None = Field(default=None, ge=0, le=100)
    needs_review: bool = False
    review_reasons: list[str] = Field(default_factory=list)

    @field_validator("name", mode="before")
    @classmethod
    def _strip_name(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value


class ExtractedDocumentData(BaseModel):
    document_type: DocumentType
    store_name: str | None = Field(default=None, max_length=150)
    purchase_date: date | None = None
    total_amount: Decimal | None = Field(default=None, ge=0, max_digits=12, decimal_places=2, allow_inf_nan=False)
    items: list[ExtractedItem] = Field(default_factory=list)
    overall_confidence: float | None = Field(default=None, ge=0, le=100)
    warnings: list[str] = Field(default_factory=list)


class DocumentImportResponse(BaseModel):
    id: uuid.UUID
    household_id: uuid.UUID
    uploaded_by: uuid.UUID | None
    original_filename: str
    content_type: str
    file_size_bytes: int
    page_count: int
    document_type: DocumentType
    processing_status: DocumentProcessingStatus
    extracted_text: str | None
    extracted_data: dict[str, Any] | None
    ocr_engine: str | None
    ocr_confidence: float | None
    error_message: str | None
    is_applied: bool
    applied_at: datetime | None
    applied_summary: dict[str, Any] | None
    created_at: datetime
    updated_at: datetime


class DocumentImportListResponse(BaseModel):
    items: list[DocumentImportResponse]
    total: int
    page: int
    page_size: int
    total_pages: int


class DocumentClassificationUpdateRequest(BaseModel):
    document_type: DocumentType
    reextract: bool = True


class DocumentExtractionResponse(BaseModel):
    document_id: uuid.UUID
    document_type: DocumentType
    processing_status: DocumentProcessingStatus
    ocr_engine: str | None
    ocr_confidence: float | None
    extracted_text: str | None
    extracted_data: ExtractedDocumentData | None


class DocumentExtractionUpdateRequest(BaseModel):
    extracted_data: ExtractedDocumentData


class ConfirmReceiptItem(BaseModel):
    action: ReceiptConfirmAction = ReceiptConfirmAction.CREATE
    existing_inventory_item_id: uuid.UUID | None = None
    name: str = Field(min_length=1, max_length=150)
    category: ItemCategory = ItemCategory.OTHER
    quantity: Decimal = Field(gt=0, max_digits=12, decimal_places=3, allow_inf_nan=False)
    unit: ItemUnit
    minimum_stock: Decimal = Field(default=Decimal("0"), ge=0, max_digits=12, decimal_places=3, allow_inf_nan=False)
    unit_price: Decimal | None = Field(default=None, ge=0, max_digits=12, decimal_places=2, allow_inf_nan=False)
    line_total: Decimal | None = Field(default=None, ge=0, max_digits=12, decimal_places=2, allow_inf_nan=False)

    @field_validator("name", mode="before")
    @classmethod
    def _strip_name(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value


class ConfirmShoppingItem(BaseModel):
    name: str = Field(min_length=1, max_length=150)
    category: ItemCategory = ItemCategory.OTHER
    quantity: Decimal = Field(gt=0, max_digits=12, decimal_places=3, allow_inf_nan=False)
    unit: ItemUnit
    notes: str | None = Field(default=None, max_length=500)

    @field_validator("name", mode="before")
    @classmethod
    def _strip_name(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value

    @field_validator("notes", mode="before")
    @classmethod
    def _strip_notes(cls, value: object) -> object:
        if isinstance(value, str):
            trimmed = value.strip()
            return trimmed if trimmed else None
        return value


class DocumentConfirmRequest(BaseModel):
    destination: ImportDestination
    store_name: str | None = Field(default=None, max_length=150)
    purchase_date: date | None = None
    receipt_items: list[ConfirmReceiptItem] = Field(default_factory=list)
    shopping_items: list[ConfirmShoppingItem] = Field(default_factory=list)


class DocumentConfirmResponse(BaseModel):
    document: DocumentImportResponse
    summary: dict[str, Any]
