"""Controlled, idempotent in-app notification generation service.

Alert generation is kept outside route handlers so it can be triggered explicitly via
`POST /api/v1/households/{household_id}/notifications/generate` or invoked from a
scheduled job (cron / Celery Beat / Kubernetes CronJob) iterating over active
households once per day in production without modifying business logic.
"""
from dataclasses import dataclass
from datetime import date, timedelta
import uuid

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.consumption_intelligence import ConsumptionPrediction
from app.models.enums import NotificationType, PredictionConfidence
from app.models.inventory_item import InventoryItem
from app.models.notification import Notification
from app.schemas.inventory import (
    ExpiryStatus,
    StockStatus,
    compute_expiry_status,
    compute_stock_status,
    get_server_today,
)


@dataclass(frozen=True)
class AlertCandidate:
    type: NotificationType
    dedup_key: str
    title: str
    message: str
    inventory_item_id: uuid.UUID


@dataclass(frozen=True)
class GenerationResult:
    created_count: int
    skipped_existing_count: int
    resolved_count: int
    total_unread: int


def _fmt_qty(value: object) -> str:
    text = str(value)
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text


def _build_candidates_for_item(item: InventoryItem, today: date) -> list[AlertCandidate]:
    candidates: list[AlertCandidate] = []

    # Expiry alerts (reusing compute_expiry_status and UTC server date)
    expiry_status = compute_expiry_status(item.expiry_date, today)
    if item.expiry_date is not None:
        exp_iso = item.expiry_date.isoformat()
        if expiry_status == ExpiryStatus.EXPIRED:
            candidates.append(
                AlertCandidate(
                    type=NotificationType.EXPIRY,
                    dedup_key=f"expiry:{item.id}:expired:{exp_iso}",
                    title=f"{item.name} has expired",
                    message=f"{item.name} expired on {exp_iso}.",
                    inventory_item_id=item.id,
                )
            )
        elif expiry_status == ExpiryStatus.EXPIRING_TODAY:
            candidates.append(
                AlertCandidate(
                    type=NotificationType.EXPIRY,
                    dedup_key=f"expiry:{item.id}:today:{exp_iso}",
                    title=f"{item.name} expires today",
                    message=f"{item.name} expires today ({exp_iso}).",
                    inventory_item_id=item.id,
                )
            )
        elif expiry_status == ExpiryStatus.EXPIRING_SOON:
            days_left = (item.expiry_date - today).days
            bucket = "3d" if days_left <= 3 else "7d"
            day_label = "day" if days_left == 1 else "days"
            candidates.append(
                AlertCandidate(
                    type=NotificationType.EXPIRY,
                    dedup_key=f"expiry:{item.id}:{bucket}:{exp_iso}",
                    title=f"{item.name} expires in {days_left} {day_label}",
                    message=f"{item.name} expires on {exp_iso} ({days_left} {day_label} remaining).",
                    inventory_item_id=item.id,
                )
            )

    # Stock alerts (reusing compute_stock_status)
    stock_status = compute_stock_status(item.quantity, item.minimum_stock)
    if stock_status == StockStatus.OUT_OF_STOCK:
        candidates.append(
            AlertCandidate(
                type=NotificationType.OUT_OF_STOCK,
                dedup_key=f"stock:{item.id}:out_of_stock",
                title=f"{item.name} is out of stock",
                message=f"{item.name} is currently at 0 {item.unit}. Restock when convenient.",
                inventory_item_id=item.id,
            )
        )
    elif stock_status == StockStatus.LOW_STOCK:
        qty_str = _fmt_qty(item.quantity)
        min_str = _fmt_qty(item.minimum_stock)
        candidates.append(
            AlertCandidate(
                type=NotificationType.LOW_STOCK,
                dedup_key=f"stock:{item.id}:low_stock",
                title=f"{item.name} is running low",
                message=f"{item.name} has {qty_str} {item.unit} left (minimum: {min_str} {item.unit}).",
                inventory_item_id=item.id,
            )
        )

    return candidates


def _build_depletion_candidates(
    db: Session,
    household_id: uuid.UUID,
    items_by_id: dict[uuid.UUID, InventoryItem],
    today: date,
) -> list[AlertCandidate]:
    """Generate predicted run-out alerts from persisted HIGH/MEDIUM forecasts."""
    rows = db.scalars(
        select(ConsumptionPrediction)
        .where(
            ConsumptionPrediction.household_id == household_id,
            ConsumptionPrediction.inventory_item_id.is_not(None),
        )
        .order_by(
            ConsumptionPrediction.prediction_date.desc(),
            ConsumptionPrediction.created_at.desc(),
        )
    ).all()

    seen_item_ids: set[uuid.UUID] = set()
    candidates: list[AlertCandidate] = []
    for pred in rows:
        item_id = pred.inventory_item_id
        if item_id is None or item_id in seen_item_ids:
            continue
        seen_item_ids.add(item_id)

        item = items_by_id.get(item_id)
        if item is None or item.quantity <= 0:
            continue
        if pred.inactive_detected:
            continue
        if pred.confidence not in (PredictionConfidence.HIGH.value, PredictionConfidence.MEDIUM.value):
            continue
        if pred.estimated_days_remaining is None or pred.estimated_days_remaining <= 0:
            continue
        if pred.estimated_days_remaining > 7.0:
            continue

        days_left = max(1, round(pred.estimated_days_remaining))
        depletion_date = pred.prediction_date + timedelta(days=days_left)
        bucket = "3d" if pred.estimated_days_remaining <= 3.0 else "7d"
        day_label = "day" if days_left == 1 else "days"
        candidates.append(
            AlertCandidate(
                type=NotificationType.PREDICTED_DEPLETION,
                dedup_key=f"depletion:{item.id}:{bucket}:{depletion_date.isoformat()}",
                title=f"{item.name} may run out in ~{days_left} {day_label}",
                message=(
                    f"Based on {pred.confidence.lower()} confidence usage forecasts, "
                    f"{item.name} is estimated to run out around {depletion_date.isoformat()}."
                ),
                inventory_item_id=item.id,
            )
        )
    return candidates


def generate_household_notifications(
    db: Session,
    household_id: uuid.UUID,
    today: date | None = None,
) -> GenerationResult:
    """Idempotently sync expiry, stock, and predicted depletion alerts for a household.

    - Inserts new alerts using `dedup_key` with a DB unique constraint and savepoints
      so concurrent calls cannot create duplicate notifications.
    - Removes stale *unread* alerts whose live inventory item no longer matches the
      alert condition (e.g. restocked or expiry updated/superseded). Read alerts and
      alerts for deleted items (`inventory_item_id IS NULL`) are preserved.
    """
    current_date = today if today is not None else get_server_today()
    items = db.scalars(
        select(InventoryItem).where(InventoryItem.household_id == household_id)
    ).all()

    candidates: list[AlertCandidate] = []
    items_by_id: dict[uuid.UUID, InventoryItem] = {}
    for item in items:
        items_by_id[item.id] = item
        candidates.extend(_build_candidates_for_item(item, current_date))
    candidates.extend(_build_depletion_candidates(db, household_id, items_by_id, current_date))

    active_keys = {candidate.dedup_key for candidate in candidates}

    existing_keys = set(
        db.scalars(
            select(Notification.dedup_key).where(Notification.household_id == household_id)
        ).all()
    )

    created_count = 0
    skipped_existing_count = 0
    for candidate in candidates:
        if candidate.dedup_key in existing_keys:
            skipped_existing_count += 1
            continue

        try:
            with db.begin_nested():
                notification = Notification(
                    household_id=household_id,
                    type=candidate.type.value,
                    dedup_key=candidate.dedup_key,
                    title=candidate.title,
                    message=candidate.message,
                    inventory_item_id=candidate.inventory_item_id,
                    is_read=False,
                    read_at=None,
                )
                db.add(notification)
                db.flush()
            created_count += 1
            existing_keys.add(candidate.dedup_key)
        except IntegrityError:
            # Concurrent generator inserted this alert first; safely treat as skipped.
            skipped_existing_count += 1

    # Remove stale unread alerts for live items whose condition resolved or changed bucket.
    stale_unread = db.scalars(
        select(Notification).where(
            Notification.household_id == household_id,
            Notification.inventory_item_id.is_not(None),
            Notification.is_read.is_(False),
        )
    ).all()

    resolved_count = 0
    for existing in stale_unread:
        if existing.dedup_key not in active_keys:
            db.delete(existing)
            resolved_count += 1

    db.commit()

    total_unread = (
        db.scalar(
            select(func.count())
            .select_from(Notification)
            .where(Notification.household_id == household_id, Notification.is_read.is_(False))
        )
        or 0
    )

    return GenerationResult(
        created_count=created_count,
        skipped_existing_count=skipped_existing_count,
        resolved_count=resolved_count,
        total_unread=int(total_unread),
    )
