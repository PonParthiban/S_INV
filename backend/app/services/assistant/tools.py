"""Typed, controlled, read-only backend tool registry & execution service.

Security invariants:
- `household_id` and `user_id` are injected strictly from the authenticated server session.
- Any model-supplied `household_id` or unknown property is rejected by strict validation.
- Tools reuse existing Smart Pantry services/models and return only bounded summaries.
- No direct LLM-to-SQL execution is ever permitted.
"""
from collections.abc import Callable
from datetime import date, timedelta
from decimal import Decimal
import json
import logging
import time
from typing import Any
import uuid

from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from app.models.consumption_record import ConsumptionRecord
from app.models.document_import import ReceiptPrice
from app.models.enums import ItemCategory
from app.models.inventory_item import InventoryItem
from app.models.shopping_list_item import ShoppingListItem
from app.schemas.inventory import compute_expiry_status, compute_stock_status, get_server_today
from app.services.assistant.types import ToolDefinition
from app.services.consumption_intelligence import (
    get_consumption_trends,
    get_household_analytics,
    get_persisted_household_predictions,
)

logger = logging.getLogger(__name__)

_MAX_LIST_LIMIT = 25
_MAX_QUERY_LEN = 120


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _clean_str(value: Any, *, field: str, max_len: int = _MAX_QUERY_LEN) -> str:
    if not isinstance(value, str):
        raise ValueError(f"Parameter '{field}' must be a string.")
    cleaned = value.strip()
    if len(cleaned) > max_len:
        raise ValueError(f"Parameter '{field}' exceeds max length of {max_len}.")
    return cleaned


def _clean_int(value: Any, *, field: str, minimum: int, maximum: int, default: int) -> int:
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"Parameter '{field}' must be an integer.")
    if value < minimum or value > maximum:
        raise ValueError(f"Parameter '{field}' must be between {minimum} and {maximum}.")
    return value


def _clean_bool(value: Any, *, field: str, default: bool) -> bool:
    if value is None:
        return default
    if not isinstance(value, bool):
        raise ValueError(f"Parameter '{field}' must be a boolean.")
    return value


def _clean_category(value: Any) -> str | None:
    if value is None:
        return None
    raw = _clean_str(value, field="category", max_len=40)
    if not raw:
        return None
    for cat in ItemCategory:
        if cat.value.lower() == raw.lower():
            return cat.value
    allowed = ", ".join(c.value for c in ItemCategory)
    raise ValueError(f"Invalid category '{raw}'. Allowed values: {allowed}.")


def _serialize_decimal(val: Decimal | None) -> str | None:
    if val is None:
        return None
    text = f"{val:.3f}".rstrip("0").rstrip(".")
    return text or "0"


def _serialize_money(val: Decimal | None) -> str | None:
    if val is None:
        return None
    return f"{val:.2f}"


# ---------------------------------------------------------------------------
# Strict JSON-Schema tool definitions (additionalProperties: false)
# ---------------------------------------------------------------------------

_TOOL_DEFS: list[ToolDefinition] = [
    ToolDefinition(
        name="get_inventory_summary",
        description="Get aggregate counts of inventory items (total, in stock, low stock, out of stock, expired, expiring soon) and category breakdown.",
        parameters_schema={
            "type": "object",
            "properties": {},
            "required": [],
            "additionalProperties": False,
        },
    ),
    ToolDefinition(
        name="search_inventory",
        description="Search current household inventory items by optional keyword and/or category.",
        parameters_schema={
            "type": "object",
            "properties": {
                "query": {"type": "string", "maxLength": _MAX_QUERY_LEN, "description": "Optional partial item name to search."},
                "category": {"type": "string", "enum": [c.value for c in ItemCategory], "description": "Optional category filter."},
                "limit": {"type": "integer", "minimum": 1, "maximum": _MAX_LIST_LIMIT, "description": "Max items to return (default 15)."},
            },
            "required": [],
            "additionalProperties": False,
        },
    ),
    ToolDefinition(
        name="get_low_stock_items",
        description="List inventory items that are currently low stock or out of stock.",
        parameters_schema={
            "type": "object",
            "properties": {
                "include_out_of_stock": {"type": "boolean", "description": "Include out-of-stock items (default true)."},
                "limit": {"type": "integer", "minimum": 1, "maximum": _MAX_LIST_LIMIT, "description": "Max items to return (default 15)."},
            },
            "required": [],
            "additionalProperties": False,
        },
    ),
    ToolDefinition(
        name="get_expiring_items",
        description="List inventory items that are already expired or expiring within the specified number of days.",
        parameters_schema={
            "type": "object",
            "properties": {
                "within_days": {"type": "integer", "minimum": 0, "maximum": 90, "description": "Look-ahead window in days (default 7)."},
                "include_expired": {"type": "boolean", "description": "Include already-expired items (default true)."},
                "limit": {"type": "integer", "minimum": 1, "maximum": _MAX_LIST_LIMIT, "description": "Max items to return (default 15)."},
            },
            "required": [],
            "additionalProperties": False,
        },
    ),
    ToolDefinition(
        name="get_consumption_summary",
        description="Summarize historical consumption usage, top consumed items, and rolling averages for a period.",
        parameters_schema={
            "type": "object",
            "properties": {
                "period": {"type": "string", "enum": ["daily", "weekly", "monthly"], "description": "Window period (default weekly)."},
                "item_name": {"type": "string", "maxLength": _MAX_QUERY_LEN, "description": "Optional item name filter."},
            },
            "required": [],
            "additionalProperties": False,
        },
    ),
    ToolDefinition(
        name="get_consumption_predictions",
        description="Read persisted consumption predictions, confidence ratings, inactivity flags, and estimated depletion dates (read-only).",
        parameters_schema={
            "type": "object",
            "properties": {
                "item_name": {"type": "string", "maxLength": _MAX_QUERY_LEN, "description": "Optional item name filter."},
                "limit": {"type": "integer", "minimum": 1, "maximum": _MAX_LIST_LIMIT, "description": "Max items to return (default 15)."},
            },
            "required": [],
            "additionalProperties": False,
        },
    ),
    ToolDefinition(
        name="get_consumption_trends",
        description="Get bucketed historical consumption trend data vs predicted baseline for top household items.",
        parameters_schema={
            "type": "object",
            "properties": {
                "period": {"type": "string", "enum": ["daily", "weekly", "monthly"], "description": "Trend period (default weekly)."},
                "item_name": {"type": "string", "maxLength": _MAX_QUERY_LEN, "description": "Optional item name filter."},
            },
            "required": [],
            "additionalProperties": False,
        },
    ),
    ToolDefinition(
        name="get_shopping_list",
        description="Retrieve household shopping list items (pending, purchased, or all).",
        parameters_schema={
            "type": "object",
            "properties": {
                "status": {"type": "string", "enum": ["pending", "purchased", "all"], "description": "Filter status (default pending)."},
                "limit": {"type": "integer", "minimum": 1, "maximum": _MAX_LIST_LIMIT, "description": "Max items to return (default 20)."},
            },
            "required": [],
            "additionalProperties": False,
        },
    ),
    ToolDefinition(
        name="get_price_history",
        description="Inspect receipt price history, latest price, average/min/max prices, and price direction for household purchases.",
        parameters_schema={
            "type": "object",
            "properties": {
                "item_name": {"type": "string", "maxLength": _MAX_QUERY_LEN, "description": "Optional item name filter."},
                "limit": {"type": "integer", "minimum": 1, "maximum": _MAX_LIST_LIMIT, "description": "Max recent entries (default 15)."},
            },
            "required": [],
            "additionalProperties": False,
        },
    ),
    ToolDefinition(
        name="get_household_summary",
        description="Get a high-level snapshot across inventory, expiring items, shopping list, and tracked consumption.",
        parameters_schema={
            "type": "object",
            "properties": {},
            "required": [],
            "additionalProperties": False,
        },
    ),
]

TOOL_DEFINITIONS: dict[str, ToolDefinition] = {t.name: t for t in _TOOL_DEFS}


def list_tool_definitions() -> list[ToolDefinition]:
    return list(_TOOL_DEFS)


# ---------------------------------------------------------------------------
# Tool implementations (always scoped to server-injected household_id)
# ---------------------------------------------------------------------------


def _run_inventory_summary(db: Session, household_id: uuid.UUID, _args: dict[str, Any]) -> dict[str, Any]:
    today = get_server_today()
    soon_cutoff = today + timedelta(days=7)

    row = db.execute(
        select(
            func.count().label("total"),
            func.coalesce(func.sum(case((InventoryItem.quantity == 0, 1), else_=0)), 0).label("out_of_stock"),
            func.coalesce(
                func.sum(
                    case(
                        ((InventoryItem.quantity > 0) & (InventoryItem.quantity <= InventoryItem.minimum_stock), 1),
                        else_=0,
                    )
                ),
                0,
            ).label("low_stock"),
            func.coalesce(
                func.sum(case((InventoryItem.quantity > InventoryItem.minimum_stock, 1), else_=0)), 0
            ).label("in_stock"),
            func.coalesce(
                func.sum(
                    case((InventoryItem.expiry_date.is_not(None) & (InventoryItem.expiry_date < today), 1), else_=0)
                ),
                0,
            ).label("expired"),
            func.coalesce(
                func.sum(
                    case(
                        (
                            InventoryItem.expiry_date.is_not(None)
                            & (InventoryItem.expiry_date >= today)
                            & (InventoryItem.expiry_date <= soon_cutoff),
                            1,
                        ),
                        else_=0,
                    )
                ),
                0,
            ).label("expiring_7d"),
        ).where(InventoryItem.household_id == household_id)
    ).one()

    cat_rows = db.execute(
        select(InventoryItem.category, func.count())
        .where(InventoryItem.household_id == household_id)
        .group_by(InventoryItem.category)
        .order_by(func.count().desc())
    ).all()

    return {
        "total_items": int(row.total),
        "in_stock_count": int(row.in_stock),
        "low_stock_count": int(row.low_stock),
        "out_of_stock_count": int(row.out_of_stock),
        "expired_count": int(row.expired),
        "expiring_within_7_days_count": int(row.expiring_7d),
        "categories": {cat: int(cnt) for cat, cnt in cat_rows},
    }


def _run_search_inventory(db: Session, household_id: uuid.UUID, args: dict[str, Any]) -> dict[str, Any]:
    today = get_server_today()
    query = _clean_str(args.get("query", ""), field="query") if args.get("query") is not None else ""
    category = _clean_category(args.get("category"))
    limit = _clean_int(args.get("limit"), field="limit", minimum=1, maximum=_MAX_LIST_LIMIT, default=15)

    filters = [InventoryItem.household_id == household_id]
    if query:
        pattern = f"%{_escape_like(query)}%"
        filters.append(InventoryItem.name.ilike(pattern, escape="\\"))
    if category:
        filters.append(InventoryItem.category == category)

    rows = db.scalars(
        select(InventoryItem)
        .where(*filters)
        .order_by(InventoryItem.name.asc(), InventoryItem.id.asc())
        .limit(limit)
    ).all()

    return {
        "query": query or None,
        "category": category,
        "count": len(rows),
        "items": [
            {
                "id": str(r.id),
                "name": r.name,
                "category": r.category,
                "quantity": _serialize_decimal(r.quantity),
                "unit": r.unit,
                "minimum_stock": _serialize_decimal(r.minimum_stock),
                "stock_status": compute_stock_status(r.quantity, r.minimum_stock).value,
                "expiry_date": r.expiry_date.isoformat() if r.expiry_date else None,
                "expiry_status": compute_expiry_status(r.expiry_date, today).value,
            }
            for r in rows
        ],
    }


def _run_low_stock_items(db: Session, household_id: uuid.UUID, args: dict[str, Any]) -> dict[str, Any]:
    include_oos = _clean_bool(args.get("include_out_of_stock"), field="include_out_of_stock", default=True)
    limit = _clean_int(args.get("limit"), field="limit", minimum=1, maximum=_MAX_LIST_LIMIT, default=15)

    cond = (
        (InventoryItem.quantity <= InventoryItem.minimum_stock)
        if include_oos
        else ((InventoryItem.quantity > 0) & (InventoryItem.quantity <= InventoryItem.minimum_stock))
    )
    rows = db.scalars(
        select(InventoryItem)
        .where(InventoryItem.household_id == household_id, cond)
        .order_by(InventoryItem.quantity.asc(), InventoryItem.name.asc())
        .limit(limit)
    ).all()

    return {
        "count": len(rows),
        "items": [
            {
                "id": str(r.id),
                "name": r.name,
                "category": r.category,
                "quantity": _serialize_decimal(r.quantity),
                "minimum_stock": _serialize_decimal(r.minimum_stock),
                "unit": r.unit,
                "stock_status": compute_stock_status(r.quantity, r.minimum_stock).value,
            }
            for r in rows
        ],
    }


def _run_expiring_items(db: Session, household_id: uuid.UUID, args: dict[str, Any]) -> dict[str, Any]:
    within_days = _clean_int(args.get("within_days"), field="within_days", minimum=0, maximum=90, default=7)
    include_expired = _clean_bool(args.get("include_expired"), field="include_expired", default=True)
    limit = _clean_int(args.get("limit"), field="limit", minimum=1, maximum=_MAX_LIST_LIMIT, default=15)

    today = get_server_today()
    cutoff = today + timedelta(days=within_days)
    date_cond = (
        (InventoryItem.expiry_date <= cutoff)
        if include_expired
        else ((InventoryItem.expiry_date >= today) & (InventoryItem.expiry_date <= cutoff))
    )
    rows = db.scalars(
        select(InventoryItem)
        .where(
            InventoryItem.household_id == household_id,
            InventoryItem.expiry_date.is_not(None),
            date_cond,
        )
        .order_by(InventoryItem.expiry_date.asc(), InventoryItem.name.asc())
        .limit(limit)
    ).all()

    return {
        "as_of_date": today.isoformat(),
        "within_days": within_days,
        "count": len(rows),
        "items": [
            {
                "id": str(r.id),
                "name": r.name,
                "category": r.category,
                "quantity": _serialize_decimal(r.quantity),
                "unit": r.unit,
                "expiry_date": r.expiry_date.isoformat() if r.expiry_date else None,
                "days_until_expiry": (r.expiry_date - today).days if r.expiry_date else None,
                "expiry_status": compute_expiry_status(r.expiry_date, today).value,
            }
            for r in rows
        ],
    }


def _run_consumption_summary(db: Session, household_id: uuid.UUID, args: dict[str, Any]) -> dict[str, Any]:
    raw_period = args.get("period", "weekly")
    period = _clean_str(raw_period, field="period", max_len=20).lower()
    if period not in ("daily", "weekly", "monthly"):
        raise ValueError("Parameter 'period' must be one of: daily, weekly, monthly.")
    item_filter = _clean_str(args["item_name"], field="item_name").lower() if args.get("item_name") else None

    analytics = get_household_analytics(db, household_id, period=period)
    items = analytics["items"]
    if item_filter:
        items = [i for i in items if item_filter in i.item_name.lower()]

    total_all_records = db.scalar(
        select(func.count()).select_from(ConsumptionRecord).where(ConsumptionRecord.household_id == household_id)
    ) or 0

    return {
        "period": period,
        "window_days": analytics["window_days"],
        "as_of_date": analytics["as_of_date"].isoformat(),
        "total_records_in_window": analytics["total_records"],
        "total_records_all_time": int(total_all_records),
        "tracked_items_count": len(items),
        "items": [
            {
                "item_name": i.item_name,
                "category": i.category.value,
                "unit": i.unit.value,
                "total_consumed": _serialize_decimal(i.total_consumed),
                "records_used": i.records_used,
                "avg_daily_consumption": _serialize_decimal(i.avg_daily_consumption),
                "avg_weekly_consumption": _serialize_decimal(i.avg_weekly_consumption),
                "trend_direction": i.trend_direction.value,
                "trend_change_pct": i.trend_change_pct,
                "confidence": i.confidence.value,
                "inactive_detected": i.inactive_detected,
                "current_stock": _serialize_decimal(i.current_stock),
                "estimated_days_remaining": i.estimated_days_remaining,
                "estimated_depletion_date": (
                    i.estimated_depletion_date.isoformat() if i.estimated_depletion_date else None
                ),
            }
            for i in items[:15]
        ],
    }


def _run_consumption_predictions(db: Session, household_id: uuid.UUID, args: dict[str, Any]) -> dict[str, Any]:
    item_filter = _clean_str(args["item_name"], field="item_name").lower() if args.get("item_name") else None
    limit = _clean_int(args.get("limit"), field="limit", minimum=1, maximum=_MAX_LIST_LIMIT, default=15)

    as_of_date, generated_at, preds = get_persisted_household_predictions(db, household_id)
    if item_filter:
        preds = [p for p in preds if item_filter in p.item_name.lower()]

    return {
        "as_of_date": as_of_date.isoformat(),
        "generated_at": generated_at.isoformat() if generated_at else None,
        "count": len(preds),
        "items": [
            {
                "item_name": p.item_name,
                "unit": p.unit.value,
                "predicted_daily_quantity": _serialize_decimal(p.predicted_daily_quantity),
                "predicted_weekly_quantity": _serialize_decimal(p.predicted_weekly_quantity),
                "confidence": p.confidence.value,
                "confidence_reason": p.confidence_reason,
                "inactive_detected": p.inactive_detected,
                "days_since_last_consumption": p.days_since_last_consumption,
                "outliers_excluded_count": p.outliers_excluded_count,
                "estimated_days_remaining": p.estimated_days_remaining,
                "estimated_depletion_date": (
                    p.estimated_depletion_date.isoformat() if p.estimated_depletion_date else None
                ),
                "trend_direction": p.trend_direction.value,
                "unique_days": p.unique_days,
                "span_days": p.span_days,
            }
            for p in preds[:limit]
        ],
    }


def _run_consumption_trends(db: Session, household_id: uuid.UUID, args: dict[str, Any]) -> dict[str, Any]:
    raw_period = args.get("period", "weekly")
    period = _clean_str(raw_period, field="period", max_len=20).lower()
    if period not in ("daily", "weekly", "monthly"):
        raise ValueError("Parameter 'period' must be one of: daily, weekly, monthly.")
    item_filter = _clean_str(args["item_name"], field="item_name").lower() if args.get("item_name") else None

    trends = get_consumption_trends(db, household_id, period=period)
    series = trends["series"]
    if item_filter:
        series = [s for s in series if item_filter in s["item_name"].lower()]

    return {
        "period": period,
        "as_of_date": trends["as_of_date"].isoformat() if isinstance(trends["as_of_date"], date) else str(trends["as_of_date"]),
        "series": [
            {
                "item_name": s["item_name"],
                "unit": s["unit"].value if hasattr(s["unit"], "value") else s["unit"],
                "confidence": s["confidence"].value if hasattr(s["confidence"], "value") else s["confidence"],
                "inactive_detected": s["inactive_detected"],
                "buckets": [
                    {
                        "label": b["label"],
                        "actual_quantity": _serialize_decimal(b["actual_quantity"]),
                        "predicted_quantity": _serialize_decimal(b["predicted_quantity"]),
                    }
                    for b in s["buckets"][-8:]
                ],
            }
            for s in series[:5]
        ],
    }


def _run_shopping_list(db: Session, household_id: uuid.UUID, args: dict[str, Any]) -> dict[str, Any]:
    raw_status = args.get("status", "pending")
    status_filter = _clean_str(raw_status, field="status", max_len=20).lower()
    if status_filter not in ("pending", "purchased", "all"):
        raise ValueError("Parameter 'status' must be one of: pending, purchased, all.")
    limit = _clean_int(args.get("limit"), field="limit", minimum=1, maximum=_MAX_LIST_LIMIT, default=20)

    filters = [ShoppingListItem.household_id == household_id]
    if status_filter == "pending":
        filters.append(ShoppingListItem.is_purchased.is_(False))
    elif status_filter == "purchased":
        filters.append(ShoppingListItem.is_purchased.is_(True))

    rows = db.scalars(
        select(ShoppingListItem)
        .where(*filters)
        .order_by(ShoppingListItem.is_purchased.asc(), ShoppingListItem.created_at.desc())
        .limit(limit)
    ).all()

    return {
        "status_filter": status_filter,
        "count": len(rows),
        "items": [
            {
                "id": str(r.id),
                "name": r.name,
                "category": r.category,
                "quantity": _serialize_decimal(r.quantity),
                "unit": r.unit,
                "is_purchased": r.is_purchased,
                "notes": r.notes,
            }
            for r in rows
        ],
    }


def _run_price_history(db: Session, household_id: uuid.UUID, args: dict[str, Any]) -> dict[str, Any]:
    item_filter = _clean_str(args["item_name"], field="item_name") if args.get("item_name") else None
    limit = _clean_int(args.get("limit"), field="limit", minimum=1, maximum=_MAX_LIST_LIMIT, default=15)

    filters = [ReceiptPrice.household_id == household_id]
    if item_filter:
        pattern = f"%{_escape_like(item_filter)}%"
        filters.append(ReceiptPrice.item_name.ilike(pattern, escape="\\"))

    rows = db.scalars(
        select(ReceiptPrice)
        .where(*filters)
        .order_by(
            case((ReceiptPrice.purchase_date.is_(None), 1), else_=0).asc(),
            ReceiptPrice.purchase_date.desc(),
            ReceiptPrice.created_at.desc(),
        )
        .limit(limit)
    ).all()

    # Aggregate stats grouped by normalized item name + unit
    grouped: dict[tuple[str, str], list[ReceiptPrice]] = {}
    for r in rows:
        key = (r.item_name.lower(), r.unit)
        grouped.setdefault(key, []).append(r)

    stats: list[dict[str, Any]] = []
    for (_norm, unit), grp in grouped.items():
        prices = [g.unit_price for g in grp if g.unit_price is not None]
        if not prices:
            continue
        latest_row = grp[0]
        latest_price = latest_row.unit_price
        avg_price = sum(prices, Decimal("0")) / Decimal(len(prices))
        trend = "stable"
        if len(prices) >= 2 and prices[-1] > 0:
            oldest_price = prices[-1]
            diff = latest_price - oldest_price
            if diff > Decimal("0.01"):
                trend = "increased"
            elif diff < Decimal("-0.01"):
                trend = "decreased"
        stats.append(
            {
                "item_name": latest_row.item_name,
                "unit": unit,
                "observations": len(prices),
                "latest_price": _serialize_money(latest_price),
                "latest_date": latest_row.purchase_date.isoformat() if latest_row.purchase_date else None,
                "latest_store": latest_row.store_name,
                "avg_price": _serialize_money(avg_price),
                "min_price": _serialize_money(min(prices)),
                "max_price": _serialize_money(max(prices)),
                "price_direction": trend,
            }
        )

    return {
        "item_filter": item_filter,
        "count": len(rows),
        "items": stats[:limit],
        "recent_entries": [
            {
                "item_name": r.item_name,
                "quantity": _serialize_decimal(r.quantity),
                "unit": r.unit,
                "unit_price": _serialize_money(r.unit_price),
                "line_total": _serialize_money(r.line_total),
                "store_name": r.store_name,
                "purchase_date": r.purchase_date.isoformat() if r.purchase_date else None,
            }
            for r in rows[:limit]
        ],
    }


def _run_household_summary(db: Session, household_id: uuid.UUID, _args: dict[str, Any]) -> dict[str, Any]:
    inv = _run_inventory_summary(db, household_id, {})
    low = _run_low_stock_items(db, household_id, {"limit": 5})
    exp = _run_expiring_items(db, household_id, {"within_days": 7, "limit": 5})
    shop = _run_shopping_list(db, household_id, {"status": "pending", "limit": 10})
    cons = _run_consumption_summary(db, household_id, {"period": "weekly"})
    preds = _run_consumption_predictions(db, household_id, {"limit": 5})

    return {
        "inventory": inv,
        "low_stock_preview": low["items"],
        "expiring_preview": exp["items"],
        "pending_shopping_count": shop["count"],
        "pending_shopping_preview": shop["items"][:5],
        "weekly_consumption_records": cons["total_records_in_window"],
        "predictions_count": preds["count"],
        "predictions_preview": preds["items"],
    }


_TOOL_HANDLERS: dict[str, Callable[[Session, uuid.UUID, dict[str, Any]], dict[str, Any]]] = {
    "get_inventory_summary": _run_inventory_summary,
    "search_inventory": _run_search_inventory,
    "get_low_stock_items": _run_low_stock_items,
    "get_expiring_items": _run_expiring_items,
    "get_consumption_summary": _run_consumption_summary,
    "get_consumption_predictions": _run_consumption_predictions,
    "get_consumption_trends": _run_consumption_trends,
    "get_shopping_list": _run_shopping_list,
    "get_price_history": _run_price_history,
    "get_household_summary": _run_household_summary,
}


def validate_tool_arguments(tool_name: str, arguments: Any) -> dict[str, Any]:
    """Enforce strict JSON-Schema rules (no unknown properties, no household_id injection)."""
    tool_def = TOOL_DEFINITIONS.get(tool_name)
    if tool_def is None:
        raise ValueError(f"Unknown tool '{tool_name}'.")
    if not isinstance(arguments, dict):
        raise ValueError("Tool arguments must be a JSON object.")

    allowed_props = set(tool_def.parameters_schema.get("properties", {}).keys())
    unknown = set(arguments.keys()) - allowed_props
    if unknown:
        raise ValueError(
            f"Unexpected argument(s) for '{tool_name}': {', '.join(sorted(unknown))}."
        )
    return dict(arguments)


def execute_tool(
    db: Session,
    *,
    household_id: uuid.UUID,
    tool_name: str,
    arguments: Any,
) -> dict[str, Any]:
    """Execute a validated read-only tool strictly scoped to `household_id`."""
    start = time.monotonic()
    try:
        validated = validate_tool_arguments(tool_name, arguments)
        handler = _TOOL_HANDLERS[tool_name]
        data = handler(db, household_id, validated)
        elapsed_ms = int((time.monotonic() - start) * 1000)
        logger.info(
            "assistant.tool_call name=%s household=%s ok=true latency_ms=%d",
            tool_name,
            household_id,
            elapsed_ms,
        )
        return {"ok": True, "tool": tool_name, "data": data, "latency_ms": elapsed_ms}
    except ValueError as exc:
        return {"ok": False, "tool": tool_name, "error": str(exc), "retryable": False}
    except Exception:
        logger.exception("assistant.tool_call name=%s household=%s ok=false", tool_name, household_id)
        return {
            "ok": False,
            "tool": tool_name,
            "error": "Unable to retrieve household data right now.",
            "retryable": True,
        }


def frame_untrusted_tool_output(result: dict[str, Any]) -> str:
    """Wrap tool results in explicit untrusted-data delimiters to defend against prompt injection."""
    payload = json.dumps(result, ensure_ascii=False, default=str)
    # Neutralize accidental closing delimiter inside user-supplied item names or notes.
    safe_payload = payload.replace("</household_data_untrusted>", "[removed]")
    return (
        "<household_data_untrusted>\n"
        f"{safe_payload}\n"
        "</household_data_untrusted>"
    )
