from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from pathlib import Path
import uuid

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, inspect, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.db.session import get_session_factory
from app.models.consumption_intelligence import ConsumptionPrediction
from app.models.consumption_record import ConsumptionRecord
from app.models.enums import (
    ConsumptionSource,
    NotificationType,
    PredictionConfidence,
    StockAuditReason,
    SuggestionRejectReason,
    SuggestionStatus,
)
from app.models.inventory_item import InventoryItem
from app.models.stock_audit import StockAudit
from app.services.consumption_intelligence import (
    compute_item_forecast,
    generate_household_predictions,
)

BACKEND_ROOT = Path(__file__).resolve().parent.parent


def _register_and_login(
    client: TestClient, email: str, full_name: str = "User"
) -> tuple[str, dict[str, str]]:
    reg = client.post(
        "/auth/register",
        json={"email": email, "full_name": full_name, "password": "StrongPassword1!"},
    )
    assert reg.status_code == 201, reg.text
    login = client.post(
        "/auth/login",
        json={"email": email, "password": "StrongPassword1!"},
    )
    assert login.status_code == 200, login.text
    return reg.json()["id"], {"Authorization": f"Bearer {login.json()['access_token']}"}


def _create_household(client: TestClient, headers: dict[str, str], name: str = "P2 Home") -> str:
    resp = client.post("/api/v1/households", json={"name": name}, headers=headers)
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


def _create_item(
    client: TestClient,
    hid: str,
    headers: dict[str, str],
    name: str,
    category: str = "Dairy",
    quantity: str = "10",
    unit: str = "L",
    minimum_stock: str = "1",
) -> dict:
    resp = client.post(
        f"/api/v1/households/{hid}/inventory",
        json={
            "name": name,
            "category": category,
            "quantity": quantity,
            "unit": unit,
            "minimum_stock": minimum_stock,
        },
        headers=headers,
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


def _seed_records(
    household_id: uuid.UUID,
    item_id: uuid.UUID,
    name: str,
    category: str,
    unit: str,
    entries: list[tuple[date, Decimal]],
    recorded_by: uuid.UUID | None = None,
) -> None:
    with get_session_factory()() as db:
        for d, qty in entries:
            db.add(
                ConsumptionRecord(
                    household_id=household_id,
                    inventory_item_id=item_id,
                    recorded_by=recorded_by,
                    item_name=name,
                    category=category,
                    quantity_consumed=qty,
                    unit=unit,
                    consumed_at=datetime.combine(d, time(9, 0), tzinfo=timezone.utc),
                    source=ConsumptionSource.MANUAL.value,
                )
            )
        db.commit()


def test_inactivity_detection_caps_confidence_and_suppresses_depletion(test_env: str) -> None:
    today = date(2026, 12, 31)
    hh_id = uuid.uuid4()
    item_id = uuid.uuid4()

    # Daily usage 20..34 days ago, then 19 days of complete inactivity
    records = [
        ConsumptionRecord(
            household_id=hh_id,
            inventory_item_id=item_id,
            item_name="Oat Milk",
            category="Dairy",
            quantity_consumed=Decimal("250"),
            unit="ml",
            consumed_at=datetime.combine(today - timedelta(days=20 + i), time(8, 0), tzinfo=timezone.utc),
        )
        for i in range(15)
    ]
    item = InventoryItem(
        id=item_id,
        household_id=hh_id,
        name="Oat Milk",
        category="Dairy",
        quantity=Decimal("2"),
        unit="L",
        minimum_stock=Decimal("0"),
    )

    result = compute_item_forecast(records, item, as_of_date=today)
    assert result.inactive_detected is True
    assert result.days_since_last_consumption == 20
    assert result.confidence == PredictionConfidence.LOW
    assert result.estimated_days_remaining is None
    assert result.estimated_depletion_date is None


def test_mad_outlier_resistance_preserves_actual_records(client: TestClient) -> None:
    u_id, headers = _register_and_login(client, "mad@example.com")
    hid = _create_household(client, headers)
    milk = _create_item(client, hid, headers, "Milk", quantity="10", unit="L")
    today = datetime.now(timezone.utc).date()

    entries = [(today - timedelta(days=i), Decimal("0.5")) for i in range(1, 13)]
    # Add one extreme spike (e.g., party batch)
    entries.append((today - timedelta(days=3), Decimal("8.0")))
    _seed_records(
        uuid.UUID(hid),
        uuid.UUID(milk["id"]),
        "Milk",
        "Dairy",
        "L",
        entries,
        recorded_by=uuid.UUID(u_id),
    )

    refresh = client.post(
        f"/api/v1/households/{hid}/consumption/predictions/refresh", headers=headers
    )
    assert refresh.status_code == 200, refresh.text
    items = refresh.json()["items"]
    assert len(items) == 1
    milk_pred = items[0]
    assert milk_pred["outliers_excluded_count"] >= 1
    # Forecast should stay near the typical ~0.5 L/day rather than jumping > 1.0 L/day
    assert Decimal(milk_pred["predicted_daily_quantity"]) < Decimal("0.85")

    # Actual consumption record with 8.0 L must remain untouched in PostgreSQL/SQLite
    with get_session_factory()() as db:
        rows = db.scalars(
            select(ConsumptionRecord).where(
                ConsumptionRecord.household_id == uuid.UUID(hid),
                ConsumptionRecord.inventory_item_id == uuid.UUID(milk["id"]),
            )
        ).all()
        assert len(rows) == 13
        assert any(Decimal(str(r.quantity_consumed)) == Decimal("8.000") for r in rows)


def test_prediction_snapshot_persistence_and_readonly_get(client: TestClient) -> None:
    u_id, headers = _register_and_login(client, "snap@example.com")
    hid = _create_household(client, headers)
    rice = _create_item(client, hid, headers, "Rice", category="Grains", quantity="5", unit="kg")
    today = datetime.now(timezone.utc).date()

    _seed_records(
        uuid.UUID(hid),
        uuid.UUID(rice["id"]),
        "Rice",
        "Grains",
        "kg",
        [(today - timedelta(days=i), Decimal("0.5")) for i in range(1, 11)],
        recorded_by=uuid.UUID(u_id),
    )

    # Read-only GET before any refresh must return empty and write zero rows
    get_before = client.get(f"/api/v1/households/{hid}/consumption/predictions", headers=headers)
    assert get_before.status_code == 200
    assert get_before.json()["items"] == []
    assert get_before.json()["generated_at"] is None
    with get_session_factory()() as db:
        assert db.scalars(select(ConsumptionPrediction)).all() == []

    # Explicit POST refresh persists full snapshot metadata
    refresh = client.post(
        f"/api/v1/households/{hid}/consumption/predictions/refresh", headers=headers
    )
    assert refresh.status_code == 200
    refreshed_body = refresh.json()
    assert refreshed_body["generated_at"] is not None
    assert len(refreshed_body["items"]) == 1
    assert refreshed_body["items"][0]["estimated_depletion_date"] is not None

    with get_session_factory()() as db:
        snaps = db.scalars(
            select(ConsumptionPrediction).where(ConsumptionPrediction.household_id == uuid.UUID(hid))
        ).all()
        assert len(snaps) == 1
        snap = snaps[0]
        assert snap.unique_days == 10
        assert snap.span_days == 10
        assert Decimal(str(snap.total_consumed)) == Decimal("5.000")
        assert snap.last_consumed_at is not None
        assert snap.days_since_last_consumption == 1
        assert snap.inactive_detected is False
        assert snap.outliers_excluded_count == 0

    # Subsequent GET reads the persisted snapshot without inserting new rows
    get_after = client.get(f"/api/v1/households/{hid}/consumption/predictions", headers=headers)
    assert get_after.status_code == 200
    assert get_after.json()["generated_at"] is not None
    assert len(get_after.json()["items"]) == 1
    with get_session_factory()() as db:
        assert len(db.scalars(select(ConsumptionPrediction)).all()) == 1


def test_consumption_trends_endpoint_periods(client: TestClient) -> None:
    u_id, headers = _register_and_login(client, "trends@example.com")
    hid = _create_household(client, headers)
    milk = _create_item(client, hid, headers, "Milk", quantity="3", unit="L")
    today = datetime.now(timezone.utc).date()

    _seed_records(
        uuid.UUID(hid),
        uuid.UUID(milk["id"]),
        "Milk",
        "Dairy",
        "L",
        [(today - timedelta(days=i), Decimal("0.5")) for i in range(1, 15)],
        recorded_by=uuid.UUID(u_id),
    )

    for period, expected_buckets in [("daily", 14), ("weekly", 8), ("monthly", 6)]:
        resp = client.get(
            f"/api/v1/households/{hid}/consumption/trends",
            params={"period": period},
            headers=headers,
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["period"] == period
        assert len(data["series"]) == 1
        assert len(data["series"][0]["buckets"]) == expected_buckets
        assert data["series"][0]["buckets"][0]["predicted_quantity"] is not None


def test_suggestion_rejection_reasons_and_validation(client: TestClient) -> None:
    u_id, headers = _register_and_login(client, "rej@example.com")
    hid = _create_household(client, headers)
    today = datetime.now(timezone.utc).date()

    items = [
        _create_item(client, hid, headers, name, quantity="5000", unit="ml")
        for name in ["Milk", "Juice", "Water", "Tea"]
    ]
    for item in items:
        _seed_records(
            uuid.UUID(hid),
            uuid.UUID(item["id"]),
            item["name"],
            item["category"],
            item["unit"],
            [(today - timedelta(days=i), Decimal("500")) for i in range(1, 12)],
            recorded_by=uuid.UUID(u_id),
        )

    base = f"/api/v1/households/{hid}/consumption"
    generated = {
        s["item_name"]: s
        for s in client.post(f"{base}/suggestions/generate", headers=headers).json()
    }
    assert set(generated.keys()) == {"Milk", "Juice", "Water", "Tea"}

    # Invalid reject_reason -> 422
    assert (
        client.post(
            f"{base}/suggestions/{generated['Milk']['id']}/respond",
            json={"action": "REJECT", "reject_reason": "INVALID_CODE"},
            headers=headers,
        ).status_code
        == 422
    )

    # reject_note without OTHER -> 422
    assert (
        client.post(
            f"{base}/suggestions/{generated['Milk']['id']}/respond",
            json={
                "action": "REJECT",
                "reject_reason": SuggestionRejectReason.TOO_HIGH.value,
                "reject_note": "Not allowed here",
            },
            headers=headers,
        ).status_code
        == 422
    )

    # reject_reason on IGNORE -> 422
    assert (
        client.post(
            f"{base}/suggestions/{generated['Milk']['id']}/respond",
            json={"action": "IGNORE", "reject_reason": SuggestionRejectReason.TOO_LOW.value},
            headers=headers,
        ).status_code
        == 422
    )

    # Valid REJECT with TOO_HIGH -> stock unchanged, no ConsumptionRecord
    r1 = client.post(
        f"{base}/suggestions/{generated['Milk']['id']}/respond",
        json={"action": "REJECT", "reject_reason": SuggestionRejectReason.TOO_HIGH.value},
        headers=headers,
    )
    assert r1.status_code == 200
    assert r1.json()["suggestion"]["status"] == SuggestionStatus.REJECTED.value
    assert r1.json()["suggestion"]["reject_reason"] == "TOO_HIGH"
    assert r1.json()["consumption_record"] is None

    # Valid REJECT with OTHER + reject_note
    r2 = client.post(
        f"{base}/suggestions/{generated['Juice']['id']}/respond",
        json={
            "action": "REJECT",
            "reject_reason": SuggestionRejectReason.OTHER.value,
            "reject_note": "Guests drank yesterday's stock",
        },
        headers=headers,
    )
    assert r2.status_code == 200
    assert r2.json()["suggestion"]["reject_reason"] == "OTHER"
    assert r2.json()["suggestion"]["reject_note"] == "Guests drank yesterday's stock"

    # CONFIRM records source=SUGGESTION
    r3 = client.post(
        f"{base}/suggestions/{generated['Water']['id']}/respond",
        json={"action": "CONFIRM"},
        headers=headers,
    )
    assert r3.status_code == 200
    assert r3.json()["consumption_record"]["source"] == ConsumptionSource.SUGGESTION.value

    # Milk and Juice stock must remain 5000 ml
    for item_name in ("Milk", "Juice"):
        item_id = next(i["id"] for i in items if i["name"] == item_name)
        inv = client.get(f"/api/v1/households/{hid}/inventory/{item_id}", headers=headers).json()
        assert Decimal(inv["quantity"]) == Decimal("5000")


def test_quick_adjust_record_as_consumption_and_rollback(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, headers = _register_and_login(client, "qadj@example.com")
    hid = _create_household(client, headers)
    item = _create_item(client, hid, headers, "Butter", quantity="5", unit="packets")

    # Default (record_as_consumption=False) creates no ConsumptionRecord
    r_plain = client.patch(
        f"/api/v1/households/{hid}/inventory/{item['id']}/quantity",
        json={"delta": "-1"},
        headers=headers,
    )
    assert r_plain.status_code == 200
    assert Decimal(r_plain.json()["quantity"]) == Decimal("4")

    # Positive delta with record_as_consumption=True -> 422
    assert (
        client.patch(
            f"/api/v1/households/{hid}/inventory/{item['id']}/quantity",
            json={"delta": "1", "record_as_consumption": True},
            headers=headers,
        ).status_code
        == 422
    )

    # Negative delta with record_as_consumption=True -> atomic decrement + ConsumptionRecord
    r_cons = client.patch(
        f"/api/v1/households/{hid}/inventory/{item['id']}/quantity",
        json={"delta": "-1.5", "record_as_consumption": True, "notes": "Morning toast"},
        headers=headers,
    )
    assert r_cons.status_code == 200
    assert Decimal(r_cons.json()["quantity"]) == Decimal("2.5")

    with get_session_factory()() as db:
        recs = db.scalars(
            select(ConsumptionRecord).where(
                ConsumptionRecord.household_id == uuid.UUID(hid),
                ConsumptionRecord.inventory_item_id == uuid.UUID(item["id"]),
            )
        ).all()
        assert len(recs) == 1
        assert Decimal(str(recs[0].quantity_consumed)) == Decimal("1.500")
        assert recs[0].source == ConsumptionSource.QUICK_ADJUST.value

    # Negative stock rejected (409) without creating extra ConsumptionRecord
    r_neg = client.patch(
        f"/api/v1/households/{hid}/inventory/{item['id']}/quantity",
        json={"delta": "-10", "record_as_consumption": True},
        headers=headers,
    )
    assert r_neg.status_code == 409

    # Simulated commit failure rolls back BOTH stock decrement and ConsumptionRecord
    real_commit = Session.commit
    fail_once = {"flag": True}

    def _failing_commit(self):
        if fail_once["flag"]:
            fail_once["flag"] = False
            raise OperationalError("COMMIT", {}, Exception("simulated db error"))
        return real_commit(self)

    with monkeypatch.context() as mp:
        mp.setattr(Session, "commit", _failing_commit)
        with pytest.raises(OperationalError):
            client.patch(
                f"/api/v1/households/{hid}/inventory/{item['id']}/quantity",
                json={"delta": "-1", "record_as_consumption": True},
                headers=headers,
            )

    inv = client.get(f"/api/v1/households/{hid}/inventory/{item['id']}", headers=headers).json()
    assert Decimal(inv["quantity"]) == Decimal("2.5")
    with get_session_factory()() as db:
        recs = db.scalars(
            select(ConsumptionRecord).where(
                ConsumptionRecord.household_id == uuid.UUID(hid),
                ConsumptionRecord.inventory_item_id == uuid.UUID(item["id"]),
            )
        ).all()
        assert len(recs) == 1


def test_physical_stock_audit_workflow_and_isolation(client: TestClient) -> None:
    _, h1 = _register_and_login(client, "audit1@example.com")
    _, h2 = _register_and_login(client, "audit2@example.com")
    hid1 = _create_household(client, h1, "Audit Home 1")
    hid2 = _create_household(client, h2, "Audit Home 2")
    item = _create_item(client, hid1, h1, "Sugar", category="Spices", quantity="5", unit="kg")

    # CONSUMED requires physical < recorded
    bad = client.post(
        f"/api/v1/households/{hid1}/inventory/{item['id']}/audit",
        json={"physical_quantity": "6", "reason": StockAuditReason.CONSUMED.value},
        headers=h1,
    )
    assert bad.status_code == 422

    # Non-consumption reason (SPOILED_EXPIRED) updates stock ONLY (no ConsumptionRecord)
    spoiled = client.post(
        f"/api/v1/households/{hid1}/inventory/{item['id']}/audit",
        json={
            "physical_quantity": "4",
            "reason": StockAuditReason.SPOILED_EXPIRED.value,
            "notes": "Clumped from humidity",
        },
        headers=h1,
    )
    assert spoiled.status_code == 200, spoiled.text
    assert spoiled.json()["consumption_record"] is None
    assert Decimal(spoiled.json()["inventory_item"]["quantity"]) == Decimal("4")
    assert Decimal(spoiled.json()["audit"]["difference"]) == Decimal("-1")

    # CONSUMED creates ConsumptionRecord(source=STOCK_AUDIT) linked to audit
    consumed = client.post(
        f"/api/v1/households/{hid1}/inventory/{item['id']}/audit",
        json={"physical_quantity": "2.5", "reason": StockAuditReason.CONSUMED.value},
        headers=h1,
    )
    assert consumed.status_code == 200, consumed.text
    assert consumed.json()["consumption_record"] is not None
    assert consumed.json()["consumption_record"]["source"] == ConsumptionSource.STOCK_AUDIT.value
    assert Decimal(consumed.json()["consumption_record"]["quantity_consumed"]) == Decimal("1.5")
    assert consumed.json()["audit"]["consumption_record_id"] == consumed.json()["consumption_record"]["id"]

    # List audits (scoped to household)
    audits = client.get(f"/api/v1/households/{hid1}/inventory/audits", headers=h1)
    assert audits.status_code == 200
    assert len(audits.json()) == 2

    # Cross-household isolation: h2 gets 403 on h1's endpoints
    assert client.get(f"/api/v1/households/{hid1}/inventory/audits", headers=h2).status_code == 403
    assert client.get(f"/api/v1/households/{hid1}/consumption/trends", headers=h2).status_code == 403
    assert (
        client.post(f"/api/v1/households/{hid1}/consumption/predictions/refresh", headers=h2).status_code
        == 403
    )
    assert (
        client.post(
            f"/api/v1/households/{hid1}/inventory/{item['id']}/audit",
            json={"physical_quantity": "1", "reason": StockAuditReason.MEASUREMENT_CORRECTION.value},
            headers=h2,
        ).status_code
        == 403
    )
    assert client.get(f"/api/v1/households/{hid2}/inventory/audits", headers=h2).json() == []


def test_predicted_depletion_notifications_and_deduplication(client: TestClient) -> None:
    u_id, headers = _register_and_login(client, "depl@example.com")
    hid = _create_household(client, headers)
    milk = _create_item(client, hid, headers, "Milk", quantity="2", unit="L", minimum_stock="0")
    inactive_item = _create_item(client, hid, headers, "Honey", category="Other", quantity="1", unit="L", minimum_stock="0")
    today = datetime.now(timezone.utc).date()

    # Active steady Milk: 0.5 L/day -> ~4 days remaining (<= 7d, HIGH confidence)
    _seed_records(
        uuid.UUID(hid),
        uuid.UUID(milk["id"]),
        "Milk",
        "Dairy",
        "L",
        [(today - timedelta(days=i), Decimal("0.5")) for i in range(1, 15)],
        recorded_by=uuid.UUID(u_id),
    )
    # Inactive Honey: used 25..39 days ago -> should NOT trigger depletion notification
    _seed_records(
        uuid.UUID(hid),
        uuid.UUID(inactive_item["id"]),
        "Honey",
        "Other",
        "L",
        [(today - timedelta(days=25 + i), Decimal("0.2")) for i in range(15)],
        recorded_by=uuid.UUID(u_id),
    )

    with get_session_factory()() as db:
        generate_household_predictions(db, uuid.UUID(hid), persist=True, as_of_date=today)

    gen1 = client.post(f"/api/v1/households/{hid}/notifications/generate", headers=headers)
    assert gen1.status_code == 200, gen1.text
    assert gen1.json()["created_count"] == 1

    # Re-running generate must not duplicate the notification
    gen2 = client.post(f"/api/v1/households/{hid}/notifications/generate", headers=headers)
    assert gen2.status_code == 200
    assert gen2.json()["created_count"] == 0

    listed = client.get(
        f"/api/v1/households/{hid}/notifications",
        params={"type": NotificationType.PREDICTED_DEPLETION.value},
        headers=headers,
    )
    assert listed.status_code == 200
    assert listed.json()["total"] == 1
    assert "Milk" in listed.json()["items"][0]["title"]

    summary = client.get(f"/api/v1/households/{hid}/notifications/summary", headers=headers).json()
    assert summary["counts_by_type"]["PREDICTED_DEPLETION"] == 1


def test_migration_0011_upgrade_and_downgrade(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db_path = tmp_path / "mig_0011.db"
    db_url = f"sqlite:///{db_path}"
    monkeypatch.setenv("DATABASE_URL", db_url)

    cfg = Config(str(BACKEND_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_ROOT / "alembic"))
    cfg.set_main_option("sqlalchemy.url", db_url)

    command.upgrade(cfg, "0010_shopping_list_restock")
    command.upgrade(cfg, "0011_priority2_consumption_intel")

    engine = create_engine(db_url)
    inspector = inspect(engine)
    tables = set(inspector.get_table_names())
    assert "stock_audits" in tables

    pred_cols = {c["name"] for c in inspector.get_columns("consumption_predictions")}
    assert {
        "unique_days",
        "span_days",
        "total_consumed",
        "last_consumed_at",
        "days_since_last_consumption",
        "inactive_detected",
        "outliers_excluded_count",
    }.issubset(pred_cols)

    sugg_cols = {c["name"] for c in inspector.get_columns("consumption_suggestions")}
    assert {"reject_reason", "reject_note"}.issubset(sugg_cols)

    rec_cols = {c["name"] for c in inspector.get_columns("consumption_records")}
    assert "source" in rec_cols
    engine.dispose()

    command.downgrade(cfg, "0010_shopping_list_restock")
    engine = create_engine(db_url)
    inspector = inspect(engine)
    assert "stock_audits" not in set(inspector.get_table_names())
    pred_cols_down = {c["name"] for c in inspector.get_columns("consumption_predictions")}
    assert "inactive_detected" not in pred_cols_down
    engine.dispose()
