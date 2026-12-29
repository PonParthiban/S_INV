from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from pathlib import Path
import uuid

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect
from sqlalchemy.exc import OperationalError

from app.core.config import get_settings
from app.db.session import get_db, get_session_factory, reset_db_state
from app.main import create_app

BACKEND_ROOT = Path(__file__).resolve().parent.parent


def _register_and_login(
    client: TestClient,
    email: str,
    full_name: str,
    password: str = "Str0ngPass!",
) -> dict[str, str]:
    reg = client.post(
        "/auth/register",
        json={"email": email, "full_name": full_name, "password": password},
    )
    assert reg.status_code == 201, reg.text
    login = client.post("/auth/login", json={"email": email, "password": password})
    assert login.status_code == 200, login.text
    return {"Authorization": f"Bearer {login.json()['access_token']}"}


def _create_household(client: TestClient, headers: dict[str, str], name: str = "Kitchen") -> str:
    resp = client.post("/api/v1/households", json={"name": name}, headers=headers)
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


def _add_inventory(
    client: TestClient,
    hid: str,
    headers: dict[str, str],
    name: str,
    category: str = "Grains",
    quantity: str = "5",
    unit: str = "kg",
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


def test_record_consumption_decrements_stock_and_delete_does_not_restore(client: TestClient) -> None:
    headers = _register_and_login(client, "owner@example.com", "Owner")
    hid = _create_household(client, headers)
    item = _add_inventory(client, hid, headers, "Basmati Rice", "Grains", "2.500", "kg")

    resp = client.post(
        f"/api/v1/households/{hid}/consumption",
        json={
            "inventory_item_id": item["id"],
            "quantity_consumed": "0.750",
            "consumed_at": "2026-12-28T18:30:00Z",
            "notes": "  Family dinner  ",
        },
        headers=headers,
    )
    assert resp.status_code == 201, resp.text
    record = resp.json()
    assert record["inventory_item_id"] == item["id"]
    assert record["item_name"] == "Basmati Rice"
    assert record["category"] == "Grains"
    assert record["unit"] == "kg"
    assert Decimal(record["quantity_consumed"]) == Decimal("0.750")
    assert record["notes"] == "Family dinner"

    inv_after = client.get(f"/api/v1/households/{hid}/inventory/{item['id']}", headers=headers).json()
    assert Decimal(inv_after["quantity"]) == Decimal("1.750")

    # Deleting consumption record MUST NOT restore inventory quantity
    deleted = client.delete(
        f"/api/v1/households/{hid}/consumption/{record['id']}",
        headers=headers,
    )
    assert deleted.status_code == 204
    assert (
        client.get(f"/api/v1/households/{hid}/consumption/{record['id']}", headers=headers).status_code
        == 404
    )
    inv_after_delete = client.get(f"/api/v1/households/{hid}/inventory/{item['id']}", headers=headers).json()
    assert Decimal(inv_after_delete["quantity"]) == Decimal("1.750")


def test_insufficient_stock_and_invalid_quantities(client: TestClient) -> None:
    headers = _register_and_login(client, "owner@example.com", "Owner")
    hid = _create_household(client, headers)
    item = _add_inventory(client, hid, headers, "Milk", "Dairy", "1.000", "L")
    url = f"/api/v1/households/{hid}/consumption"

    # Insufficient stock -> 409, no record, stock unchanged
    too_much = client.post(
        url,
        json={"inventory_item_id": item["id"], "quantity_consumed": "1.500"},
        headers=headers,
    )
    assert too_much.status_code == 409
    assert Decimal(client.get(f"/api/v1/households/{hid}/inventory/{item['id']}", headers=headers).json()["quantity"]) == Decimal("1.000")
    assert client.get(url, headers=headers).json()["total"] == 0

    # Invalid quantities -> 422
    for bad_qty in ("0", "-1", "0.1234"):
        resp = client.post(
            url,
            json={"inventory_item_id": item["id"], "quantity_consumed": bad_qty},
            headers=headers,
        )
        assert resp.status_code == 422


def test_consumption_history_survives_inventory_deletion(client: TestClient) -> None:
    headers = _register_and_login(client, "owner@example.com", "Owner")
    hid = _create_household(client, headers)
    item = _add_inventory(client, hid, headers, "Olive Oil", "Oils", "1.000", "L")

    rec = client.post(
        f"/api/v1/households/{hid}/consumption",
        json={"inventory_item_id": item["id"], "quantity_consumed": "0.250"},
        headers=headers,
    )
    assert rec.status_code == 201
    record_id = rec.json()["id"]

    # Delete inventory item
    assert client.delete(f"/api/v1/households/{hid}/inventory/{item['id']}", headers=headers).status_code == 204

    # Consumption history remains with snapshot fields intact and inventory_item_id nulled
    history = client.get(f"/api/v1/households/{hid}/consumption/{record_id}", headers=headers)
    assert history.status_code == 200
    body = history.json()
    assert body["inventory_item_id"] is None
    assert body["item_name"] == "Olive Oil"
    assert body["category"] == "Oils"
    assert body["unit"] == "L"
    assert Decimal(body["quantity_consumed"]) == Decimal("0.250")


def test_consumption_household_isolation_and_auth(client: TestClient) -> None:
    h1_headers = _register_and_login(client, "u1@example.com", "User 1")
    h2_headers = _register_and_login(client, "u2@example.com", "User 2")
    hid1 = _create_household(client, h1_headers, "H1")
    hid2 = _create_household(client, h2_headers, "H2")
    item1 = _add_inventory(client, hid1, h1_headers, "Flour", "Grains", "4", "kg")

    base1 = f"/api/v1/households/{hid1}/consumption"
    base2 = f"/api/v1/households/{hid2}/consumption"

    # Unauthenticated -> 401
    assert client.get(base1).status_code == 401
    assert client.get(f"{base1}/summary").status_code == 401
    assert client.post(base1, json={}).status_code == 401

    # Non-member -> 403
    assert client.get(base1, headers=h2_headers).status_code == 403
    assert client.get(f"{base1}/summary", headers=h2_headers).status_code == 403

    # Cannot consume H1 item through H2 URL -> 404
    assert (
        client.post(
            base2,
            json={"inventory_item_id": item1["id"], "quantity_consumed": "1"},
            headers=h2_headers,
        ).status_code
        == 404
    )

    # Record valid consumption in H1, verify H2 cannot read or delete it
    rec = client.post(
        base1,
        json={"inventory_item_id": item1["id"], "quantity_consumed": "1"},
        headers=h1_headers,
    ).json()
    assert client.get(f"{base1}/{rec['id']}", headers=h2_headers).status_code == 403
    assert client.get(f"{base2}/{rec['id']}", headers=h2_headers).status_code == 404
    assert client.delete(f"{base2}/{rec['id']}", headers=h2_headers).status_code == 404


def test_concurrent_consumption_prevents_over_consuming(test_env: str) -> None:
    app = create_app()
    with TestClient(app) as client:
        headers = _register_and_login(client, "owner@example.com", "Owner")
        hid = _create_household(client, headers)
        item = _add_inventory(client, hid, headers, "Eggs", "Dairy", "10", "pcs")
        url = f"/api/v1/households/{hid}/consumption"

    def consume_three(_: int) -> int:
        with TestClient(app) as thread_client:
            return thread_client.post(
                url,
                json={"inventory_item_id": item["id"], "quantity_consumed": "3"},
                headers=headers,
            ).status_code

    with ThreadPoolExecutor(max_workers=5) as pool:
        statuses = list(pool.map(consume_three, range(5)))

    # From stock of 10, at most 3 consumptions of 3 can succeed (3*3=9 <= 10; 4th would need 12)
    assert statuses.count(201) == 3, statuses
    assert statuses.count(409) == 2, statuses

    with TestClient(app) as client:
        inv = client.get(f"/api/v1/households/{hid}/inventory/{item['id']}", headers=headers).json()
        assert Decimal(inv["quantity"]) == Decimal("1")
        assert client.get(url, headers=headers).json()["total"] == 3


def test_consumption_rolls_back_on_commit_failure(test_env: str) -> None:
    app = create_app()
    with TestClient(app, raise_server_exceptions=False) as client:
        headers = _register_and_login(client, "owner@example.com", "Owner")
        hid = _create_household(client, headers)
        item = _add_inventory(client, hid, headers, "Sugar", "Spices", "5", "kg")

        with get_session_factory()() as db:
            rolled_back = False
            original_commit = db.commit
            original_rollback = db.rollback

            def failing_commit() -> None:
                raise OperationalError("INSERT", {}, Exception("disk full"))

            def tracking_rollback() -> None:
                nonlocal rolled_back
                rolled_back = True
                original_rollback()

            db.commit = failing_commit  # type: ignore[method-assign]
            db.rollback = tracking_rollback  # type: ignore[method-assign]

            def override_get_db():
                yield db

            app.dependency_overrides[get_db] = override_get_db
            try:
                resp = client.post(
                    f"/api/v1/households/{hid}/consumption",
                    json={"inventory_item_id": item["id"], "quantity_consumed": "2"},
                    headers=headers,
                )
            finally:
                app.dependency_overrides.clear()
                db.commit = original_commit  # type: ignore[method-assign]
                db.rollback = original_rollback  # type: ignore[method-assign]

        assert resp.status_code == 500
        assert rolled_back is True
        # Stock must remain untouched and no consumption record created
        inv = client.get(f"/api/v1/households/{hid}/inventory/{item['id']}", headers=headers).json()
        assert Decimal(inv["quantity"]) == Decimal("5")
        assert client.get(f"/api/v1/households/{hid}/consumption", headers=headers).json()["total"] == 0


def test_consumption_search_date_filter_sort_pagination_and_summary(client: TestClient) -> None:
    headers = _register_and_login(client, "owner@example.com", "Owner")
    hid = _create_household(client, headers)
    rice = _add_inventory(client, hid, headers, "Brown Rice", "Grains", "10", "kg")
    milk = _add_inventory(client, hid, headers, "Whole Milk", "Dairy", "10", "L")
    choco = _add_inventory(client, hid, headers, "70% Cocoa", "Snacks", "10", "packets")

    url = f"/api/v1/households/{hid}/consumption"
    for payload in (
        {"inventory_item_id": rice["id"], "quantity_consumed": "1.5", "consumed_at": "2026-12-01T10:00:00Z"},
        {"inventory_item_id": rice["id"], "quantity_consumed": "0.5", "consumed_at": "2026-12-10T10:00:00Z"},
        {"inventory_item_id": milk["id"], "quantity_consumed": "2.0", "consumed_at": "2026-12-15T10:00:00Z"},
        {"inventory_item_id": choco["id"], "quantity_consumed": "1.0", "consumed_at": "2026-12-20T10:00:00Z"},
    ):
        assert client.post(url, json=payload, headers=headers).status_code == 201

    # Search + wildcard escape
    assert client.get(url, params={"search": "rice"}, headers=headers).json()["total"] == 2
    assert [i["item_name"] for i in client.get(url, params={"search": "70%"}, headers=headers).json()["items"]] == [
        "70% Cocoa"
    ]

    # Category filter
    assert client.get(url, params={"category": "Dairy"}, headers=headers).json()["total"] == 1

    # Date range filter + invalid range rejection
    ranged = client.get(
        url,
        params={"start_date": "2026-12-10", "end_date": "2026-12-15"},
        headers=headers,
    ).json()
    assert ranged["total"] == 2
    assert {i["item_name"] for i in ranged["items"]} == {"Brown Rice", "Whole Milk"}
    assert (
        client.get(
            url,
            params={"start_date": "2026-12-20", "end_date": "2026-12-10"},
            headers=headers,
        ).status_code
        == 422
    )

    # Sort by quantity desc + pagination
    p1 = client.get(url, params={"sort_by": "quantity_consumed", "sort_order": "desc", "page": 1, "page_size": 2}, headers=headers).json()
    assert p1["total"] == 4 and p1["total_pages"] == 2
    assert [Decimal(i["quantity_consumed"]) for i in p1["items"]] == [Decimal("2.000"), Decimal("1.500")]

    # Summary (grouped by unit, never summing incompatible units)
    summary = client.get(f"{url}/summary", headers=headers).json()
    assert summary["total_records"] == 4
    assert {u: Decimal(v) for u, v in summary["quantity_by_unit"].items()} == {
        "L": Decimal("2.000"),
        "kg": Decimal("2.000"),
        "packets": Decimal("1.000"),
    }
    assert summary["category_counts"]["Grains"] == 2
    assert summary["category_counts"]["Dairy"] == 1
    assert summary["category_counts"]["Snacks"] == 1
    assert summary["top_items"][0]["item_name"] == "Brown Rice"
    assert summary["top_items"][0]["record_count"] == 2


def test_consumption_migration_upgrade_downgrade(tmp_path: Path, monkeypatch) -> None:
    db_path = tmp_path / "consumption_migration.db"
    db_url = f"sqlite:///{db_path}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    get_settings.cache_clear()
    reset_db_state()
    cfg = Config(str(BACKEND_ROOT / "alembic.ini"))

    try:
        command.upgrade(cfg, "0003_add_shopping_list_items")
        engine = create_engine(db_url)
        with engine.begin() as conn:
            conn.exec_driver_sql(
                "INSERT INTO households (id, name) VALUES ('11111111111111111111111111111111', 'Home')"
            )
            conn.exec_driver_sql(
                "INSERT INTO inventory_items (id, household_id, name, category, quantity, unit, minimum_stock) "
                "VALUES ('22222222222222222222222222222222', '11111111111111111111111111111111', 'Oats', 'Grains', 3, 'kg', 1)"
            )
        engine.dispose()

        command.upgrade(cfg, "head")
        engine = create_engine(db_url)
        inspector = inspect(engine)
        assert "consumption_records" in inspector.get_table_names()
        indexes = {idx["name"] for idx in inspector.get_indexes("consumption_records")}
        assert "ix_consumption_records_household_id" in indexes
        assert "ix_consumption_records_inventory_item_id" in indexes
        assert "ix_consumption_records_household_consumed_at" in indexes
        assert "ix_consumption_records_household_category" in indexes
        with engine.connect() as conn:
            assert conn.exec_driver_sql("SELECT name FROM inventory_items").scalar() == "Oats"
        engine.dispose()

        command.downgrade(cfg, "0003_add_shopping_list_items")
        engine = create_engine(db_url)
        inspector = inspect(engine)
        assert "consumption_records" not in inspector.get_table_names()
        with engine.connect() as conn:
            assert conn.exec_driver_sql("SELECT name FROM inventory_items").scalar() == "Oats"
        engine.dispose()
    finally:
        reset_db_state()
        get_settings.cache_clear()
