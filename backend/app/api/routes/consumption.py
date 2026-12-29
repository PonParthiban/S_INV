from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
import math
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import func, select, update
from sqlalchemy.exc import DataError, IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_household_membership
from app.db.session import get_db
from app.models.consumption_record import ConsumptionRecord
from app.models.enums import ItemCategory, ItemUnit
from app.models.inventory_item import InventoryItem
from app.models.user import User
from app.schemas.consumption import (
    ConsumptionCreateRequest,
    ConsumptionListResponse,
    ConsumptionRecordResponse,
    ConsumptionSortBy,
    ConsumptionSummaryResponse,
    TopConsumedItem,
)
from app.schemas.inventory import SortOrder

router = APIRouter(
    prefix="/api/v1/households/{household_id}/consumption",
    tags=["consumption"],
)

_SORT_COLUMNS = {
    ConsumptionSortBy.CONSUMED_AT: ConsumptionRecord.consumed_at,
    ConsumptionSortBy.ITEM_NAME: ConsumptionRecord.item_name,
    ConsumptionSortBy.QUANTITY_CONSUMED: ConsumptionRecord.quantity_consumed,
    ConsumptionSortBy.CREATED_AT: ConsumptionRecord.created_at,
}


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _to_response(record: ConsumptionRecord) -> ConsumptionRecordResponse:
    return ConsumptionRecordResponse(
        id=record.id,
        household_id=record.household_id,
        inventory_item_id=record.inventory_item_id,
        item_name=record.item_name,
        category=ItemCategory(record.category),
        quantity_consumed=record.quantity_consumed,
        unit=ItemUnit(record.unit),
        consumed_at=record.consumed_at,
        notes=record.notes,
        created_at=record.created_at,
    )


def _get_record_or_404(
    db: Session,
    household_id: uuid.UUID,
    record_id: uuid.UUID,
) -> ConsumptionRecord:
    record = db.scalar(
        select(ConsumptionRecord).where(
            ConsumptionRecord.id == record_id,
            ConsumptionRecord.household_id == household_id,
        )
    )
    if record is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Consumption record not found",
        )
    return record


def _build_date_filters(start_date: date | None, end_date: date | None) -> list:
    if start_date is not None and end_date is not None and start_date > end_date:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="start_date cannot be after end_date",
        )
    filters: list = []
    if start_date is not None:
        start_dt = datetime.combine(start_date, time.min, tzinfo=timezone.utc)
        filters.append(ConsumptionRecord.consumed_at >= start_dt)
    if end_date is not None:
        end_exclusive = datetime.combine(end_date + timedelta(days=1), time.min, tzinfo=timezone.utc)
        filters.append(ConsumptionRecord.consumed_at < end_exclusive)
    return filters


@router.post("", response_model=ConsumptionRecordResponse, status_code=status.HTTP_201_CREATED)
def record_consumption(
    household_id: uuid.UUID,
    payload: ConsumptionCreateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ConsumptionRecordResponse:
    require_household_membership(household_id, db, current_user)

    # Atomic conditional decrement + record insert in a single database transaction.
    # Prevents concurrent requests from over-consuming available stock.
    decrement_stmt = (
        update(InventoryItem)
        .where(
            InventoryItem.id == payload.inventory_item_id,
            InventoryItem.household_id == household_id,
            InventoryItem.quantity >= payload.quantity_consumed,
        )
        .values(
            quantity=InventoryItem.quantity - payload.quantity_consumed,
            updated_at=func.now(),
        )
    )

    try:
        result = db.execute(decrement_stmt)
        if result.rowcount == 0:
            db.rollback()
            existing = db.scalar(
                select(InventoryItem.id).where(
                    InventoryItem.id == payload.inventory_item_id,
                    InventoryItem.household_id == household_id,
                )
            )
            if existing is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Inventory item not found",
                )
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Insufficient stock available for this consumption",
            )

        item = db.scalar(
            select(InventoryItem).where(
                InventoryItem.id == payload.inventory_item_id,
                InventoryItem.household_id == household_id,
            )
        )
        if item is None:
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Inventory item not found",
            )

        consumed_at = payload.consumed_at
        if consumed_at is None:
            consumed_at = datetime.now(timezone.utc)
        elif consumed_at.tzinfo is None:
            consumed_at = consumed_at.replace(tzinfo=timezone.utc)

        record = ConsumptionRecord(
            household_id=household_id,
            inventory_item_id=item.id,
            item_name=item.name,
            category=item.category,
            quantity_consumed=payload.quantity_consumed,
            unit=item.unit,
            consumed_at=consumed_at,
            notes=payload.notes,
        )
        db.add(record)
        db.commit()
    except HTTPException:
        raise
    except (IntegrityError, DataError):
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Invalid consumption record data",
        )
    except SQLAlchemyError:
        db.rollback()
        raise

    db.refresh(record)
    return _to_response(record)


@router.get("", response_model=ConsumptionListResponse)
def list_consumption_records(
    household_id: uuid.UUID,
    search: str | None = Query(default=None, max_length=150),
    category: ItemCategory | None = Query(default=None),
    start_date: date | None = Query(default=None),
    end_date: date | None = Query(default=None),
    sort_by: ConsumptionSortBy = Query(default=ConsumptionSortBy.CONSUMED_AT),
    sort_order: SortOrder = Query(default=SortOrder.DESC),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ConsumptionListResponse:
    require_household_membership(household_id, db, current_user)

    filters = [ConsumptionRecord.household_id == household_id]
    filters.extend(_build_date_filters(start_date, end_date))

    if search is not None:
        cleaned = search.strip()
        if cleaned:
            pattern = f"%{_escape_like(cleaned)}%"
            filters.append(ConsumptionRecord.item_name.ilike(pattern, escape="\\"))

    if category is not None:
        filters.append(ConsumptionRecord.category == category.value)

    total = db.scalar(select(func.count()).select_from(ConsumptionRecord).where(*filters)) or 0
    total_pages = math.ceil(total / page_size) if total > 0 else 0

    sort_col = _SORT_COLUMNS[sort_by]
    primary_order = sort_col.asc() if sort_order == SortOrder.ASC else sort_col.desc()
    offset = (page - 1) * page_size

    stmt = (
        select(ConsumptionRecord)
        .where(*filters)
        .order_by(primary_order, ConsumptionRecord.id.asc())
        .offset(offset)
        .limit(page_size)
    )
    records = db.scalars(stmt).all()

    return ConsumptionListResponse(
        items=[_to_response(record) for record in records],
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )


# Registered before /{record_id} so "summary" is never matched as a UUID path param.
@router.get("/summary", response_model=ConsumptionSummaryResponse)
def get_consumption_summary(
    household_id: uuid.UUID,
    category: ItemCategory | None = Query(default=None),
    start_date: date | None = Query(default=None),
    end_date: date | None = Query(default=None),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ConsumptionSummaryResponse:
    require_household_membership(household_id, db, current_user)

    filters = [ConsumptionRecord.household_id == household_id]
    filters.extend(_build_date_filters(start_date, end_date))
    if category is not None:
        filters.append(ConsumptionRecord.category == category.value)

    total_records = db.scalar(select(func.count()).select_from(ConsumptionRecord).where(*filters)) or 0

    quantity_by_unit: dict[str, Decimal] = {}
    unit_rows = db.execute(
        select(ConsumptionRecord.unit, func.sum(ConsumptionRecord.quantity_consumed))
        .where(*filters)
        .group_by(ConsumptionRecord.unit)
        .order_by(ConsumptionRecord.unit.asc())
    ).all()
    for unit_value, total_qty in unit_rows:
        quantity_by_unit[unit_value] = Decimal(str(total_qty)) if total_qty is not None else Decimal("0")

    category_counts = {cat.value: 0 for cat in ItemCategory}
    cat_rows = db.execute(
        select(ConsumptionRecord.category, func.count())
        .where(*filters)
        .group_by(ConsumptionRecord.category)
    ).all()
    for cat_value, count in cat_rows:
        category_counts[cat_value] = int(count)

    top_rows = db.execute(
        select(
            ConsumptionRecord.item_name,
            ConsumptionRecord.unit,
            func.sum(ConsumptionRecord.quantity_consumed).label("total_qty"),
            func.count().label("record_count"),
        )
        .where(*filters)
        .group_by(ConsumptionRecord.item_name, ConsumptionRecord.unit)
        .order_by(func.count().desc(), func.sum(ConsumptionRecord.quantity_consumed).desc())
        .limit(5)
    ).all()
    top_items = [
        TopConsumedItem(
            item_name=item_name,
            unit=ItemUnit(unit_value),
            total_quantity=Decimal(str(total_qty)),
            record_count=int(record_count),
        )
        for item_name, unit_value, total_qty, record_count in top_rows
    ]

    return ConsumptionSummaryResponse(
        total_records=int(total_records),
        quantity_by_unit=quantity_by_unit,
        category_counts=category_counts,
        top_items=top_items,
    )


@router.get("/{record_id}", response_model=ConsumptionRecordResponse)
def get_consumption_record(
    household_id: uuid.UUID,
    record_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ConsumptionRecordResponse:
    require_household_membership(household_id, db, current_user)
    record = _get_record_or_404(db, household_id, record_id)
    return _to_response(record)


@router.delete(
    "/{record_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a consumption record without restoring inventory stock",
)
def delete_consumption_record(
    household_id: uuid.UUID,
    record_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    """Delete a consumption history entry.

    Explicitly does NOT restore inventory quantity; adjust stock via the inventory
    endpoint if you want to return stock to the pantry.
    """
    require_household_membership(household_id, db, current_user)
    record = _get_record_or_404(db, household_id, record_id)
    db.delete(record)
    try:
        db.commit()
    except SQLAlchemyError:
        db.rollback()
        raise
    return Response(status_code=status.HTTP_204_NO_CONTENT)
