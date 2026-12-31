"""Add partial unique indexes for pending shopping list items and consumption predictions.

Revision ID: 0008_hardening_unique_indexes
Revises: 0007_add_consumption_intel
Create Date: 2026-12-31 20:15:00
"""
from collections import defaultdict
from collections.abc import Sequence
from decimal import Decimal

from alembic import op
import sqlalchemy as sa

revision: str = "0008_hardening_unique_indexes"
down_revision: str | None = "0007_add_consumption_intel"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_MAX_NUMERIC_12_3 = Decimal("999999999.999")


def _fmt_qty(value: Decimal) -> str:
    text = format(value.normalize(), "f")
    return text if text else "0"


def _deduplicate_pending_shopping_list_items(conn: sa.Connection) -> None:
    shopping_items = sa.table(
        "shopping_list_items",
        sa.column("id", sa.Uuid()),
        sa.column("household_id", sa.Uuid()),
        sa.column("name", sa.String()),
        sa.column("quantity", sa.Numeric(12, 3)),
        sa.column("unit", sa.String()),
        sa.column("is_purchased", sa.Boolean()),
        sa.column("notes", sa.Text()),
        sa.column("created_at", sa.DateTime(timezone=True)),
    )

    rows = conn.execute(
        sa.select(
            shopping_items.c.id,
            shopping_items.c.household_id,
            shopping_items.c.name,
            shopping_items.c.quantity,
            shopping_items.c.unit,
            shopping_items.c.notes,
            shopping_items.c.created_at,
        )
        .where(shopping_items.c.is_purchased.is_(False))
        .order_by(shopping_items.c.created_at.asc(), shopping_items.c.id.asc())
    ).mappings().all()

    grouped: dict[tuple[object, str], list] = defaultdict(list)
    for row in rows:
        grouped[(row["household_id"], str(row["name"]).lower())].append(row)

    for dup_rows in grouped.values():
        if len(dup_rows) <= 1:
            continue

        canonical = dup_rows[0]
        merged_qty = Decimal(str(canonical["quantity"]))
        canonical_unit = str(canonical["unit"])
        notes_parts: list[str] = []
        if canonical["notes"] and str(canonical["notes"]).strip():
            notes_parts.append(str(canonical["notes"]).strip())

        for dup in dup_rows[1:]:
            dup_qty = Decimal(str(dup["quantity"]))
            dup_unit = str(dup["unit"])
            if dup_unit == canonical_unit and (merged_qty + dup_qty) <= _MAX_NUMERIC_12_3:
                merged_qty += dup_qty
            else:
                note_entry = f"[Merged duplicate: {_fmt_qty(dup_qty)} {dup_unit} {dup['name']}]"
                if note_entry not in notes_parts:
                    notes_parts.append(note_entry)

            if dup["notes"] and str(dup["notes"]).strip():
                dup_note = str(dup["notes"]).strip()
                if dup_note not in notes_parts:
                    notes_parts.append(dup_note)

            conn.execute(shopping_items.delete().where(shopping_items.c.id == dup["id"]))

        merged_notes = "\n".join(notes_parts) if notes_parts else None
        conn.execute(
            shopping_items.update()
            .where(shopping_items.c.id == canonical["id"])
            .values(quantity=merged_qty, notes=merged_notes)
        )


def _deduplicate_consumption_predictions(conn: sa.Connection) -> None:
    predictions = sa.table(
        "consumption_predictions",
        sa.column("id", sa.Uuid()),
        sa.column("household_id", sa.Uuid()),
        sa.column("inventory_item_id", sa.Uuid()),
        sa.column("prediction_date", sa.Date()),
        sa.column("evaluated_at", sa.DateTime(timezone=True)),
        sa.column("created_at", sa.DateTime(timezone=True)),
    )
    suggestions = sa.table(
        "consumption_suggestions",
        sa.column("id", sa.Uuid()),
        sa.column("prediction_id", sa.Uuid()),
    )

    rows = conn.execute(
        sa.select(
            predictions.c.id,
            predictions.c.household_id,
            predictions.c.inventory_item_id,
            predictions.c.prediction_date,
            predictions.c.evaluated_at,
            predictions.c.created_at,
        ).where(predictions.c.inventory_item_id.is_not(None))
    ).mappings().all()

    grouped: dict[tuple[object, object, object], list] = defaultdict(list)
    for row in rows:
        grouped[(row["household_id"], row["inventory_item_id"], row["prediction_date"])].append(row)

    for dup_rows in grouped.values():
        if len(dup_rows) <= 1:
            continue

        # Prefer evaluated snapshots (preserving feedback history), then newest created_at.
        dup_rows.sort(
            key=lambda r: (
                1 if r["evaluated_at"] is not None else 0,
                r["evaluated_at"].isoformat() if r["evaluated_at"] is not None else "",
                r["created_at"].isoformat() if r["created_at"] is not None else "",
                str(r["id"]),
            ),
            reverse=True,
        )
        keeper = dup_rows[0]
        for dup in dup_rows[1:]:
            conn.execute(
                suggestions.update()
                .where(suggestions.c.prediction_id == dup["id"])
                .values(prediction_id=keeper["id"])
            )
            conn.execute(predictions.delete().where(predictions.c.id == dup["id"]))


def upgrade() -> None:
    conn = op.get_bind()
    _deduplicate_pending_shopping_list_items(conn)
    _deduplicate_consumption_predictions(conn)

    op.create_index(
        "uq_shopping_list_items_pending_hh_lower_name",
        "shopping_list_items",
        ["household_id", sa.text("lower(name)")],
        unique=True,
        postgresql_where=sa.text("is_purchased = false"),
        sqlite_where=sa.text("is_purchased = 0"),
    )
    op.create_index(
        "uq_consumption_predictions_hh_item_date",
        "consumption_predictions",
        ["household_id", "inventory_item_id", "prediction_date"],
        unique=True,
        postgresql_where=sa.text("inventory_item_id IS NOT NULL"),
        sqlite_where=sa.text("inventory_item_id IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index(
        "uq_consumption_predictions_hh_item_date",
        table_name="consumption_predictions",
    )
    op.drop_index(
        "uq_shopping_list_items_pending_hh_lower_name",
        table_name="shopping_list_items",
    )
