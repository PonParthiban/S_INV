from decimal import Decimal
import math
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import case, func, select, update
from sqlalchemy.exc import DataError, IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_household_membership
from app.db.session import get_db
from app.models.enums import ItemCategory, ItemUnit
from app.models.inventory_item import InventoryItem
from app.models.user import User
from app.schemas.inventory import (
    InventoryItemCreateRequest,
    InventoryItemResponse,
    InventoryItemUpdateRequest,
    InventoryListResponse,
    InventorySortBy,
    InventorySummaryResponse,
    QuantityUpdateRequest,
    SortOrder,
    compute_stock_status,
)

router = APIRouter(
    prefix="/api/v1/households/{household_id}/inventory",
    tags=["inventory"],
)

_SORT_COLUMNS = {
    InventorySortBy.NAME: InventoryItem.name,
    InventorySortBy.QUANTITY: InventoryItem.quantity,
    InventorySortBy.CREATED_AT: InventoryItem.created_at,
    InventorySortBy.UPDATED_AT: InventoryItem.updated_at,
}


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _to_item_response(item: InventoryItem) -> InventoryItemResponse:
    return InventoryItemResponse(
        id=item.id,
        household_id=item.household_id,
        name=item.name,
        category=ItemCategory(item.category),
        quantity=item.quantity,
        unit=ItemUnit(item.unit),
        minimum_stock=item.minimum_stock,
        stock_status=compute_stock_status(item.quantity, item.minimum_stock),
        created_at=item.created_at,
        updated_at=item.updated_at,
    )


def _get_household_item_or_404(
    db: Session,
    household_id: uuid.UUID,
    item_id: uuid.UUID,
) -> InventoryItem:
    item = db.scalar(
        select(InventoryItem).where(
            InventoryItem.id == item_id,
            InventoryItem.household_id == household_id,
        )
    )
    if item is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Inventory item not found",
        )
    return item


@router.post("", response_model=InventoryItemResponse, status_code=status.HTTP_201_CREATED)
def create_inventory_item(
    household_id: uuid.UUID,
    payload: InventoryItemCreateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> InventoryItemResponse:
    require_household_membership(household_id, db, current_user)

    item = InventoryItem(
        household_id=household_id,
        name=payload.name,
        category=payload.category.value,
        quantity=payload.quantity,
        unit=payload.unit.value,
        minimum_stock=payload.minimum_stock,
    )
    db.add(item)
    try:
        db.commit()
    except (IntegrityError, DataError):
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Invalid inventory item data",
        )
    except SQLAlchemyError:
        db.rollback()
        raise
    db.refresh(item)
    return _to_item_response(item)


@router.get("", response_model=InventoryListResponse)
def list_inventory_items(
    household_id: uuid.UUID,
    search: str | None = Query(default=None, max_length=150),
    category: ItemCategory | None = Query(default=None),
    low_stock: bool | None = Query(default=None),
    sort_by: InventorySortBy = Query(default=InventorySortBy.UPDATED_AT),
    sort_order: SortOrder = Query(default=SortOrder.DESC),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> InventoryListResponse:
    require_household_membership(household_id, db, current_user)

    filters = [InventoryItem.household_id == household_id]

    if search is not None:
        cleaned = search.strip()
        if cleaned:
            pattern = f"%{_escape_like(cleaned)}%"
            filters.append(InventoryItem.name.ilike(pattern, escape="\\"))

    if category is not None:
        filters.append(InventoryItem.category == category.value)

    if low_stock is True:
        filters.append(InventoryItem.quantity <= InventoryItem.minimum_stock)
    elif low_stock is False:
        filters.append(InventoryItem.quantity > InventoryItem.minimum_stock)

    total = db.scalar(select(func.count()).select_from(InventoryItem).where(*filters)) or 0
    total_pages = math.ceil(total / page_size) if total > 0 else 0

    sort_col = _SORT_COLUMNS[sort_by]
    primary_order = sort_col.asc() if sort_order == SortOrder.ASC else sort_col.desc()
    offset = (page - 1) * page_size

    stmt = (
        select(InventoryItem)
        .where(*filters)
        .order_by(primary_order, InventoryItem.id.asc())
        .offset(offset)
        .limit(page_size)
    )
    items = db.scalars(stmt).all()

    return InventoryListResponse(
        items=[_to_item_response(item) for item in items],
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )


# Registered before /{item_id} so "summary" is never matched as a UUID path param.
@router.get("/summary", response_model=InventorySummaryResponse)
def get_inventory_summary(
    household_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> InventorySummaryResponse:
    require_household_membership(household_id, db, current_user)

    counts_row = db.execute(
        select(
            func.count().label("total_items"),
            func.coalesce(
                func.sum(case((InventoryItem.quantity == 0, 1), else_=0)),
                0,
            ).label("out_of_stock_count"),
            func.coalesce(
                func.sum(
                    case(
                        (
                            (InventoryItem.quantity > 0)
                            & (InventoryItem.quantity <= InventoryItem.minimum_stock),
                            1,
                        ),
                        else_=0,
                    )
                ),
                0,
            ).label("low_stock_count"),
            func.coalesce(
                func.sum(case((InventoryItem.quantity > InventoryItem.minimum_stock, 1), else_=0)),
                0,
            ).label("in_stock_count"),
        ).where(InventoryItem.household_id == household_id)
    ).one()

    category_counts = {category.value: 0 for category in ItemCategory}
    cat_rows = db.execute(
        select(InventoryItem.category, func.count())
        .where(InventoryItem.household_id == household_id)
        .group_by(InventoryItem.category)
    ).all()
    for cat_value, count in cat_rows:
        category_counts[cat_value] = int(count)

    quantity_by_unit: dict[str, Decimal] = {}
    unit_rows = db.execute(
        select(InventoryItem.unit, func.sum(InventoryItem.quantity))
        .where(InventoryItem.household_id == household_id)
        .group_by(InventoryItem.unit)
        .order_by(InventoryItem.unit.asc())
    ).all()
    for unit_value, total_qty in unit_rows:
        quantity_by_unit[unit_value] = Decimal(str(total_qty)) if total_qty is not None else Decimal("0")

    recent_items = db.scalars(
        select(InventoryItem)
        .where(InventoryItem.household_id == household_id)
        .order_by(InventoryItem.updated_at.desc(), InventoryItem.id.asc())
        .limit(5)
    ).all()

    return InventorySummaryResponse(
        total_items=int(counts_row.total_items),
        in_stock_count=int(counts_row.in_stock_count),
        low_stock_count=int(counts_row.low_stock_count),
        out_of_stock_count=int(counts_row.out_of_stock_count),
        category_counts=category_counts,
        quantity_by_unit=quantity_by_unit,
        recently_updated=[_to_item_response(item) for item in recent_items],
    )


@router.get("/{item_id}", response_model=InventoryItemResponse)
def get_inventory_item(
    household_id: uuid.UUID,
    item_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> InventoryItemResponse:
    require_household_membership(household_id, db, current_user)
    item = _get_household_item_or_404(db, household_id, item_id)
    return _to_item_response(item)


@router.patch("/{item_id}", response_model=InventoryItemResponse)
def update_inventory_item(
    household_id: uuid.UUID,
    item_id: uuid.UUID,
    payload: InventoryItemUpdateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> InventoryItemResponse:
    require_household_membership(household_id, db, current_user)
    item = _get_household_item_or_404(db, household_id, item_id)

    fields_set = payload.model_fields_set
    for field_name in fields_set:
        value = getattr(payload, field_name)
        if value is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"{field_name} cannot be null",
            )
        if field_name in ("category", "unit"):
            setattr(item, field_name, value.value)
        else:
            setattr(item, field_name, value)

    try:
        db.commit()
    except (IntegrityError, DataError):
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Invalid inventory item data",
        )
    except SQLAlchemyError:
        db.rollback()
        raise
    db.refresh(item)
    return _to_item_response(item)


@router.patch("/{item_id}/quantity", response_model=InventoryItemResponse)
def adjust_inventory_quantity(
    household_id: uuid.UUID,
    item_id: uuid.UUID,
    payload: QuantityUpdateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> InventoryItemResponse:
    require_household_membership(household_id, db, current_user)

    # Single conditional SQL UPDATE prevents lost updates under concurrent writes
    # and guarantees quantity never drops below 0.
    stmt = (
        update(InventoryItem)
        .where(
            InventoryItem.id == item_id,
            InventoryItem.household_id == household_id,
            InventoryItem.quantity + payload.delta >= 0,
        )
        .values(
            quantity=InventoryItem.quantity + payload.delta,
            updated_at=func.now(),
        )
    )
    try:
        result = db.execute(stmt)
        if result.rowcount == 0:
            db.rollback()
            # Distinguishes missing/cross-household item (404) from negative result (409).
            _get_household_item_or_404(db, household_id, item_id)
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Quantity cannot go below 0",
            )
        db.commit()
    except (IntegrityError, DataError):
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Quantity update violates database constraints",
        )
    except SQLAlchemyError:
        db.rollback()
        raise

    item = _get_household_item_or_404(db, household_id, item_id)
    return _to_item_response(item)


@router.delete("/{item_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_inventory_item(
    household_id: uuid.UUID,
    item_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    require_household_membership(household_id, db, current_user)
    item = _get_household_item_or_404(db, household_id, item_id)
    db.delete(item)
    try:
        db.commit()
    except SQLAlchemyError:
        db.rollback()
        raise
    return Response(status_code=status.HTTP_204_NO_CONTENT)
