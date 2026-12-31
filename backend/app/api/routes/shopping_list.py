from datetime import datetime, timezone
import math
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import case, func, select
from sqlalchemy.exc import DataError, IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_household_membership
from app.db.session import get_db
from app.models.enums import ItemCategory, ItemUnit
from app.models.shopping_list_item import ShoppingListItem
from app.models.user import User
from app.schemas.inventory import SortOrder
from app.schemas.shopping_list import (
    ShoppingListItemCreateRequest,
    ShoppingListItemResponse,
    ShoppingListItemUpdateRequest,
    ShoppingListResponse,
    ShoppingListSortBy,
    ShoppingListSummaryResponse,
)

router = APIRouter(
    prefix="/api/v1/households/{household_id}/shopping-list",
    tags=["shopping-list"],
)

_SORT_COLUMNS = {
    ShoppingListSortBy.CREATED_AT: ShoppingListItem.created_at,
    ShoppingListSortBy.NAME: ShoppingListItem.name,
}

_NON_NULLABLE_UPDATE_FIELDS = frozenset({"name", "category", "quantity", "unit", "is_purchased"})


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _to_response(item: ShoppingListItem) -> ShoppingListItemResponse:
    return ShoppingListItemResponse(
        id=item.id,
        household_id=item.household_id,
        name=item.name,
        category=ItemCategory(item.category),
        quantity=item.quantity,
        unit=ItemUnit(item.unit),
        is_purchased=item.is_purchased,
        purchased_at=item.purchased_at,
        notes=item.notes,
        created_at=item.created_at,
        updated_at=item.updated_at,
    )


def _get_item_or_404(
    db: Session,
    household_id: uuid.UUID,
    item_id: uuid.UUID,
) -> ShoppingListItem:
    item = db.scalar(
        select(ShoppingListItem).where(
            ShoppingListItem.id == item_id,
            ShoppingListItem.household_id == household_id,
        )
    )
    if item is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Shopping list item not found",
        )
    return item


def _is_duplicate_pending_integrity_error(exc: IntegrityError) -> bool:
    message = str(exc.orig if exc.orig is not None else exc).lower()
    if "uq_shopping_list_items_pending_hh_lower_name" in message:
        return True
    # SQLite reports unique expression indexes via column expressions instead of index names.
    return "unique constraint failed" in message and "shopping_list_items" in message


def _ensure_no_duplicate_pending(
    db: Session,
    household_id: uuid.UUID,
    name: str,
    exclude_item_id: uuid.UUID | None = None,
) -> None:
    filters = [
        ShoppingListItem.household_id == household_id,
        ShoppingListItem.is_purchased.is_(False),
        func.lower(ShoppingListItem.name) == name.lower(),
    ]
    if exclude_item_id is not None:
        filters.append(ShoppingListItem.id != exclude_item_id)
    existing = db.scalar(select(ShoppingListItem.id).where(*filters).limit(1))
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f'"{name}" is already on the pending shopping list',
        )


@router.post("", response_model=ShoppingListItemResponse, status_code=status.HTTP_201_CREATED)
def create_shopping_list_item(
    household_id: uuid.UUID,
    payload: ShoppingListItemCreateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ShoppingListItemResponse:
    require_household_membership(household_id, db, current_user)
    _ensure_no_duplicate_pending(db, household_id, payload.name)

    item = ShoppingListItem(
        household_id=household_id,
        name=payload.name,
        category=payload.category.value,
        quantity=payload.quantity,
        unit=payload.unit.value,
        is_purchased=False,
        purchased_at=None,
        notes=payload.notes,
    )
    db.add(item)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        if _is_duplicate_pending_integrity_error(exc):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f'"{payload.name}" is already on the pending shopping list',
            )
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Invalid shopping list item data",
        )
    except DataError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Invalid shopping list item data",
        )
    except SQLAlchemyError:
        db.rollback()
        raise
    db.refresh(item)
    return _to_response(item)


@router.get("", response_model=ShoppingListResponse)
def list_shopping_list_items(
    household_id: uuid.UUID,
    search: str | None = Query(default=None, max_length=150),
    category: ItemCategory | None = Query(default=None),
    is_purchased: bool | None = Query(default=None),
    sort_by: ShoppingListSortBy = Query(default=ShoppingListSortBy.CREATED_AT),
    sort_order: SortOrder = Query(default=SortOrder.DESC),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ShoppingListResponse:
    require_household_membership(household_id, db, current_user)

    filters = [ShoppingListItem.household_id == household_id]

    if search is not None:
        cleaned = search.strip()
        if cleaned:
            pattern = f"%{_escape_like(cleaned)}%"
            filters.append(ShoppingListItem.name.ilike(pattern, escape="\\"))

    if category is not None:
        filters.append(ShoppingListItem.category == category.value)

    if is_purchased is not None:
        filters.append(ShoppingListItem.is_purchased.is_(is_purchased))

    total = db.scalar(select(func.count()).select_from(ShoppingListItem).where(*filters)) or 0
    total_pages = math.ceil(total / page_size) if total > 0 else 0

    sort_col = _SORT_COLUMNS[sort_by]
    primary_order = sort_col.asc() if sort_order == SortOrder.ASC else sort_col.desc()
    offset = (page - 1) * page_size

    stmt = (
        select(ShoppingListItem)
        .where(*filters)
        .order_by(primary_order, ShoppingListItem.id.asc())
        .offset(offset)
        .limit(page_size)
    )
    items = db.scalars(stmt).all()

    return ShoppingListResponse(
        items=[_to_response(item) for item in items],
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )


# Registered before /{item_id} so "summary" is never matched as a UUID path param.
@router.get("/summary", response_model=ShoppingListSummaryResponse)
def get_shopping_list_summary(
    household_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ShoppingListSummaryResponse:
    require_household_membership(household_id, db, current_user)

    counts = db.execute(
        select(
            func.count().label("total_items"),
            func.coalesce(
                func.sum(case((ShoppingListItem.is_purchased.is_(False), 1), else_=0)),
                0,
            ).label("pending_count"),
            func.coalesce(
                func.sum(case((ShoppingListItem.is_purchased.is_(True), 1), else_=0)),
                0,
            ).label("purchased_count"),
        ).where(ShoppingListItem.household_id == household_id)
    ).one()

    category_counts = {category.value: 0 for category in ItemCategory}
    cat_rows = db.execute(
        select(ShoppingListItem.category, func.count())
        .where(ShoppingListItem.household_id == household_id)
        .group_by(ShoppingListItem.category)
    ).all()
    for cat_value, count in cat_rows:
        category_counts[cat_value] = int(count)

    return ShoppingListSummaryResponse(
        total_items=int(counts.total_items),
        pending_count=int(counts.pending_count),
        purchased_count=int(counts.purchased_count),
        category_counts=category_counts,
    )


@router.get("/{item_id}", response_model=ShoppingListItemResponse)
def get_shopping_list_item(
    household_id: uuid.UUID,
    item_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ShoppingListItemResponse:
    require_household_membership(household_id, db, current_user)
    item = _get_item_or_404(db, household_id, item_id)
    return _to_response(item)


@router.patch("/{item_id}", response_model=ShoppingListItemResponse)
def update_shopping_list_item(
    household_id: uuid.UUID,
    item_id: uuid.UUID,
    payload: ShoppingListItemUpdateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ShoppingListItemResponse:
    require_household_membership(household_id, db, current_user)
    item = _get_item_or_404(db, household_id, item_id)

    fields_set = payload.model_fields_set
    for field_name in fields_set:
        if field_name in _NON_NULLABLE_UPDATE_FIELDS and getattr(payload, field_name) is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"{field_name} cannot be null",
            )

    new_name = payload.name if "name" in fields_set and payload.name is not None else item.name
    new_is_purchased = (
        payload.is_purchased
        if "is_purchased" in fields_set and payload.is_purchased is not None
        else item.is_purchased
    )

    if not new_is_purchased and ("name" in fields_set or "is_purchased" in fields_set):
        _ensure_no_duplicate_pending(db, household_id, new_name, exclude_item_id=item.id)

    if "name" in fields_set and payload.name is not None:
        item.name = payload.name
    if "category" in fields_set and payload.category is not None:
        item.category = payload.category.value
    if "quantity" in fields_set and payload.quantity is not None:
        item.quantity = payload.quantity
    if "unit" in fields_set and payload.unit is not None:
        item.unit = payload.unit.value
    if "notes" in fields_set:
        item.notes = payload.notes

    if "is_purchased" in fields_set and payload.is_purchased is not None:
        if payload.is_purchased and not item.is_purchased:
            item.is_purchased = True
            item.purchased_at = datetime.now(timezone.utc)
        elif not payload.is_purchased and item.is_purchased:
            item.is_purchased = False
            item.purchased_at = None

    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        if _is_duplicate_pending_integrity_error(exc):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f'"{new_name}" is already on the pending shopping list',
            )
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Invalid shopping list item data",
        )
    except DataError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Invalid shopping list item data",
        )
    except SQLAlchemyError:
        db.rollback()
        raise
    db.refresh(item)
    return _to_response(item)


@router.delete("/{item_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_shopping_list_item(
    household_id: uuid.UUID,
    item_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    require_household_membership(household_id, db, current_user)
    item = _get_item_or_404(db, household_id, item_id)
    db.delete(item)
    try:
        db.commit()
    except SQLAlchemyError:
        db.rollback()
        raise
    return Response(status_code=status.HTTP_204_NO_CONTENT)
