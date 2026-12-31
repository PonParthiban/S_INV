from datetime import date
from decimal import Decimal, ROUND_HALF_UP
import math
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_household_membership
from app.db.session import get_db
from app.models.document_import import ReceiptPrice
from app.models.user import User
from app.schemas.prices import (
    ItemPriceHistoryResponse,
    ItemPriceStats,
    PriceSummaryResponse,
    ReceiptPriceListResponse,
    ReceiptPriceResponse,
    StoreSpendSummary,
)

router = APIRouter(
    prefix="/api/v1/households/{household_id}/prices",
    tags=["prices"],
)

_TWO_DP = Decimal("0.01")


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _to_response(row: ReceiptPrice) -> ReceiptPriceResponse:
    return ReceiptPriceResponse(
        id=row.id,
        household_id=row.household_id,
        document_import_id=row.document_import_id,
        inventory_item_id=row.inventory_item_id,
        item_name=row.item_name,
        store_name=row.store_name,
        purchase_date=row.purchase_date,
        quantity=row.quantity,
        unit=row.unit,
        unit_price=row.unit_price,
        line_total=row.line_total,
        created_at=row.created_at,
    )


def _q2(value: Decimal) -> Decimal:
    return value.quantize(_TWO_DP, rounding=ROUND_HALF_UP)


@router.get("", response_model=ReceiptPriceListResponse)
def list_price_history(
    household_id: uuid.UUID,
    search: str | None = Query(default=None, max_length=150),
    store_name: str | None = Query(default=None, max_length=150),
    start_date: date | None = Query(default=None),
    end_date: date | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ReceiptPriceListResponse:
    require_household_membership(household_id, db, current_user)

    if start_date is not None and end_date is not None and start_date > end_date:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="start_date cannot be after end_date",
        )

    filters = [ReceiptPrice.household_id == household_id]
    if search is not None:
        cleaned = search.strip()
        if cleaned:
            pattern = f"%{_escape_like(cleaned)}%"
            filters.append(ReceiptPrice.item_name.ilike(pattern, escape="\\"))
    if store_name is not None:
        cleaned_store = store_name.strip()
        if cleaned_store:
            pattern = f"%{_escape_like(cleaned_store)}%"
            filters.append(ReceiptPrice.store_name.ilike(pattern, escape="\\"))
    if start_date is not None:
        filters.append(ReceiptPrice.purchase_date >= start_date)
    if end_date is not None:
        filters.append(ReceiptPrice.purchase_date <= end_date)

    total = db.scalar(select(func.count()).select_from(ReceiptPrice).where(*filters)) or 0
    total_pages = math.ceil(total / page_size) if total > 0 else 0
    offset = (page - 1) * page_size

    rows = db.scalars(
        select(ReceiptPrice)
        .where(*filters)
        .order_by(
            case((ReceiptPrice.purchase_date.is_(None), 1), else_=0).asc(),
            ReceiptPrice.purchase_date.desc(),
            ReceiptPrice.created_at.desc(),
            ReceiptPrice.id.asc(),
        )
        .offset(offset)
        .limit(page_size)
    ).all()

    return ReceiptPriceListResponse(
        items=[_to_response(row) for row in rows],
        total=int(total),
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )


# Registered before /items/{item_name} so static paths never collide.
@router.get("/summary", response_model=PriceSummaryResponse)
def get_price_summary(
    household_id: uuid.UUID,
    start_date: date | None = Query(default=None),
    end_date: date | None = Query(default=None),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> PriceSummaryResponse:
    require_household_membership(household_id, db, current_user)

    if start_date is not None and end_date is not None and start_date > end_date:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="start_date cannot be after end_date",
        )

    filters = [ReceiptPrice.household_id == household_id]
    if start_date is not None:
        filters.append(ReceiptPrice.purchase_date >= start_date)
    if end_date is not None:
        filters.append(ReceiptPrice.purchase_date <= end_date)

    total_records = db.scalar(select(func.count()).select_from(ReceiptPrice).where(*filters)) or 0
    distinct_items = (
        db.scalar(
            select(func.count(func.distinct(func.lower(ReceiptPrice.item_name)))).where(*filters)
        )
        or 0
    )
    distinct_stores = (
        db.scalar(
            select(func.count(func.distinct(func.lower(ReceiptPrice.store_name)))).where(
                *filters,
                ReceiptPrice.store_name.is_not(None),
            )
        )
        or 0
    )
    total_spend_raw = db.scalar(
        select(func.coalesce(func.sum(ReceiptPrice.line_total), 0)).where(*filters)
    )
    total_spend = _q2(Decimal(str(total_spend_raw or 0)))

    store_rows = db.execute(
        select(
            ReceiptPrice.store_name,
            func.count().label("record_count"),
            func.coalesce(func.sum(ReceiptPrice.line_total), 0).label("total_spend"),
        )
        .where(*filters, ReceiptPrice.store_name.is_not(None))
        .group_by(ReceiptPrice.store_name)
        .order_by(func.coalesce(func.sum(ReceiptPrice.line_total), 0).desc(), func.count().desc())
        .limit(5)
    ).all()
    top_stores = [
        StoreSpendSummary(
            store_name=store_name,
            record_count=int(record_count),
            total_spend=_q2(Decimal(str(spend or 0))),
        )
        for store_name, record_count, spend in store_rows
    ]

    latest_rows = db.scalars(
        select(ReceiptPrice)
        .where(*filters)
        .order_by(
            case((ReceiptPrice.purchase_date.is_(None), 1), else_=0).asc(),
            ReceiptPrice.purchase_date.desc(),
            ReceiptPrice.created_at.desc(),
            ReceiptPrice.id.asc(),
        )
        .limit(5)
    ).all()

    return PriceSummaryResponse(
        total_records=int(total_records),
        distinct_items=int(distinct_items),
        distinct_stores=int(distinct_stores),
        total_spend=total_spend,
        top_stores=top_stores,
        latest_purchases=[_to_response(row) for row in latest_rows],
    )


@router.get("/items/{item_name}", response_model=ItemPriceHistoryResponse)
def get_item_price_history(
    household_id: uuid.UUID,
    item_name: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ItemPriceHistoryResponse:
    require_household_membership(household_id, db, current_user)
    cleaned = item_name.strip()
    if not cleaned:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="item_name cannot be empty",
        )

    rows = list(
        db.scalars(
            select(ReceiptPrice)
            .where(
                ReceiptPrice.household_id == household_id,
                func.lower(ReceiptPrice.item_name) == cleaned.lower(),
            )
            .order_by(
                case((ReceiptPrice.purchase_date.is_(None), 1), else_=0).asc(),
                ReceiptPrice.purchase_date.desc(),
                ReceiptPrice.created_at.desc(),
                ReceiptPrice.id.asc(),
            )
            .limit(100)
        ).all()
    )

    unit_prices = [Decimal(str(r.unit_price)) for r in rows if r.unit_price is not None]
    avg_unit = _q2(sum(unit_prices, Decimal("0")) / Decimal(len(unit_prices))) if unit_prices else None
    latest_row = rows[0] if rows else None

    stats = ItemPriceStats(
        record_count=len(rows),
        min_unit_price=_q2(min(unit_prices)) if unit_prices else None,
        max_unit_price=_q2(max(unit_prices)) if unit_prices else None,
        avg_unit_price=avg_unit,
        latest_unit_price=(
            _q2(Decimal(str(latest_row.unit_price)))
            if latest_row is not None and latest_row.unit_price is not None
            else None
        ),
        latest_purchase_date=latest_row.purchase_date if latest_row is not None else None,
        latest_store_name=latest_row.store_name if latest_row is not None else None,
    )

    return ItemPriceHistoryResponse(
        item_name=latest_row.item_name if latest_row is not None else cleaned,
        stats=stats,
        entries=[_to_response(row) for row in rows],
    )
