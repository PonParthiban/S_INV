from datetime import datetime, timezone
import math
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from sqlalchemy import func, select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_household_membership
from app.core.config import get_settings
from app.core.rate_limit import enforce_rate_limit, get_client_ip
from app.db.session import get_db
from app.models.enums import NotificationType
from app.models.notification import Notification
from app.models.user import User
from app.schemas.inventory import SortOrder
from app.schemas.notification import (
    MarkAllReadResponse,
    NotificationGenerateResponse,
    NotificationListResponse,
    NotificationResponse,
    NotificationSummaryResponse,
)
from app.services.notification_service import generate_household_notifications

router = APIRouter(
    prefix="/api/v1/households/{household_id}/notifications",
    tags=["notifications"],
)


def _to_response(notification: Notification) -> NotificationResponse:
    return NotificationResponse(
        id=notification.id,
        household_id=notification.household_id,
        type=NotificationType(notification.type),
        title=notification.title,
        message=notification.message,
        inventory_item_id=notification.inventory_item_id,
        is_read=notification.is_read,
        read_at=notification.read_at,
        created_at=notification.created_at,
        updated_at=notification.updated_at,
    )


def _get_notification_or_404(
    db: Session,
    household_id: uuid.UUID,
    notification_id: uuid.UUID,
) -> Notification:
    notification = db.scalar(
        select(Notification).where(
            Notification.id == notification_id,
            Notification.household_id == household_id,
        )
    )
    if notification is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Notification not found",
        )
    return notification


@router.get("", response_model=NotificationListResponse)
def list_notifications(
    household_id: uuid.UUID,
    type: NotificationType | None = Query(default=None),
    is_read: bool | None = Query(default=None),
    sort_order: SortOrder = Query(default=SortOrder.DESC),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> NotificationListResponse:
    require_household_membership(household_id, db, current_user)

    filters = [Notification.household_id == household_id]
    if type is not None:
        filters.append(Notification.type == type.value)
    if is_read is not None:
        filters.append(Notification.is_read.is_(is_read))

    total = db.scalar(select(func.count()).select_from(Notification).where(*filters)) or 0
    total_pages = math.ceil(total / page_size) if total > 0 else 0

    primary_order = (
        Notification.created_at.asc()
        if sort_order == SortOrder.ASC
        else Notification.created_at.desc()
    )
    offset = (page - 1) * page_size

    stmt = (
        select(Notification)
        .where(*filters)
        .order_by(primary_order, Notification.id.asc())
        .offset(offset)
        .limit(page_size)
    )
    rows = db.scalars(stmt).all()

    return NotificationListResponse(
        items=[_to_response(row) for row in rows],
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )


# Registered before /{notification_id} so static paths are never parsed as UUIDs.
@router.get("/summary", response_model=NotificationSummaryResponse)
def get_notification_summary(
    household_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> NotificationSummaryResponse:
    require_household_membership(household_id, db, current_user)

    total_count = (
        db.scalar(
            select(func.count())
            .select_from(Notification)
            .where(Notification.household_id == household_id)
        )
        or 0
    )
    unread_count = (
        db.scalar(
            select(func.count())
            .select_from(Notification)
            .where(Notification.household_id == household_id, Notification.is_read.is_(False))
        )
        or 0
    )

    counts_by_type = {nt.value: 0 for nt in NotificationType}
    rows = db.execute(
        select(Notification.type, func.count())
        .where(Notification.household_id == household_id)
        .group_by(Notification.type)
    ).all()
    for ntype, count in rows:
        counts_by_type[ntype] = int(count)

    return NotificationSummaryResponse(
        total_count=int(total_count),
        unread_count=int(unread_count),
        counts_by_type=counts_by_type,
    )


@router.patch("/read-all", response_model=MarkAllReadResponse)
def mark_all_notifications_read(
    household_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> MarkAllReadResponse:
    require_household_membership(household_id, db, current_user)
    now = datetime.now(timezone.utc)
    stmt = (
        update(Notification)
        .where(
            Notification.household_id == household_id,
            Notification.is_read.is_(False),
        )
        .values(is_read=True, read_at=now, updated_at=now)
    )
    try:
        result = db.execute(stmt)
        db.commit()
    except SQLAlchemyError:
        db.rollback()
        raise
    return MarkAllReadResponse(updated_count=int(result.rowcount or 0))


@router.post("/generate", response_model=NotificationGenerateResponse)
def trigger_notification_generation(
    household_id: uuid.UUID,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> NotificationGenerateResponse:
    require_household_membership(household_id, db, current_user)
    settings = get_settings()
    client_ip = get_client_ip(request)
    enforce_rate_limit(
        f"notifications:generate:ip:{client_ip}",
        settings.rate_limit_notifications_generate_per_minute,
    )
    enforce_rate_limit(
        f"notifications:generate:user:{current_user.id}",
        settings.rate_limit_notifications_generate_per_minute,
    )
    try:
        result = generate_household_notifications(db, household_id)
    except SQLAlchemyError:
        db.rollback()
        raise
    return NotificationGenerateResponse(
        created_count=result.created_count,
        skipped_existing_count=result.skipped_existing_count,
        resolved_count=result.resolved_count,
        total_unread=result.total_unread,
    )


@router.patch("/{notification_id}/read", response_model=NotificationResponse)
def mark_notification_read(
    household_id: uuid.UUID,
    notification_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> NotificationResponse:
    require_household_membership(household_id, db, current_user)
    notification = _get_notification_or_404(db, household_id, notification_id)
    if not notification.is_read:
        now = datetime.now(timezone.utc)
        notification.is_read = True
        notification.read_at = now
        try:
            db.commit()
        except SQLAlchemyError:
            db.rollback()
            raise
        db.refresh(notification)
    return _to_response(notification)


@router.delete("/{notification_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_notification(
    household_id: uuid.UUID,
    notification_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    require_household_membership(household_id, db, current_user)
    notification = _get_notification_or_404(db, household_id, notification_id)
    db.delete(notification)
    try:
        db.commit()
    except SQLAlchemyError:
        db.rollback()
        raise
    return Response(status_code=status.HTTP_204_NO_CONTENT)
