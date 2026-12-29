from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from pathlib import Path
import uuid

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, inspect

from app.core.config import get_settings
from app.db.session import get_session_factory, reset_db_state
from app.models.consumption_record import ConsumptionRecord
from app.models.enums import ConsumptionTrend, PredictionConfidence, SuggestionStatus
from app.models.inventory_item import InventoryItem
from app.services.consumption_intelligence import compute_item_forecast

BACKEND_ROOT = Path(__file__).resolve().parent.parent


def _register_and_login(client: TestClient, email: str, full_name: str = "User") -> tuple[str, dict[str, str]]:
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


def _create_household(client: TestClient, headers: dict[str, str], name: str = "Intel Home") -> str:
    resp = client.post("/api/v1/households", json={"name": name}, headers=headers)
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


def _create_item(
    client: TestClient,
    hid: str,
    headers: dict[str, str],
    name: str,
    category: str,
    quantity: str,
    unit: str,
) -> dict:
    resp = client.post(
        f"/api/v1/households/{hid}/inventory",
        json={
            "name": name,
            "category": category,
            "quantity": quantity,
            "unit": unit,
            "minimum_stock": "0",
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
                    consumed_at=datetime.combine(d, time(12, 0), tzinfo=timezone.utc),
                )
            )
        db.commit()


def test_forecast_patterns_confidence_weighting_and_depletion(test_env: str) -> None:
    today = date(2026, 12, 29)
    hh_id = uuid.uuid4()

    # 1. Insufficient data (< 3 records / 1 day)
    few_records = [
        ConsumptionRecord(
            household_id=hh_id,
            inventory_item_id=uuid.uuid4(),
            item_name="Salt",
            category="Spices",
            quantity_consumed=Decimal("10"),
            unit="g",
            consumed_at=datetime.combine(today - timedelta(days=1), time(12, 0), tzinfo=timezone.utc),
        )
    ]
    salt_item = InventoryItem(
        id=few_records[0].inventory_item_id,
        household_id=hh_id,
        name="Salt",
        category="Spices",
        quantity=Decimal("500"),
        unit="g",
        minimum_stock=Decimal("0"),
    )
    res_few = compute_item_forecast(few_records, salt_item, as_of_date=today)
    assert res_few.confidence == PredictionConfidence.INSUFFICIENT_DATA
    assert res_few.estimated_days_remaining is None
    assert res_few.predicted_daily_quantity is None

    # 2. Frequent daily consistent item: Milk 500 ml daily for 15 days; stock 2 L -> 4 days!
    milk_id = uuid.uuid4()
    milk_records = [
        ConsumptionRecord(
            household_id=hh_id,
            inventory_item_id=milk_id,
            item_name="Milk",
            category="Dairy",
            quantity_consumed=Decimal("500"),
            unit="ml",
            consumed_at=datetime.combine(today - timedelta(days=i), time(8, 0), tzinfo=timezone.utc),
        )
        for i in range(1, 16)
    ]
    milk_item = InventoryItem(
        id=milk_id,
        household_id=hh_id,
        name="Milk",
        category="Dairy",
        quantity=Decimal("2"),
        unit="L",
        minimum_stock=Decimal("0.5"),
    )
    res_milk = compute_item_forecast(milk_records, milk_item, as_of_date=today)
    assert res_milk.confidence == PredictionConfidence.HIGH
    assert res_milk.pattern_label == "frequent_daily"
    assert res_milk.avg_daily_consumption == Decimal("0.500")
    assert res_milk.predicted_daily_quantity == Decimal("0.500")
    assert res_milk.estimated_days_remaining == 4.0
    assert res_milk.trend_direction == ConsumptionTrend.STABLE

    # 3. Low but consistent item: Cooking Oil 100 ml every 7 days
    oil_id = uuid.uuid4()
    oil_records = [
        ConsumptionRecord(
            household_id=hh_id,
            inventory_item_id=oil_id,
            item_name="Cooking Oil",
            category="Oils",
            quantity_consumed=Decimal("100"),
            unit="ml",
            consumed_at=datetime.combine(today - timedelta(days=7 * i), time(12, 0), tzinfo=timezone.utc),
        )
        for i in range(1, 7)
    ]
    oil_item = InventoryItem(
        id=oil_id,
        household_id=hh_id,
        name="Cooking Oil",
        category="Oils",
        quantity=Decimal("500"),
        unit="ml",
        minimum_stock=Decimal("100"),
    )
    res_oil = compute_item_forecast(oil_records, oil_item, as_of_date=today)
    assert res_oil.pattern_label == "low_consistent"
    assert res_oil.confidence == PredictionConfidence.MEDIUM
    assert res_oil.avg_interval_days == 7.0
    assert float(res_oil.avg_daily_consumption or 0) == pytest.approx(14.286, abs=0.01)

    # 4. Highly variable snacks -> LOW confidence
    snack_id = uuid.uuid4()
    snack_entries = [(1, 20), (2, 200), (5, 10), (9, 300), (14, 15)]
    snack_records = [
        ConsumptionRecord(
            household_id=hh_id,
            inventory_item_id=snack_id,
            item_name="Chips",
            category="Snacks",
            quantity_consumed=Decimal(str(qty)),
            unit="g",
            consumed_at=datetime.combine(today - timedelta(days=days_ago), time(18, 0), tzinfo=timezone.utc),
        )
        for days_ago, qty in snack_entries
    ]
    snack_item = InventoryItem(
        id=snack_id,
        household_id=hh_id,
        name="Chips",
        category="Snacks",
        quantity=Decimal("400"),
        unit="g",
        minimum_stock=Decimal("50"),
    )
    res_snack = compute_item_forecast(snack_records, snack_item, as_of_date=today)
    assert res_snack.confidence == PredictionConfidence.LOW
    assert res_snack.pattern_label == "variable"

    # 5. Recent consumption increase pulls weighted avg above moving avg & flags behavior shift
    coffee_id = uuid.uuid4()
    coffee_records = [
        ConsumptionRecord(
            household_id=hh_id,
            inventory_item_id=coffee_id,
            item_name="Coffee",
            category="Beverages",
            quantity_consumed=Decimal("10") if d_ago > 5 else Decimal("25"),
            unit="g",
            consumed_at=datetime.combine(today - timedelta(days=d_ago), time(9, 0), tzinfo=timezone.utc),
        )
        for d_ago in range(1, 13)
    ]
    coffee_item = InventoryItem(
        id=coffee_id,
        household_id=hh_id,
        name="Coffee",
        category="Beverages",
        quantity=Decimal("300"),
        unit="g",
        minimum_stock=Decimal("50"),
    )
    res_coffee = compute_item_forecast(coffee_records, coffee_item, as_of_date=today)
    assert res_coffee.weighted_avg_daily is not None and res_coffee.moving_avg_daily is not None
    assert res_coffee.weighted_avg_daily > res_coffee.moving_avg_daily
    assert res_coffee.trend_direction == ConsumptionTrend.INCREASING
    assert res_coffee.behavior_shift_detected is True


def test_suggestions_learning_loop_and_household_isolation(client: TestClient) -> None:
    u1_id, h1_headers = _register_and_login(client, "intel1@example.com", "Owner 1")
    _, h2_headers = _register_and_login(client, "intel2@example.com", "Owner 2")
    hid1 = _create_household(client, h1_headers, "Home 1")
    hid2 = _create_household(client, h2_headers, "Home 2")

    milk = _create_item(client, hid1, h1_headers, "Milk", "Dairy", "2000", "ml")
    bread = _create_item(client, hid1, h1_headers, "Bread", "Grains", "10", "pcs")
    eggs = _create_item(client, hid1, h1_headers, "Eggs", "Dairy", "12", "pcs")

    today = datetime.now(timezone.utc).date()
    _seed_records(
        uuid.UUID(hid1),
        uuid.UUID(milk["id"]),
        "Milk",
        "Dairy",
        "ml",
        [(today - timedelta(days=i), Decimal("500")) for i in range(1, 13)],
        recorded_by=uuid.UUID(u1_id),
    )
    _seed_records(
        uuid.UUID(hid1),
        uuid.UUID(bread["id"]),
        "Bread",
        "Grains",
        "pcs",
        [(today - timedelta(days=i), Decimal("2")) for i in range(1, 13)],
        recorded_by=uuid.UUID(u1_id),
    )
    _seed_records(
        uuid.UUID(hid1),
        uuid.UUID(eggs["id"]),
        "Eggs",
        "Dairy",
        "pcs",
        [(today - timedelta(days=i), Decimal("2")) for i in range(1, 13)],
        recorded_by=uuid.UUID(u1_id),
    )

    base1 = f"/api/v1/households/{hid1}/consumption"
    base2 = f"/api/v1/households/{hid2}/consumption"

    # Analytics across daily/weekly/monthly windows
    for period in ("daily", "weekly", "monthly"):
        an = client.get(f"{base1}/analytics", params={"period": period}, headers=h1_headers)
        assert an.status_code == 200, an.text
        assert an.json()["tracked_items_count"] == 3

    # Household isolation
    assert client.get(f"{base1}/analytics", headers=h2_headers).status_code == 403
    assert client.get(f"{base1}/predictions", headers=h2_headers).status_code == 403
    assert client.get(f"{base1}/suggestions", headers=h2_headers).status_code == 403
    assert client.post(f"{base1}/suggestions/generate", headers=h2_headers).status_code == 403

    # Generate suggestions — must NOT deduct stock or create consumption records
    gen = client.post(f"{base1}/suggestions/generate", headers=h1_headers)
    assert gen.status_code == 200, gen.text
    suggestions = {s["item_name"]: s for s in gen.json()}
    assert set(suggestions.keys()) == {"Milk", "Bread", "Eggs"}

    milk_stock_after_gen = client.get(
        f"/api/v1/households/{hid1}/inventory/{milk['id']}", headers=h1_headers
    ).json()["quantity"]
    assert Decimal(milk_stock_after_gen) == Decimal("2000")

    # Repeated generate must NOT duplicate unresolved suggestions
    gen2 = client.post(f"{base1}/suggestions/generate", headers=h1_headers)
    assert gen2.status_code == 200
    assert gen2.json() == []

    # Confirm Milk (500 ml) -> deducts to 1500 ml, creates record with recorded_by
    milk_s = suggestions["Milk"]
    conf_milk = client.post(
        f"{base1}/suggestions/{milk_s['id']}/respond",
        json={"action": "CONFIRM"},
        headers=h1_headers,
    )
    assert conf_milk.status_code == 200, conf_milk.text
    assert conf_milk.json()["suggestion"]["status"] == SuggestionStatus.CONFIRMED.value
    assert conf_milk.json()["consumption_record"]["recorded_by"] == u1_id
    assert Decimal(
        client.get(f"/api/v1/households/{hid1}/inventory/{milk['id']}", headers=h1_headers).json()["quantity"]
    ) == Decimal("1500")

    # Re-responding returns 409
    assert (
        client.post(f"{base1}/suggestions/{milk_s['id']}/respond", json={"action": "CONFIRM"}, headers=h1_headers).status_code
        == 409
    )

    # Edit Bread (suggested 2, confirmed 3) -> deducts 3, marks user_corrected=True on prediction
    bread_s = suggestions["Bread"]
    edit_bread = client.post(
        f"{base1}/suggestions/{bread_s['id']}/respond",
        json={"action": "EDIT", "quantity_consumed": "3"},
        headers=h1_headers,
    )
    assert edit_bread.status_code == 200, edit_bread.text
    assert edit_bread.json()["suggestion"]["status"] == SuggestionStatus.EDITED.value
    assert Decimal(
        client.get(f"/api/v1/households/{hid1}/inventory/{bread['id']}", headers=h1_headers).json()["quantity"]
    ) == Decimal("7")

    # Reject Eggs -> stock untouched (still 12), no consumption record
    eggs_s = suggestions["Eggs"]
    rej_eggs = client.post(
        f"{base1}/suggestions/{eggs_s['id']}/respond",
        json={"action": "REJECT"},
        headers=h1_headers,
    )
    assert rej_eggs.status_code == 200
    assert rej_eggs.json()["suggestion"]["status"] == SuggestionStatus.REJECTED.value
    assert rej_eggs.json()["consumption_record"] is None
    assert Decimal(
        client.get(f"/api/v1/households/{hid1}/inventory/{eggs['id']}", headers=h1_headers).json()["quantity"]
    ) == Decimal("12")

    # Cross-household respond blocked
    assert (
        client.post(f"{base2}/suggestions/{eggs_s['id']}/respond", json={"action": "IGNORE"}, headers=h2_headers).status_code
        == 404
    )

    # Prediction history tracks accuracy & user corrections
    history = client.get(f"{base1}/predictions/history", headers=h1_headers)
    assert history.status_code == 200, history.text
    acc = history.json()["accuracy"]
    assert acc["evaluated_count"] == 2
    assert acc["correction_count"] == 1
    assert acc["mean_absolute_error"] is not None

    # Manual consumption still works and sets recorded_by
    manual = client.post(
        base1,
        json={"inventory_item_id": eggs["id"], "quantity_consumed": "2", "notes": "Breakfast"},
        headers=h1_headers,
    )
    assert manual.status_code == 201, manual.text
    assert manual.json()["recorded_by"] == u1_id


def test_consumption_intelligence_migration_upgrade_downgrade(tmp_path: Path, monkeypatch) -> None:
    db_path = tmp_path / "intel_migration.db"
    db_url = f"sqlite:///{db_path}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    get_settings.cache_clear()
    reset_db_state()
    cfg = Config(str(BACKEND_ROOT / "alembic.ini"))

    try:
        command.upgrade(cfg, "0006_add_document_imports")
        command.upgrade(cfg, "head")
        engine = create_engine(db_url)
        inspector = inspect(engine)
        tables = set(inspector.get_table_names())
        assert {"consumption_predictions", "consumption_suggestions"}.issubset(tables)
        cols = {c["name"] for c in inspector.get_columns("consumption_records")}
        assert "recorded_by" in cols
        engine.dispose()

        command.downgrade(cfg, "0006_add_document_imports")
        engine = create_engine(db_url)
        inspector = inspect(engine)
        tables = set(inspector.get_table_names())
        assert "consumption_predictions" not in tables
        assert "consumption_suggestions" not in tables
        cols = {c["name"] for c in inspector.get_columns("consumption_records")}
        assert "recorded_by" not in cols
        engine.dispose()

        command.upgrade(cfg, "head")
    finally:
        reset_db_state()
        get_settings.cache_clear()


def test_prediction_immutability_future_guard_and_zero_accuracy(test_env: str) -> None:
    from app.models.consumption_intelligence import ConsumptionPrediction
    from app.models.household import Household
    from app.services.consumption_intelligence import (
        compute_prediction_accuracy,
        evaluate_predictions_for_consumption,
    )

    today = datetime.now(timezone.utc).date()
    future_date = today + timedelta(days=3)
    with get_session_factory()() as db:
        hh = Household(name="Accuracy Home")
        db.add(hh)
        db.flush()
        item = InventoryItem(
            household_id=hh.id,
            name="Rice",
            category="Grains",
            quantity=Decimal("5"),
            unit="kg",
            minimum_stock=Decimal("0"),
        )
        db.add(item)
        db.flush()

        future_pred = ConsumptionPrediction(
            household_id=hh.id,
            inventory_item_id=item.id,
            item_name="Rice",
            category="Grains",
            unit="kg",
            prediction_date=future_date,
            window_days=90,
            records_used=10,
            predicted_daily_quantity=Decimal("0.500"),
            confidence="HIGH",
            confidence_reason="test",
        )
        db.add(future_pred)
        db.commit()

        # Future prediction must NOT be evaluated prematurely
        evaluated_future = evaluate_predictions_for_consumption(
            db,
            household_id=hh.id,
            inventory_item_id=item.id,
            actual_quantity=Decimal("0.500"),
            actual_unit="kg",
            consumed_at=datetime.combine(today, time(12, 0), tzinfo=timezone.utc),
            prediction_id=future_pred.id,
        )
        assert evaluated_future is None

        # Past prediction evaluates once and stays immutable on subsequent calls
        past_pred = ConsumptionPrediction(
            household_id=hh.id,
            inventory_item_id=item.id,
            item_name="Rice",
            category="Grains",
            unit="kg",
            prediction_date=today - timedelta(days=1),
            window_days=90,
            records_used=10,
            predicted_daily_quantity=Decimal("0.500"),
            confidence="HIGH",
            confidence_reason="test",
        )
        db.add(past_pred)
        db.commit()

        first_eval = evaluate_predictions_for_consumption(
            db,
            household_id=hh.id,
            inventory_item_id=item.id,
            actual_quantity=Decimal("0.400"),
            actual_unit="kg",
            consumed_at=datetime.combine(today, time(12, 0), tzinfo=timezone.utc),
            prediction_id=past_pred.id,
        )
        assert first_eval is not None
        assert first_eval.actual_quantity == Decimal("0.400")
        db.commit()

        second_eval = evaluate_predictions_for_consumption(
            db,
            household_id=hh.id,
            inventory_item_id=item.id,
            actual_quantity=Decimal("0.999"),
            actual_unit="kg",
            consumed_at=datetime.combine(today, time(12, 0), tzinfo=timezone.utc),
            prediction_id=past_pred.id,
        )
        assert second_eval is None
        db.refresh(past_pred)
        assert past_pred.actual_quantity == Decimal("0.400")

        # Incompatible unit (pcs vs kg) must NOT corrupt evaluation
        incompatible = evaluate_predictions_for_consumption(
            db,
            household_id=hh.id,
            inventory_item_id=item.id,
            actual_quantity=Decimal("2"),
            actual_unit="pcs",
            consumed_at=datetime.combine(future_date, time(12, 0), tzinfo=timezone.utc),
            prediction_id=future_pred.id,
        )
        assert incompatible is None

        # Zero actual quantity must not raise ZeroDivisionError in percentage error calc
        zero_pred = ConsumptionPrediction(
            household_id=hh.id,
            inventory_item_id=item.id,
            item_name="Rice",
            category="Grains",
            unit="kg",
            prediction_date=today - timedelta(days=2),
            window_days=90,
            records_used=5,
            predicted_daily_quantity=Decimal("0.500"),
            actual_quantity=Decimal("0.000"),
            error_amount=Decimal("-0.500"),
            evaluated_at=datetime.now(timezone.utc),
            confidence="MEDIUM",
            confidence_reason="test",
        )
        acc = compute_prediction_accuracy([zero_pred, past_pred])
        assert acc["evaluated_count"] == 2
        assert acc["mean_absolute_error"] is not None
        assert acc["mean_percentage_error"] == pytest.approx(25.0, abs=0.1)


def test_suggestion_unit_mismatch_invalid_edit_ignore_and_rollback(
    client: TestClient,
    monkeypatch,
) -> None:
    u1_id, headers = _register_and_login(client, "verify_intel@example.com", "Verifier")
    hid = _create_household(client, headers, "Verify Home")
    milk = _create_item(client, hid, headers, "Milk", "Dairy", "2000", "ml")
    juice = _create_item(client, hid, headers, "Juice", "Beverages", "2000", "ml")
    water = _create_item(client, hid, headers, "Water", "Beverages", "2000", "ml")

    today = datetime.now(timezone.utc).date()
    for item in (milk, juice, water):
        _seed_records(
            uuid.UUID(hid),
            uuid.UUID(item["id"]),
            item["name"],
            item["category"],
            item["unit"],
            [(today - timedelta(days=i), Decimal("500")) for i in range(1, 13)],
            recorded_by=uuid.UUID(u1_id),
        )

    base = f"/api/v1/households/{hid}/consumption"
    generated = {s["item_name"]: s for s in client.post(f"{base}/suggestions/generate", headers=headers).json()}
    assert set(generated.keys()) == {"Milk", "Juice", "Water"}

    # Invalid edit quantities -> 422
    assert (
        client.post(f"{base}/suggestions/{generated['Juice']['id']}/respond", json={"action": "EDIT"}, headers=headers).status_code
        == 422
    )
    assert (
        client.post(
            f"{base}/suggestions/{generated['Juice']['id']}/respond",
            json={"action": "EDIT", "quantity_consumed": "0"},
            headers=headers,
        ).status_code
        == 422
    )
    assert (
        client.post(
            f"{base}/suggestions/{generated['Juice']['id']}/respond",
            json={"action": "EDIT", "quantity_consumed": "-5"},
            headers=headers,
        ).status_code
        == 422
    )

    # IGNORE leaves stock untouched and creates no ConsumptionRecord
    ign = client.post(
        f"{base}/suggestions/{generated['Juice']['id']}/respond",
        json={"action": "IGNORE"},
        headers=headers,
    )
    assert ign.status_code == 200
    assert ign.json()["suggestion"]["status"] == SuggestionStatus.IGNORED.value
    assert ign.json()["consumption_record"] is None
    assert Decimal(
        client.get(f"/api/v1/households/{hid}/inventory/{juice['id']}", headers=headers).json()["quantity"]
    ) == Decimal("2000")

    # Unit mismatch: change Milk unit from ml -> L after suggestion was created -> 409, stock untouched
    patch_unit = client.patch(
        f"/api/v1/households/{hid}/inventory/{milk['id']}",
        json={"unit": "L", "quantity": "2"},
        headers=headers,
    )
    assert patch_unit.status_code == 200
    mismatch = client.post(
        f"{base}/suggestions/{generated['Milk']['id']}/respond",
        json={"action": "CONFIRM"},
        headers=headers,
    )
    assert mismatch.status_code == 409
    assert "unit changed" in mismatch.json()["detail"].lower()
    assert Decimal(
        client.get(f"/api/v1/households/{hid}/inventory/{milk['id']}", headers=headers).json()["quantity"]
    ) == Decimal("2")

    # Transaction rollback on DB commit failure reverts stock decrement & suggestion status
    from sqlalchemy.exc import OperationalError
    from sqlalchemy.orm import Session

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
            client.post(
                f"{base}/suggestions/{generated['Water']['id']}/respond",
                json={"action": "CONFIRM"},
                headers=headers,
            )

    assert Decimal(
        client.get(f"/api/v1/households/{hid}/inventory/{water['id']}", headers=headers).json()["quantity"]
    ) == Decimal("2000")
    water_pending = [
        s
        for s in client.get(f"{base}/suggestions", params={"status": "PENDING"}, headers=headers).json()
        if s["id"] == generated["Water"]["id"]
    ]
    assert len(water_pending) == 1

