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
from app.models.consumption_intelligence import ConsumptionPrediction, ConsumptionSuggestion
from app.models.consumption_record import ConsumptionRecord
from app.models.enums import (
    ConsumptionSource,
    ConsumptionTrend,
    ItemCategory,
    ItemUnit,
    PredictionConfidence,
    SuggestionRejectReason,
    SuggestionStatus,
)
from app.models.inventory_item import InventoryItem
from app.models.user import User
from app.schemas.consumption import (
    AnalyticsPeriod,
    ConsumptionAnalyticsResponse,
    ConsumptionCreateRequest,
    ConsumptionListResponse,
    ConsumptionPredictionsResponse,
    ConsumptionRecordResponse,
    ConsumptionSortBy,
    ConsumptionSuggestionResponse,
    ConsumptionSummaryResponse,
    ConsumptionTrendsResponse,
    ItemIntelligenceResponse,
    PredictionAccuracySummary,
    PredictionHistoryRecordResponse,
    PredictionHistoryResponse,
    SuggestionAction,
    SuggestionRespondRequest,
    SuggestionRespondResponse,
    TopConsumedItem,
)
from app.schemas.inventory import SortOrder
from app.services.consumption_intelligence import (
    ItemForecastResult,
    compute_prediction_accuracy,
    evaluate_predictions_for_consumption,
    generate_household_predictions,
    generate_suggestions_for_household,
    get_consumption_trends,
    get_household_analytics,
    get_persisted_household_predictions,
)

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


def _to_intelligence_response(result: ItemForecastResult) -> ItemIntelligenceResponse:
    return ItemIntelligenceResponse(
        inventory_item_id=result.inventory_item_id,
        item_name=result.item_name,
        category=result.category,
        unit=result.unit,
        records_used=result.records_used,
        unique_days=result.unique_days,
        span_days=result.span_days,
        total_consumed=result.total_consumed,
        last_consumed_at=result.last_consumed_at,
        avg_interval_days=result.avg_interval_days,
        frequency_per_week=result.frequency_per_week,
        moving_avg_daily=result.moving_avg_daily,
        weighted_avg_daily=result.weighted_avg_daily,
        avg_daily_consumption=result.avg_daily_consumption,
        avg_weekly_consumption=result.avg_weekly_consumption,
        predicted_daily_quantity=result.predicted_daily_quantity,
        predicted_weekly_quantity=result.predicted_weekly_quantity,
        weekday_factor=result.weekday_factor,
        coefficient_of_variation=result.coefficient_of_variation,
        trend_direction=result.trend_direction,
        trend_change_pct=result.trend_change_pct,
        behavior_shift_detected=result.behavior_shift_detected,
        confidence=result.confidence,
        confidence_reason=result.confidence_reason,
        current_stock=result.current_stock,
        estimated_days_remaining=result.estimated_days_remaining,
        estimated_depletion_date=result.estimated_depletion_date,
        days_since_last_consumption=result.days_since_last_consumption,
        inactive_detected=result.inactive_detected,
        outliers_excluded_count=result.outliers_excluded_count,
        pattern_label=result.pattern_label,
    )


def _to_suggestion_response(suggestion: ConsumptionSuggestion) -> ConsumptionSuggestionResponse:
    return ConsumptionSuggestionResponse(
        id=suggestion.id,
        household_id=suggestion.household_id,
        inventory_item_id=suggestion.inventory_item_id,
        prediction_id=suggestion.prediction_id,
        consumption_record_id=suggestion.consumption_record_id,
        responded_by=suggestion.responded_by,
        item_name=suggestion.item_name,
        category=ItemCategory(suggestion.category),
        unit=ItemUnit(suggestion.unit),
        suggested_quantity=suggestion.suggested_quantity,
        confirmed_quantity=suggestion.confirmed_quantity,
        suggestion_date=suggestion.suggestion_date,
        status=SuggestionStatus(suggestion.status),
        confidence=PredictionConfidence(suggestion.confidence),
        message=suggestion.message,
        reject_reason=(
            SuggestionRejectReason(suggestion.reject_reason)
            if suggestion.reject_reason is not None
            else None
        ),
        reject_note=suggestion.reject_note,
        responded_at=suggestion.responded_at,
        created_at=suggestion.created_at,
        updated_at=suggestion.updated_at,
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
            recorded_by=current_user.id,
            item_name=item.name,
            category=item.category,
            quantity_consumed=payload.quantity_consumed,
            unit=item.unit,
            consumed_at=consumed_at,
            source=ConsumptionSource.SUGGESTION.value,
            notes=payload.notes,
        )
        db.add(record)
        evaluate_predictions_for_consumption(
            db,
            household_id=household_id,
            inventory_item_id=item.id,
            actual_quantity=payload.quantity_consumed,
            actual_unit=item.unit,
            consumed_at=consumed_at,
            user_corrected=False,
        )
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


# Static intelligence routes registered before /{record_id} so they never parse as UUIDs.
@router.get("/analytics", response_model=ConsumptionAnalyticsResponse)
def get_consumption_analytics_endpoint(
    household_id: uuid.UUID,
    period: AnalyticsPeriod = Query(default=AnalyticsPeriod.WEEKLY),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ConsumptionAnalyticsResponse:
    require_household_membership(household_id, db, current_user)
    analytics = get_household_analytics(db, household_id, period=period.value)
    return ConsumptionAnalyticsResponse(
        period=period,
        window_days=analytics["window_days"],
        as_of_date=analytics["as_of_date"],
        total_records=analytics["total_records"],
        tracked_items_count=analytics["tracked_items_count"],
        behavior_shifts_count=analytics["behavior_shifts_count"],
        items=[_to_intelligence_response(item) for item in analytics["items"]],
    )


@router.get("/trends", response_model=ConsumptionTrendsResponse)
def get_consumption_trends_endpoint(
    household_id: uuid.UUID,
    period: AnalyticsPeriod = Query(default=AnalyticsPeriod.WEEKLY),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ConsumptionTrendsResponse:
    require_household_membership(household_id, db, current_user)
    trends = get_consumption_trends(db, household_id=household_id, period=period.value)
    return ConsumptionTrendsResponse(**trends)


@router.get("/predictions", response_model=ConsumptionPredictionsResponse)
def get_consumption_predictions_endpoint(
    household_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ConsumptionPredictionsResponse:
    require_household_membership(household_id, db, current_user)
    as_of_date, generated_at, forecasts = get_persisted_household_predictions(
        db, household_id=household_id
    )
    return ConsumptionPredictionsResponse(
        as_of_date=as_of_date,
        generated_at=generated_at,
        items=[_to_intelligence_response(item) for item in forecasts],
    )


@router.post("/predictions/refresh", response_model=ConsumptionPredictionsResponse)
def refresh_consumption_predictions_endpoint(
    household_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ConsumptionPredictionsResponse:
    require_household_membership(household_id, db, current_user)
    now = datetime.now(timezone.utc)
    today = now.date()
    forecasts = generate_household_predictions(
        db,
        household_id=household_id,
        persist=True,
        as_of_date=today,
    )
    return ConsumptionPredictionsResponse(
        as_of_date=today,
        generated_at=now,
        items=[_to_intelligence_response(item) for item in forecasts],
    )


@router.get("/predictions/history", response_model=PredictionHistoryResponse)
def get_prediction_history_endpoint(
    household_id: uuid.UUID,
    inventory_item_id: uuid.UUID | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> PredictionHistoryResponse:
    require_household_membership(household_id, db, current_user)
    filters = [ConsumptionPrediction.household_id == household_id]
    if inventory_item_id is not None:
        filters.append(ConsumptionPrediction.inventory_item_id == inventory_item_id)

    rows = list(
        db.scalars(
            select(ConsumptionPrediction)
            .where(*filters)
            .order_by(ConsumptionPrediction.prediction_date.desc(), ConsumptionPrediction.created_at.desc())
            .limit(limit)
        ).all()
    )
    accuracy = compute_prediction_accuracy(rows)
    return PredictionHistoryResponse(
        items=[
            PredictionHistoryRecordResponse(
                id=row.id,
                inventory_item_id=row.inventory_item_id,
                item_name=row.item_name,
                category=ItemCategory(row.category),
                unit=ItemUnit(row.unit),
                prediction_date=row.prediction_date,
                window_days=row.window_days,
                records_used=row.records_used,
                predicted_daily_quantity=row.predicted_daily_quantity,
                predicted_weekly_quantity=row.predicted_weekly_quantity,
                moving_avg_daily=row.moving_avg_daily,
                weighted_avg_daily=row.weighted_avg_daily,
                trend_direction=ConsumptionTrend(row.trend_direction),
                trend_change_pct=row.trend_change_pct,
                behavior_shift_detected=row.behavior_shift_detected,
                confidence=PredictionConfidence(row.confidence),
                confidence_reason=row.confidence_reason,
                estimated_days_remaining=row.estimated_days_remaining,
                actual_quantity=row.actual_quantity,
                error_amount=row.error_amount,
                user_corrected=row.user_corrected,
                evaluated_at=row.evaluated_at,
                created_at=row.created_at,
            )
            for row in rows
        ],
        accuracy=PredictionAccuracySummary(**accuracy),
    )


@router.get("/suggestions", response_model=list[ConsumptionSuggestionResponse])
def list_consumption_suggestions_endpoint(
    household_id: uuid.UUID,
    status_filter: SuggestionStatus | None = Query(default=None, alias="status"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[ConsumptionSuggestionResponse]:
    require_household_membership(household_id, db, current_user)
    filters = [ConsumptionSuggestion.household_id == household_id]
    if status_filter is not None:
        filters.append(ConsumptionSuggestion.status == status_filter.value)

    rows = db.scalars(
        select(ConsumptionSuggestion)
        .where(*filters)
        .order_by(ConsumptionSuggestion.suggestion_date.desc(), ConsumptionSuggestion.created_at.desc())
        .limit(100)
    ).all()
    return [_to_suggestion_response(row) for row in rows]


@router.post("/suggestions/generate", response_model=list[ConsumptionSuggestionResponse])
def generate_consumption_suggestions_endpoint(
    household_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[ConsumptionSuggestionResponse]:
    require_household_membership(household_id, db, current_user)
    created = generate_suggestions_for_household(db, household_id)
    return [_to_suggestion_response(row) for row in created]


@router.post("/suggestions/{suggestion_id}/respond", response_model=SuggestionRespondResponse)
def respond_to_suggestion_endpoint(
    household_id: uuid.UUID,
    suggestion_id: uuid.UUID,
    payload: SuggestionRespondRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> SuggestionRespondResponse:
    require_household_membership(household_id, db, current_user)

    suggestion = db.scalar(
        select(ConsumptionSuggestion)
        .where(
            ConsumptionSuggestion.id == suggestion_id,
            ConsumptionSuggestion.household_id == household_id,
        )
        .with_for_update()
    )
    if suggestion is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Consumption suggestion not found",
        )
    if suggestion.status != SuggestionStatus.PENDING.value:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This suggestion has already been resolved.",
        )

    now = datetime.now(timezone.utc)
    if payload.action in (SuggestionAction.REJECT, SuggestionAction.IGNORE):
        if payload.action == SuggestionAction.REJECT:
            suggestion.status = SuggestionStatus.REJECTED.value
            if payload.reject_reason is not None:
                suggestion.reject_reason = payload.reject_reason.value
            if payload.reject_note is not None:
                if payload.reject_reason != SuggestionRejectReason.OTHER:
                    raise HTTPException(
                        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                        detail="reject_note is only allowed when reject_reason is OTHER.",
                    )
                suggestion.reject_note = payload.reject_note
        else:
            if payload.reject_reason is not None or payload.reject_note is not None:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail="reject_reason and reject_note are only allowed when rejecting a suggestion.",
                )
            suggestion.status = SuggestionStatus.IGNORED.value
        suggestion.responded_by = current_user.id
        suggestion.responded_at = now
        try:
            db.commit()
        except SQLAlchemyError:
            db.rollback()
            raise
        db.refresh(suggestion)
        return SuggestionRespondResponse(
            suggestion=_to_suggestion_response(suggestion),
            consumption_record=None,
        )

    if payload.reject_reason is not None or payload.reject_note is not None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="reject_reason and reject_note are only allowed when rejecting a suggestion.",
        )

    # CONFIRM or EDIT: atomically deduct stock and create a ConsumptionRecord.
    if suggestion.inventory_item_id is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Associated inventory item no longer exists.",
        )

    if payload.action == SuggestionAction.EDIT:
        if payload.quantity_consumed is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="quantity_consumed is required when editing a suggestion.",
            )
        final_qty = payload.quantity_consumed
        user_corrected = final_qty != suggestion.suggested_quantity
        next_status = SuggestionStatus.EDITED.value
    else:
        final_qty = suggestion.suggested_quantity
        user_corrected = False
        next_status = SuggestionStatus.CONFIRMED.value

    decrement_stmt = (
        update(InventoryItem)
        .where(
            InventoryItem.id == suggestion.inventory_item_id,
            InventoryItem.household_id == household_id,
            InventoryItem.unit == suggestion.unit,
            InventoryItem.quantity >= final_qty,
        )
        .values(
            quantity=InventoryItem.quantity - final_qty,
            updated_at=func.now(),
        )
    )

    try:
        result = db.execute(decrement_stmt)
        if result.rowcount == 0:
            db.rollback()
            existing_item = db.scalar(
                select(InventoryItem).where(
                    InventoryItem.id == suggestion.inventory_item_id,
                    InventoryItem.household_id == household_id,
                )
            )
            if existing_item is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Inventory item not found",
                )
            if existing_item.unit != suggestion.unit:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=(
                        f"Inventory unit changed from '{suggestion.unit}' to '{existing_item.unit}'. "
                        "Reject or ignore this suggestion and record consumption manually."
                    ),
                )
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Insufficient stock available to confirm this suggestion.",
            )

        item = db.scalar(
            select(InventoryItem).where(
                InventoryItem.id == suggestion.inventory_item_id,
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
            consumed_at = now
        elif consumed_at.tzinfo is None:
            consumed_at = consumed_at.replace(tzinfo=timezone.utc)

        record = ConsumptionRecord(
            household_id=household_id,
            inventory_item_id=item.id,
            recorded_by=current_user.id,
            item_name=item.name,
            category=item.category,
            quantity_consumed=final_qty,
            unit=item.unit,
            consumed_at=consumed_at,
            source=ConsumptionSource.SUGGESTION.value,
            notes=payload.notes,
        )
        db.add(record)
        db.flush()

        suggestion.status = next_status
        suggestion.confirmed_quantity = final_qty
        suggestion.consumption_record_id = record.id
        suggestion.responded_by = current_user.id
        suggestion.responded_at = now

        evaluate_predictions_for_consumption(
            db,
            household_id=household_id,
            inventory_item_id=item.id,
            actual_quantity=final_qty,
            actual_unit=item.unit,
            consumed_at=consumed_at,
            user_corrected=user_corrected,
            prediction_id=suggestion.prediction_id,
        )
        db.commit()
    except HTTPException:
        raise
    except (IntegrityError, DataError):
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Invalid consumption suggestion confirmation.",
        )
    except SQLAlchemyError:
        db.rollback()
        raise

    db.refresh(suggestion)
    db.refresh(record)
    return SuggestionRespondResponse(
        suggestion=_to_suggestion_response(suggestion),
        consumption_record=_to_response(record),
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
