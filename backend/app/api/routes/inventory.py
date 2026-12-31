from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
import math
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import case, func, select, update
from sqlalchemy.exc import DataError, IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_household_membership
from app.db.session import get_db
from app.models.consumption_record import ConsumptionRecord
from app.models.enums import ConsumptionSource, ItemCategory, ItemUnit, StockAuditReason
from app.models.inventory_item import InventoryItem
from app.models.stock_audit import StockAudit
from app.models.user import User
from app.schemas.consumption import ConsumptionRecordResponse
from app.schemas.inventory import (
    ExpiryStatus,
    ExpirySummaryResponse,
    InventoryItemCreateRequest,
    InventoryItemResponse,
    InventoryItemUpdateRequest,
    InventoryListResponse,
    InventorySortBy,
    InventorySummaryResponse,
    QuantityUpdateRequest,
    SortOrder,
    StockAuditRecordResponse,
    StockAuditRequest,
    compute_expiry_status,
    compute_stock_status,
    get_server_today,
)
from app.services.consumption_intelligence import evaluate_predictions_for_consumption

router = APIRouter(
    prefix="/api/v1/households/{household_id}/inventory",
    tags=["inventory"],
)

_SORT_COLUMNS = {
    InventorySortBy.NAME: InventoryItem.name,
    InventorySortBy.QUANTITY: InventoryItem.quantity,
    InventorySortBy.CREATED_AT: InventoryItem.created_at,
    InventorySortBy.UPDATED_AT: InventoryItem.updated_at,
    InventorySortBy.EXPIRY_DATE: InventoryItem.expiry_date,
}


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _to_item_response(item: InventoryItem, today: date | None = None) -> InventoryItemResponse:
    current = today if today is not None else get_server_today()
    return InventoryItemResponse(
        id=item.id,
        household_id=item.household_id,
        name=item.name,
        category=ItemCategory(item.category),
        quantity=item.quantity,
        unit=ItemUnit(item.unit),
        minimum_stock=item.minimum_stock,
        stock_status=compute_stock_status(item.quantity, item.minimum_stock),
        expiry_date=item.expiry_date,
        expiry_status=compute_expiry_status(item.expiry_date, current),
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
        expiry_date=payload.expiry_date,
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
    expiry_status: ExpiryStatus | None = Query(default=None),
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

    today = get_server_today()

    if low_stock is True:
        filters.append(InventoryItem.quantity <= InventoryItem.minimum_stock)
    elif low_stock is False:
        filters.append(InventoryItem.quantity > InventoryItem.minimum_stock)

    if expiry_status is not None:
        soon_cutoff = today + timedelta(days=7)
        if expiry_status == ExpiryStatus.EXPIRED:
            filters.append(InventoryItem.expiry_date.is_not(None))
            filters.append(InventoryItem.expiry_date < today)
        elif expiry_status == ExpiryStatus.EXPIRING_TODAY:
            filters.append(InventoryItem.expiry_date == today)
        elif expiry_status == ExpiryStatus.EXPIRING_SOON:
            filters.append(InventoryItem.expiry_date > today)
            filters.append(InventoryItem.expiry_date <= soon_cutoff)
        elif expiry_status == ExpiryStatus.SAFE:
            filters.append(InventoryItem.expiry_date > soon_cutoff)
        elif expiry_status == ExpiryStatus.NO_EXPIRY:
            filters.append(InventoryItem.expiry_date.is_(None))

    total = db.scalar(select(func.count()).select_from(InventoryItem).where(*filters)) or 0
    total_pages = math.ceil(total / page_size) if total > 0 else 0

    sort_col = _SORT_COLUMNS[sort_by]
    primary_order = sort_col.asc() if sort_order == SortOrder.ASC else sort_col.desc()
    order_clauses = [primary_order, InventoryItem.id.asc()]
    if sort_by == InventorySortBy.EXPIRY_DATE:
        # Place NULL expiry dates last regardless of sort direction (portable on PostgreSQL & SQLite).
        nulls_last = case((InventoryItem.expiry_date.is_(None), 1), else_=0).asc()
        order_clauses.insert(0, nulls_last)
    offset = (page - 1) * page_size

    stmt = (
        select(InventoryItem)
        .where(*filters)
        .order_by(*order_clauses)
        .offset(offset)
        .limit(page_size)
    )
    items = db.scalars(stmt).all()

    return InventoryListResponse(
        items=[_to_item_response(item, today) for item in items],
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


# Registered before /{item_id} so "expiry-summary" is never matched as a UUID path param.
@router.get("/expiry-summary", response_model=ExpirySummaryResponse)
def get_expiry_summary(
    household_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ExpirySummaryResponse:
    require_household_membership(household_id, db, current_user)

    today = get_server_today()
    day_3 = today + timedelta(days=3)
    day_7 = today + timedelta(days=7)
    day_30 = today + timedelta(days=30)

    row = db.execute(
        select(
            func.coalesce(
                func.sum(case((InventoryItem.expiry_date.is_not(None), 1), else_=0)),
                0,
            ).label("total_with_expiry"),
            func.coalesce(
                func.sum(
                    case(
                        (
                            InventoryItem.expiry_date.is_not(None)
                            & (InventoryItem.expiry_date < today),
                            1,
                        ),
                        else_=0,
                    )
                ),
                0,
            ).label("expired_count"),
            func.coalesce(
                func.sum(case((InventoryItem.expiry_date == today, 1), else_=0)),
                0,
            ).label("expiring_today_count"),
            func.coalesce(
                func.sum(
                    case(
                        (
                            (InventoryItem.expiry_date >= today)
                            & (InventoryItem.expiry_date <= day_3),
                            1,
                        ),
                        else_=0,
                    )
                ),
                0,
            ).label("expiring_within_3_days_count"),
            func.coalesce(
                func.sum(
                    case(
                        (
                            (InventoryItem.expiry_date >= today)
                            & (InventoryItem.expiry_date <= day_7),
                            1,
                        ),
                        else_=0,
                    )
                ),
                0,
            ).label("expiring_within_7_days_count"),
            func.coalesce(
                func.sum(
                    case(
                        (
                            (InventoryItem.expiry_date >= today)
                            & (InventoryItem.expiry_date <= day_30),
                            1,
                        ),
                        else_=0,
                    )
                ),
                0,
            ).label("expiring_within_30_days_count"),
            func.coalesce(
                func.sum(case((InventoryItem.expiry_date.is_(None), 1), else_=0)),
                0,
            ).label("no_expiry_count"),
        ).where(InventoryItem.household_id == household_id)
    ).one()

    upcoming = db.scalars(
        select(InventoryItem)
        .where(
            InventoryItem.household_id == household_id,
            InventoryItem.expiry_date.is_not(None),
            InventoryItem.expiry_date >= today,
        )
        .order_by(InventoryItem.expiry_date.asc(), InventoryItem.id.asc())
        .limit(5)
    ).all()

    return ExpirySummaryResponse(
        as_of_date=today,
        timezone="UTC",
        total_with_expiry=int(row.total_with_expiry),
        expired_count=int(row.expired_count),
        expiring_today_count=int(row.expiring_today_count),
        expiring_within_3_days_count=int(row.expiring_within_3_days_count),
        expiring_within_7_days_count=int(row.expiring_within_7_days_count),
        expiring_within_30_days_count=int(row.expiring_within_30_days_count),
        no_expiry_count=int(row.no_expiry_count),
        upcoming_items=[_to_item_response(item, today) for item in upcoming],
    )


def _to_audit_response(audit: StockAudit) -> StockAuditRecordResponse:
    return StockAuditRecordResponse(
        id=audit.id,
        household_id=audit.household_id,
        inventory_item_id=audit.inventory_item_id,
        audited_by=audit.audited_by,
        consumption_record_id=audit.consumption_record_id,
        item_name=audit.item_name,
        unit=ItemUnit(audit.unit),
        recorded_quantity=audit.recorded_quantity,
        physical_quantity=audit.physical_quantity,
        difference=audit.difference,
        reason=StockAuditReason(audit.reason),
        notes=audit.notes,
        audited_at=audit.audited_at,
    )


def _to_consumption_response(record: ConsumptionRecord) -> ConsumptionRecordResponse:
    return ConsumptionRecordResponse(
        id=record.id,
        household_id=record.household_id,
        inventory_item_id=record.inventory_item_id,
        recorded_by=record.recorded_by,
        item_name=record.item_name,
        category=ItemCategory(record.category),
        quantity_consumed=record.quantity_consumed,
        unit=ItemUnit(record.unit),
        consumed_at=record.consumed_at,
        source=ConsumptionSource(record.source),
        notes=record.notes,
        created_at=record.created_at,
    )


# Registered before /{item_id} so "audits" is never matched as a UUID path param.
@router.get("/audits", response_model=list[StockAuditRecordResponse])
def list_stock_audits(
    household_id: uuid.UUID,
    inventory_item_id: uuid.UUID | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[StockAuditRecordResponse]:
    require_household_membership(household_id, db, current_user)
    filters = [StockAudit.household_id == household_id]
    if inventory_item_id is not None:
        filters.append(StockAudit.inventory_item_id == inventory_item_id)
    rows = db.scalars(
        select(StockAudit)
        .where(*filters)
        .order_by(StockAudit.audited_at.desc(), StockAudit.id.asc())
        .limit(limit)
    ).all()
    return [_to_audit_response(row) for row in rows]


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
        if value is None and field_name != "expiry_date":
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"{field_name} cannot be null",
            )
        if value is not None and field_name in ("category", "unit"):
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

    if payload.record_as_consumption and payload.delta >= 0:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Only stock decreases (negative delta) can be recorded as consumption.",
        )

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

        if payload.record_as_consumption:
            item = _get_household_item_or_404(db, household_id, item_id)
            consumed_qty = -payload.delta
            now = datetime.now(timezone.utc)
            db.add(
                ConsumptionRecord(
                    household_id=household_id,
                    inventory_item_id=item.id,
                    recorded_by=current_user.id,
                    item_name=item.name,
                    category=item.category,
                    quantity_consumed=consumed_qty,
                    unit=item.unit,
                    consumed_at=now,
                    source=ConsumptionSource.QUICK_ADJUST.value,
                    notes=payload.notes,
                )
            )
            evaluate_predictions_for_consumption(
                db,
                household_id=household_id,
                inventory_item_id=item.id,
                actual_quantity=consumed_qty,
                actual_unit=item.unit,
                consumed_at=now,
                user_corrected=False,
            )

        db.commit()
    except HTTPException:
        raise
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


@router.post("/{item_id}/audit")
def audit_inventory_item(
    household_id: uuid.UUID,
    item_id: uuid.UUID,
    payload: StockAuditRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Reconcile recorded stock against a physical count with an explicit reason."""
    require_household_membership(household_id, db, current_user)

    item = db.scalar(
        select(InventoryItem)
        .where(
            InventoryItem.id == item_id,
            InventoryItem.household_id == household_id,
        )
        .with_for_update()
    )
    if item is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Inventory item not found",
        )

    recorded_qty = Decimal(str(item.quantity))
    physical_qty = payload.physical_quantity
    difference = physical_qty - recorded_qty

    if payload.reason == StockAuditReason.CONSUMED and difference >= 0:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Reason 'CONSUMED' requires the physically counted quantity to be less than recorded stock.",
        )

    now = datetime.now(timezone.utc)
    consumption_record: ConsumptionRecord | None = None

    try:
        # Critical rule: stock differences ONLY create consumption when user explicitly selects CONSUMED.
        if payload.reason == StockAuditReason.CONSUMED and difference < 0:
            consumed_qty = -difference
            consumption_record = ConsumptionRecord(
                household_id=household_id,
                inventory_item_id=item.id,
                recorded_by=current_user.id,
                item_name=item.name,
                category=item.category,
                quantity_consumed=consumed_qty,
                unit=item.unit,
                consumed_at=now,
                source=ConsumptionSource.STOCK_AUDIT.value,
                notes=payload.notes or "Recorded via physical stock audit",
            )
            db.add(consumption_record)
            db.flush()
            evaluate_predictions_for_consumption(
                db,
                household_id=household_id,
                inventory_item_id=item.id,
                actual_quantity=consumed_qty,
                actual_unit=item.unit,
                consumed_at=now,
                user_corrected=False,
            )

        item.quantity = physical_qty
        audit = StockAudit(
            household_id=household_id,
            inventory_item_id=item.id,
            audited_by=current_user.id,
            consumption_record_id=consumption_record.id if consumption_record is not None else None,
            item_name=item.name,
            unit=item.unit,
            recorded_quantity=recorded_qty,
            physical_quantity=physical_qty,
            difference=difference,
            reason=payload.reason.value,
            notes=payload.notes,
            audited_at=now,
        )
        db.add(audit)
        db.commit()
    except HTTPException:
        db.rollback()
        raise
    except (IntegrityError, DataError):
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Invalid stock audit data",
        )
    except SQLAlchemyError:
        db.rollback()
        raise

    db.refresh(item)
    db.refresh(audit)
    if consumption_record is not None:
        db.refresh(consumption_record)

    return {
        "audit": _to_audit_response(audit).model_dump(mode="json"),
        "inventory_item": _to_item_response(item).model_dump(mode="json"),
        "consumption_record": (
            _to_consumption_response(consumption_record).model_dump(mode="json")
            if consumption_record is not None
            else None
        ),
    }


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
