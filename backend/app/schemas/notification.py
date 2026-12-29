from datetime import datetime
import uuid

from pydantic import BaseModel

from app.models.enums import NotificationType


class NotificationResponse(BaseModel):
    id: uuid.UUID
    household_id: uuid.UUID
    type: NotificationType
    title: str
    message: str
    inventory_item_id: uuid.UUID | None
    is_read: bool
    read_at: datetime | None
    created_at: datetime
    updated_at: datetime


class NotificationListResponse(BaseModel):
    items: list[NotificationResponse]
    total: int
    page: int
    page_size: int
    total_pages: int


class NotificationSummaryResponse(BaseModel):
    total_count: int
    unread_count: int
    counts_by_type: dict[str, int]


class NotificationGenerateResponse(BaseModel):
    created_count: int
    skipped_existing_count: int
    resolved_count: int
    total_unread: int


class MarkAllReadResponse(BaseModel):
    updated_count: int
