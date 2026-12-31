"""Reusable statistical consumption analytics, forecasting, and suggestion service.

Design goals:
- Pure statistical forecasting (zero ML/LLM dependencies).
- Rolling windows (never reset on calendar month boundaries).
- Missing days are never treated as zero consumption.
- Predictions and suggestions never auto-deduct stock or create ConsumptionRecord rows.
- Clean service interfaces so future notifications and AI assistant features can reuse them.
"""
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
import math
import statistics
import uuid

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.consumption_intelligence import ConsumptionPrediction, ConsumptionSuggestion
from app.models.consumption_record import ConsumptionRecord
from app.models.enums import (
    ConsumptionTrend,
    ItemCategory,
    ItemUnit,
    PredictionConfidence,
    SuggestionStatus,
)
from app.models.inventory_item import InventoryItem

_PERIOD_WINDOW_DAYS = {
    "daily": 30,
    "weekly": 90,
    "monthly": 180,
}
_DEFAULT_PREDICTION_WINDOW_DAYS = 90
_THREE_DP = Decimal("0.001")

# Exact metric conversion pairs used ONLY inside read-only analytics/depletion math.
_UNIT_CONVERSIONS: dict[tuple[str, str], Decimal] = {
    ("L", "ml"): Decimal("1000"),
    ("ml", "L"): Decimal("0.001"),
    ("kg", "g"): Decimal("1000"),
    ("g", "kg"): Decimal("0.001"),
}


def _q3(value: Decimal | float) -> Decimal:
    return Decimal(str(value)).quantize(_THREE_DP, rounding=ROUND_HALF_UP)


def _convert_quantity(qty: Decimal, from_unit: str, to_unit: str) -> Decimal | None:
    if from_unit == to_unit:
        return qty
    factor = _UNIT_CONVERSIONS.get((from_unit, to_unit))
    if factor is None:
        return None
    return qty * factor


def _utc_today() -> date:
    return datetime.now(timezone.utc).date()


def _record_date(record: ConsumptionRecord) -> date:
    dt = record.consumed_at
    if dt.tzinfo is None:
        return dt.date()
    return dt.astimezone(timezone.utc).date()


def _coefficient_of_variation(values: list[float]) -> float:
    if len(values) < 2:
        return 0.0
    mean = statistics.fmean(values)
    if mean <= 0:
        return 0.0
    return statistics.pstdev(values) / mean


def _compute_confidence(
    record_count: int,
    unique_days: int,
    span_days: int,
    variability: float,
) -> tuple[PredictionConfidence, str]:
    if record_count < 3 or unique_days < 2:
        return (
            PredictionConfidence.INSUFFICIENT_DATA,
            f"Only {record_count} record(s) across {unique_days} day(s); at least 3 records on 2+ days are needed.",
        )

    if unique_days >= 10 and span_days >= 14 and variability <= 0.35:
        return (
            PredictionConfidence.HIGH,
            f"{record_count} records across {span_days} days with very consistent usage (CV {variability:.2f}).",
        )

    if unique_days >= 5 and span_days >= 7 and variability <= 0.70:
        return (
            PredictionConfidence.MEDIUM,
            f"{record_count} records across {span_days} days with moderate consistency (CV {variability:.2f}).",
        )

    reasons: list[str] = [f"{record_count} records across {span_days} days"]
    if unique_days < 5:
        reasons.append("limited distinct days")
    if variability > 0.70:
        reasons.append(f"high usage variability (CV {variability:.2f})")
    return PredictionConfidence.LOW, "; ".join(reasons) + "."


@dataclass(frozen=True)
class ItemForecastResult:
    inventory_item_id: uuid.UUID | None
    item_name: str
    category: ItemCategory
    unit: ItemUnit
    records_used: int
    unique_days: int
    span_days: int
    total_consumed: Decimal
    last_consumed_at: datetime | None
    avg_interval_days: float | None
    frequency_per_week: float | None
    moving_avg_daily: Decimal | None
    weighted_avg_daily: Decimal | None
    avg_daily_consumption: Decimal | None
    avg_weekly_consumption: Decimal | None
    predicted_daily_quantity: Decimal | None
    predicted_weekly_quantity: Decimal | None
    weekday_factor: float | None
    coefficient_of_variation: float | None
    trend_direction: ConsumptionTrend
    trend_change_pct: float | None
    behavior_shift_detected: bool
    confidence: PredictionConfidence
    confidence_reason: str
    current_stock: Decimal | None
    estimated_days_remaining: float | None
    pattern_label: str


def _classify_pattern(avg_interval_days: float | None, variability: float | None, unique_days: int) -> str:
    if unique_days < 2 or avg_interval_days is None:
        return "insufficient_history"
    cv = variability or 0.0
    if avg_interval_days <= 1.5 and cv <= 0.45:
        return "frequent_daily"
    if cv >= 0.75:
        return "variable"
    if avg_interval_days >= 5.0 and cv <= 0.45:
        return "low_consistent"
    return "regular"


def _group_records_by_item(
    records: list[ConsumptionRecord],
) -> dict[str, list[ConsumptionRecord]]:
    """Group records by inventory_item_id when available, else normalized item_name + unit."""
    grouped: dict[str, list[ConsumptionRecord]] = defaultdict(list)
    for rec in records:
        if rec.inventory_item_id is not None:
            key = f"item:{rec.inventory_item_id}"
        else:
            key = f"deleted:{rec.item_name.lower()}:{rec.unit}"
        grouped[key].append(rec)
    return grouped


def compute_item_forecast(
    records: list[ConsumptionRecord],
    inventory_item: InventoryItem | None,
    as_of_date: date | None = None,
) -> ItemForecastResult:
    """Compute statistical analytics and prediction for a single household item."""
    target_date = as_of_date or _utc_today()
    sorted_records = sorted(records, key=lambda r: r.consumed_at)
    latest = sorted_records[-1]

    target_unit = inventory_item.unit if inventory_item is not None else latest.unit
    item_name = inventory_item.name if inventory_item is not None else latest.item_name
    category_val = inventory_item.category if inventory_item is not None else latest.category

    # Convert historical entries only when an exact metric pair matches (e.g., ml <-> L).
    compatible: list[tuple[ConsumptionRecord, Decimal, date]] = []
    for rec in sorted_records:
        converted = _convert_quantity(rec.quantity_consumed, rec.unit, target_unit)
        if converted is not None:
            compatible.append((rec, converted, _record_date(rec)))

    if not compatible:
        compatible = [(latest, latest.quantity_consumed, _record_date(latest))]
        target_unit = latest.unit

    day_totals: dict[date, Decimal] = defaultdict(Decimal)
    for _, qty, d in compatible:
        day_totals[d] += qty

    active_days = sorted(day_totals.keys())
    unique_days = len(active_days)
    record_count = len(compatible)
    total_consumed = _q3(sum((qty for _, qty, _ in compatible), Decimal("0")))
    last_consumed_at = compatible[-1][0].consumed_at
    span_days = (active_days[-1] - active_days[0]).days + 1 if unique_days >= 1 else 0

    current_stock = _q3(inventory_item.quantity) if inventory_item is not None else None

    if unique_days < 2:
        confidence, reason = _compute_confidence(record_count, unique_days, span_days, 0.0)
        return ItemForecastResult(
            inventory_item_id=inventory_item.id if inventory_item else latest.inventory_item_id,
            item_name=item_name,
            category=ItemCategory(category_val),
            unit=ItemUnit(target_unit),
            records_used=record_count,
            unique_days=unique_days,
            span_days=span_days,
            total_consumed=total_consumed,
            last_consumed_at=last_consumed_at,
            avg_interval_days=None,
            frequency_per_week=None,
            moving_avg_daily=None,
            weighted_avg_daily=None,
            avg_daily_consumption=None,
            avg_weekly_consumption=None,
            predicted_daily_quantity=None,
            predicted_weekly_quantity=None,
            weekday_factor=None,
            coefficient_of_variation=None,
            trend_direction=ConsumptionTrend.INSUFFICIENT_DATA,
            trend_change_pct=None,
            behavior_shift_detected=False,
            confidence=confidence,
            confidence_reason=reason,
            current_stock=current_stock,
            estimated_days_remaining=None,
            pattern_label="insufficient_history",
        )

    gaps = [(active_days[i] - active_days[i - 1]).days for i in range(1, unique_days)]
    avg_interval_days = max(1.0, statistics.fmean(gaps))
    frequency_per_week = round(7.0 / avg_interval_days, 2)

    day_qtys = [float(day_totals[d]) for d in active_days]
    moving_avg_per_event = statistics.fmean(day_qtys)
    moving_avg_daily_f = moving_avg_per_event / avg_interval_days

    # Exponential recency decay weighted average (adapts half-life to item cadence)
    half_life = min(45.0, max(7.0, avg_interval_days * 3.0))
    weighted_sum = 0.0
    weight_total = 0.0
    for d in active_days:
        age_days = max(0, (target_date - d).days)
        weight = math.pow(0.5, age_days / half_life)
        weighted_sum += float(day_totals[d]) * weight
        weight_total += weight
    weighted_avg_per_event = weighted_sum / weight_total if weight_total > 0 else moving_avg_per_event
    weighted_avg_daily_f = weighted_avg_per_event / avg_interval_days

    # Variability measures both quantity consistency and cadence regularity
    qty_cv = _coefficient_of_variation(day_qtys)
    interval_cv = _coefficient_of_variation([float(g) for g in gaps]) if len(gaps) >= 2 else 0.0
    variability = max(qty_cv, interval_cv * 0.5)

    # Day-of-week factor when sufficient repeat observations exist
    weekday_factor: float | None = None
    if record_count >= 14 and unique_days >= 14:
        same_weekday_vals = [
            float(day_totals[d]) for d in active_days if d.weekday() == target_date.weekday()
        ]
        if len(same_weekday_vals) >= 2 and moving_avg_per_event > 0:
            raw_factor = statistics.fmean(same_weekday_vals) / moving_avg_per_event
            weekday_factor = round(max(0.5, min(1.8, raw_factor)), 3)

    # Blend moving average (35%) and recency-weighted average (65%)
    blended_daily_f = 0.35 * moving_avg_daily_f + 0.65 * weighted_avg_daily_f
    predicted_daily_f = blended_daily_f * weekday_factor if weekday_factor is not None else blended_daily_f

    # Trend comparison: recent half vs earlier half of active consumption days
    trend_direction = ConsumptionTrend.INSUFFICIENT_DATA
    trend_change_pct: float | None = None
    behavior_shift = False
    if unique_days >= 4:
        split_idx = unique_days // 2
        early_days = active_days[:split_idx]
        recent_days = active_days[split_idx:]
        early_gaps = [(early_days[i] - early_days[i - 1]).days for i in range(1, len(early_days))]
        recent_gaps = [(recent_days[i] - recent_days[i - 1]).days for i in range(1, len(recent_days))]
        early_interval = max(1.0, statistics.fmean(early_gaps)) if early_gaps else avg_interval_days
        recent_interval = max(1.0, statistics.fmean(recent_gaps)) if recent_gaps else avg_interval_days

        early_rate = statistics.fmean([float(day_totals[d]) for d in early_days]) / early_interval
        recent_rate = statistics.fmean([float(day_totals[d]) for d in recent_days]) / recent_interval

        if early_rate > 0:
            trend_change_pct = round(((recent_rate - early_rate) / early_rate) * 100.0, 1)
            if trend_change_pct >= 15.0:
                trend_direction = ConsumptionTrend.INCREASING
            elif trend_change_pct <= -15.0:
                trend_direction = ConsumptionTrend.DECREASING
            else:
                trend_direction = ConsumptionTrend.STABLE
            behavior_shift = abs(trend_change_pct) >= 35.0

    confidence, confidence_reason = _compute_confidence(
        record_count=record_count,
        unique_days=unique_days,
        span_days=span_days,
        variability=variability,
    )

    moving_avg_daily = _q3(moving_avg_daily_f)
    weighted_avg_daily = _q3(weighted_avg_daily_f)
    predicted_daily = _q3(predicted_daily_f) if confidence != PredictionConfidence.INSUFFICIENT_DATA else None
    predicted_weekly = _q3(predicted_daily_f * 7.0) if predicted_daily is not None else None

    estimated_days_remaining: float | None = None
    if (
        inventory_item is not None
        and confidence != PredictionConfidence.INSUFFICIENT_DATA
        and predicted_daily is not None
        and predicted_daily > 0
    ):
        estimated_days_remaining = round(float(inventory_item.quantity) / float(predicted_daily), 1)

    return ItemForecastResult(
        inventory_item_id=inventory_item.id if inventory_item else latest.inventory_item_id,
        item_name=item_name,
        category=ItemCategory(category_val),
        unit=ItemUnit(target_unit),
        records_used=record_count,
        unique_days=unique_days,
        span_days=span_days,
        total_consumed=total_consumed,
        last_consumed_at=last_consumed_at,
        avg_interval_days=round(avg_interval_days, 2),
        frequency_per_week=frequency_per_week,
        moving_avg_daily=moving_avg_daily,
        weighted_avg_daily=weighted_avg_daily,
        avg_daily_consumption=moving_avg_daily,
        avg_weekly_consumption=_q3(moving_avg_daily_f * 7.0),
        predicted_daily_quantity=predicted_daily,
        predicted_weekly_quantity=predicted_weekly,
        weekday_factor=weekday_factor,
        coefficient_of_variation=round(variability, 3),
        trend_direction=trend_direction,
        trend_change_pct=trend_change_pct,
        behavior_shift_detected=behavior_shift,
        confidence=confidence,
        confidence_reason=confidence_reason,
        current_stock=current_stock,
        estimated_days_remaining=estimated_days_remaining,
        pattern_label=_classify_pattern(avg_interval_days, variability, unique_days),
    )


def _load_window_records_and_items(
    db: Session,
    household_id: uuid.UUID,
    window_days: int,
    as_of_date: date,
) -> tuple[list[ConsumptionRecord], dict[uuid.UUID, InventoryItem]]:
    cutoff = datetime.combine(as_of_date - timedelta(days=window_days - 1), time.min, tzinfo=timezone.utc)
    end_exclusive = datetime.combine(as_of_date + timedelta(days=1), time.min, tzinfo=timezone.utc)
    records = list(
        db.scalars(
            select(ConsumptionRecord)
            .where(
                ConsumptionRecord.household_id == household_id,
                ConsumptionRecord.consumed_at >= cutoff,
                ConsumptionRecord.consumed_at < end_exclusive,
            )
            .order_by(ConsumptionRecord.consumed_at.asc())
        ).all()
    )
    items = list(
        db.scalars(select(InventoryItem).where(InventoryItem.household_id == household_id)).all()
    )
    return records, {item.id: item for item in items}


def get_household_analytics(
    db: Session,
    household_id: uuid.UUID,
    period: str = "weekly",
    as_of_date: date | None = None,
) -> dict:
    """Return rolling consumption analytics for a household (daily, weekly, or monthly)."""
    target_date = as_of_date or _utc_today()
    window_days = _PERIOD_WINDOW_DAYS.get(period, 90)
    records, items_by_id = _load_window_records_and_items(db, household_id, window_days, target_date)

    grouped = _group_records_by_item(records)
    item_analytics: list[ItemForecastResult] = []
    for group_records in grouped.values():
        inv_id = group_records[0].inventory_item_id
        inv_item = items_by_id.get(inv_id) if inv_id is not None else None
        item_analytics.append(compute_item_forecast(group_records, inv_item, as_of_date=target_date))

    item_analytics.sort(key=lambda r: (r.records_used, r.unique_days), reverse=True)
    return {
        "period": period,
        "window_days": window_days,
        "as_of_date": target_date,
        "total_records": len(records),
        "tracked_items_count": len(item_analytics),
        "behavior_shifts_count": sum(1 for r in item_analytics if r.behavior_shift_detected),
        "items": item_analytics,
    }


def get_persisted_household_predictions(
    db: Session,
    household_id: uuid.UUID,
) -> tuple[date, list[ItemForecastResult]]:
    """Read the latest persisted prediction snapshot per item without writing to the DB."""
    rows = list(
        db.scalars(
            select(ConsumptionPrediction)
            .where(ConsumptionPrediction.household_id == household_id)
            .order_by(
                ConsumptionPrediction.prediction_date.desc(),
                ConsumptionPrediction.created_at.desc(),
                ConsumptionPrediction.id.asc(),
            )
        ).all()
    )
    if not rows:
        return _utc_today(), []

    latest_by_key: dict[str, ConsumptionPrediction] = {}
    for row in rows:
        key = (
            f"item:{row.inventory_item_id}"
            if row.inventory_item_id is not None
            else f"deleted:{row.item_name.lower()}:{row.unit}"
        )
        if key not in latest_by_key:
            latest_by_key[key] = row

    item_ids = [
        row.inventory_item_id for row in latest_by_key.values() if row.inventory_item_id is not None
    ]
    items_by_id: dict[uuid.UUID, InventoryItem] = {}
    if item_ids:
        items = db.scalars(
            select(InventoryItem).where(
                InventoryItem.household_id == household_id,
                InventoryItem.id.in_(item_ids),
            )
        ).all()
        items_by_id = {item.id: item for item in items}

    as_of_date = max(row.prediction_date for row in latest_by_key.values())
    results: list[ItemForecastResult] = []
    for row in latest_by_key.values():
        inv_item = items_by_id.get(row.inventory_item_id) if row.inventory_item_id is not None else None
        current_stock = _q3(inv_item.quantity) if inv_item is not None else None
        freq_per_week = round(7.0 / row.avg_interval_days, 2) if row.avg_interval_days else None
        avg_weekly = _q3(row.moving_avg_daily * 7) if row.moving_avg_daily is not None else None
        confidence = PredictionConfidence(row.confidence)
        pattern_label = (
            "insufficient_history"
            if confidence == PredictionConfidence.INSUFFICIENT_DATA
            else _classify_pattern(row.avg_interval_days, row.coefficient_of_variation, row.records_used)
        )
        results.append(
            ItemForecastResult(
                inventory_item_id=row.inventory_item_id,
                item_name=inv_item.name if inv_item is not None else row.item_name,
                category=ItemCategory(inv_item.category if inv_item is not None else row.category),
                unit=ItemUnit(row.unit),
                records_used=row.records_used,
                unique_days=0,
                span_days=0,
                total_consumed=Decimal("0"),
                last_consumed_at=None,
                avg_interval_days=row.avg_interval_days,
                frequency_per_week=freq_per_week,
                moving_avg_daily=row.moving_avg_daily,
                weighted_avg_daily=row.weighted_avg_daily,
                avg_daily_consumption=row.moving_avg_daily,
                avg_weekly_consumption=avg_weekly,
                predicted_daily_quantity=row.predicted_daily_quantity,
                predicted_weekly_quantity=row.predicted_weekly_quantity,
                weekday_factor=row.weekday_factor,
                coefficient_of_variation=row.coefficient_of_variation,
                trend_direction=ConsumptionTrend(row.trend_direction),
                trend_change_pct=row.trend_change_pct,
                behavior_shift_detected=row.behavior_shift_detected,
                confidence=confidence,
                confidence_reason=row.confidence_reason,
                current_stock=current_stock,
                estimated_days_remaining=row.estimated_days_remaining,
                pattern_label=pattern_label,
            )
        )

    results.sort(
        key=lambda r: (
            r.estimated_days_remaining is None,
            r.estimated_days_remaining if r.estimated_days_remaining is not None else 999999.0,
            -r.records_used,
        )
    )
    return as_of_date, results


def generate_household_predictions(
    db: Session,
    household_id: uuid.UUID,
    window_days: int = _DEFAULT_PREDICTION_WINDOW_DAYS,
    persist: bool = True,
    as_of_date: date | None = None,
) -> list[ItemForecastResult]:
    """Generate per-item consumption forecasts and optionally store snapshots separately."""
    target_date = as_of_date or _utc_today()
    records, items_by_id = _load_window_records_and_items(db, household_id, window_days, target_date)
    grouped = _group_records_by_item(records)

    forecasts: list[ItemForecastResult] = []
    for group_records in grouped.values():
        inv_id = group_records[0].inventory_item_id
        inv_item = items_by_id.get(inv_id) if inv_id is not None else None
        forecast = compute_item_forecast(group_records, inv_item, as_of_date=target_date)
        forecasts.append(forecast)

        if persist and forecast.inventory_item_id is not None:
            existing = db.scalar(
                select(ConsumptionPrediction).where(
                    ConsumptionPrediction.household_id == household_id,
                    ConsumptionPrediction.inventory_item_id == forecast.inventory_item_id,
                    ConsumptionPrediction.prediction_date == target_date,
                )
            )
            if existing is None:
                try:
                    with db.begin_nested():
                        db.add(
                            ConsumptionPrediction(
                                household_id=household_id,
                                inventory_item_id=forecast.inventory_item_id,
                                item_name=forecast.item_name,
                                category=forecast.category.value,
                                unit=forecast.unit.value,
                                prediction_date=target_date,
                                window_days=window_days,
                                records_used=forecast.records_used,
                                predicted_daily_quantity=forecast.predicted_daily_quantity,
                                predicted_weekly_quantity=forecast.predicted_weekly_quantity,
                                moving_avg_daily=forecast.moving_avg_daily,
                                weighted_avg_daily=forecast.weighted_avg_daily,
                                avg_interval_days=forecast.avg_interval_days,
                                coefficient_of_variation=forecast.coefficient_of_variation,
                                weekday_factor=forecast.weekday_factor,
                                trend_direction=forecast.trend_direction.value,
                                trend_change_pct=forecast.trend_change_pct,
                                behavior_shift_detected=forecast.behavior_shift_detected,
                                confidence=forecast.confidence.value,
                                confidence_reason=forecast.confidence_reason,
                                estimated_days_remaining=forecast.estimated_days_remaining,
                            )
                        )
                        db.flush()
                except IntegrityError:
                    # Concurrent refresh inserted the snapshot for this household/item/date.
                    continue
            elif existing.evaluated_at is None:
                existing.item_name = forecast.item_name
                existing.category = forecast.category.value
                existing.unit = forecast.unit.value
                existing.window_days = window_days
                existing.records_used = forecast.records_used
                existing.predicted_daily_quantity = forecast.predicted_daily_quantity
                existing.predicted_weekly_quantity = forecast.predicted_weekly_quantity
                existing.moving_avg_daily = forecast.moving_avg_daily
                existing.weighted_avg_daily = forecast.weighted_avg_daily
                existing.avg_interval_days = forecast.avg_interval_days
                existing.coefficient_of_variation = forecast.coefficient_of_variation
                existing.weekday_factor = forecast.weekday_factor
                existing.trend_direction = forecast.trend_direction.value
                existing.trend_change_pct = forecast.trend_change_pct
                existing.behavior_shift_detected = forecast.behavior_shift_detected
                existing.confidence = forecast.confidence.value
                existing.confidence_reason = forecast.confidence_reason
                existing.estimated_days_remaining = forecast.estimated_days_remaining
            # Already-evaluated snapshots stay immutable and never get duplicated.

    if persist:
        db.commit()

    forecasts.sort(
        key=lambda r: (
            r.estimated_days_remaining is None,
            r.estimated_days_remaining if r.estimated_days_remaining is not None else 999999.0,
            -r.records_used,
        )
    )
    return forecasts


def evaluate_predictions_for_consumption(
    db: Session,
    household_id: uuid.UUID,
    inventory_item_id: uuid.UUID,
    actual_quantity: Decimal,
    actual_unit: str,
    consumed_at: datetime,
    user_corrected: bool = False,
    prediction_id: uuid.UUID | None = None,
) -> ConsumptionPrediction | None:
    """Compare a newly confirmed consumption record against the latest matching prediction."""
    target_date = consumed_at.astimezone(timezone.utc).date() if consumed_at.tzinfo else consumed_at.date()
    if prediction_id is not None:
        pred = db.scalar(
            select(ConsumptionPrediction).where(
                ConsumptionPrediction.id == prediction_id,
                ConsumptionPrediction.household_id == household_id,
                ConsumptionPrediction.prediction_date <= target_date,
                ConsumptionPrediction.evaluated_at.is_(None),
            )
        )
    else:
        pred = db.scalar(
            select(ConsumptionPrediction)
            .where(
                ConsumptionPrediction.household_id == household_id,
                ConsumptionPrediction.inventory_item_id == inventory_item_id,
                ConsumptionPrediction.prediction_date <= target_date,
                ConsumptionPrediction.predicted_daily_quantity.is_not(None),
                ConsumptionPrediction.evaluated_at.is_(None),
            )
            .order_by(ConsumptionPrediction.prediction_date.desc(), ConsumptionPrediction.created_at.desc())
            .limit(1)
        )

    if pred is None or pred.predicted_daily_quantity is None:
        return None

    comparable_actual = _convert_quantity(actual_quantity, actual_unit, pred.unit)
    if comparable_actual is None:
        return None

    pred.actual_quantity = _q3(comparable_actual)
    pred.error_amount = _q3(comparable_actual - pred.predicted_daily_quantity)
    pred.user_corrected = user_corrected
    pred.evaluated_at = datetime.now(timezone.utc)
    return pred


def generate_suggestions_for_household(
    db: Session,
    household_id: uuid.UUID,
    as_of_date: date | None = None,
) -> list[ConsumptionSuggestion]:
    """Generate optional daily consumption prompts without touching inventory or records."""
    target_date = as_of_date or _utc_today()
    forecasts = generate_household_predictions(
        db,
        household_id=household_id,
        persist=True,
        as_of_date=target_date,
    )

    today_start = datetime.combine(target_date, time.min, tzinfo=timezone.utc)
    today_end = datetime.combine(target_date + timedelta(days=1), time.min, tzinfo=timezone.utc)
    consumed_today_ids = set(
        db.scalars(
            select(ConsumptionRecord.inventory_item_id).where(
                ConsumptionRecord.household_id == household_id,
                ConsumptionRecord.inventory_item_id.is_not(None),
                ConsumptionRecord.consumed_at >= today_start,
                ConsumptionRecord.consumed_at < today_end,
            )
        ).all()
    )
    existing_suggestion_ids = set(
        db.scalars(
            select(ConsumptionSuggestion.inventory_item_id).where(
                ConsumptionSuggestion.household_id == household_id,
                ConsumptionSuggestion.suggestion_date == target_date,
                ConsumptionSuggestion.inventory_item_id.is_not(None),
            )
        ).all()
    )

    created: list[ConsumptionSuggestion] = []
    for forecast in forecasts:
        item_id = forecast.inventory_item_id
        if item_id is None:
            continue
        if forecast.confidence not in (PredictionConfidence.HIGH, PredictionConfidence.MEDIUM):
            continue
        if forecast.predicted_daily_quantity is None or forecast.predicted_daily_quantity <= 0:
            continue
        if forecast.current_stock is None or forecast.current_stock <= 0:
            continue
        if item_id in consumed_today_ids or item_id in existing_suggestion_ids:
            continue

        suggested_qty = _q3(min(forecast.predicted_daily_quantity, forecast.current_stock))
        if suggested_qty <= 0:
            continue

        pred_row = db.scalar(
            select(ConsumptionPrediction)
            .where(
                ConsumptionPrediction.household_id == household_id,
                ConsumptionPrediction.inventory_item_id == item_id,
                ConsumptionPrediction.prediction_date == target_date,
            )
            .order_by(ConsumptionPrediction.created_at.desc())
            .limit(1)
        )

        formatted_qty = format(suggested_qty.normalize(), "f")
        message = (
            f"Your household usually consumes around {formatted_qty} {forecast.unit.value} "
            f"of {forecast.item_name} daily. Did you consume this amount today?"
        )
        suggestion = ConsumptionSuggestion(
            household_id=household_id,
            inventory_item_id=item_id,
            prediction_id=pred_row.id if pred_row else None,
            item_name=forecast.item_name,
            category=forecast.category.value,
            unit=forecast.unit.value,
            suggested_quantity=suggested_qty,
            suggestion_date=target_date,
            status=SuggestionStatus.PENDING.value,
            confidence=forecast.confidence.value,
            message=message,
        )
        try:
            with db.begin_nested():
                db.add(suggestion)
                db.flush()
            created.append(suggestion)
        except IntegrityError:
            # Concurrent generator inserted the same (household_id, inventory_item_id, suggestion_date).
            continue

    if created:
        db.commit()
        for suggestion in created:
            db.refresh(suggestion)
    return created


def compute_prediction_accuracy(predictions: list[ConsumptionPrediction]) -> dict:
    """Compute rolling prediction-vs-actual accuracy statistics."""
    evaluated = [
        p
        for p in predictions
        if p.evaluated_at is not None and p.error_amount is not None and p.actual_quantity is not None
    ]
    if not evaluated:
        return {
            "evaluated_count": 0,
            "mean_absolute_error": None,
            "mean_percentage_error": None,
            "correction_count": 0,
        }

    abs_errors = [abs(float(p.error_amount)) for p in evaluated if p.error_amount is not None]
    pct_errors = [
        (abs(float(p.error_amount)) / float(p.actual_quantity)) * 100.0
        for p in evaluated
        if p.error_amount is not None and p.actual_quantity is not None and float(p.actual_quantity) > 0
    ]
    return {
        "evaluated_count": len(evaluated),
        "mean_absolute_error": round(statistics.fmean(abs_errors), 3) if abs_errors else None,
        "mean_percentage_error": round(statistics.fmean(pct_errors), 1) if pct_errors else None,
        "correction_count": sum(1 for p in evaluated if p.user_corrected),
    }
