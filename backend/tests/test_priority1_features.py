from concurrent.futures import ThreadPoolExecutor
from datetime import date
from decimal import Decimal
from pathlib import Path
import uuid

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

from app.core.config import get_settings
from app.db.session import get_session_factory, reset_db_state
from app.models import DocumentImport, InventoryItem, ReceiptPrice, ShoppingListItem

BACKEND_ROOT = Path(__file__).resolve().parent.parent


def _register_and_login(client: TestClient, email: str, full_name: str = "User") -> dict[str, str]:
    reg = client.post(
        "/auth/register",
        json={"email": email, "full_name": full_name, "password": "StrongPassword1!"},
    )
    assert reg.status_code == 201, reg.text
    login = client.post("/auth/login", json={"email": email, "password": "StrongPassword1!"})
    assert login.status_code == 200, login.text
    return {"Authorization": f"Bearer {login.json()['access_token']}"}


def _create_household(client: TestClient, headers: dict[str, str], name: str = "Home") -> str:
    resp = client.post("/api/v1/households", json={"name": name}, headers=headers)
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


# ---------------------------------------------------------------------------
# 1. Receipt Price History API
# ---------------------------------------------------------------------------

def test_receipt_price_history_summary_item_and_isolation(client: TestClient) -> None:
    h1 = _register_and_login(client, "p1_prices1@example.com", "Owner 1")
    h2 = _register_and_login(client, "p1_prices2@example.com", "Owner 2")
    hid1 = _create_household(client, h1, "Price Home 1")
    hid2 = _create_household(client, h2, "Price Home 2")

    with get_session_factory()() as db:
        doc = DocumentImport(
            household_id=uuid.UUID(hid1),
            original_filename="receipt.png",
            stored_filename=f"{uuid.uuid4().hex}.png",
            content_type="image/png",
            file_size_bytes=1234,
            page_count=1,
            document_type="RECEIPT",
            processing_status="COMPLETED",
        )
        db.add(doc)
        db.flush()
        db.add_all(
            [
                ReceiptPrice(
                    household_id=uuid.UUID(hid1),
                    document_import_id=doc.id,
                    item_name="Whole Milk",
                    store_name="Fresh Mart",
                    purchase_date=date(2026, 12, 1),
                    quantity=Decimal("2.000"),
                    unit="L",
                    unit_price=Decimal("3.00"),
                    line_total=Decimal("6.00"),
                ),
                ReceiptPrice(
                    household_id=uuid.UUID(hid1),
                    document_import_id=doc.id,
                    item_name="whole milk",
                    store_name="Corner Store",
                    purchase_date=date(2026, 12, 15),
                    quantity=Decimal("1.000"),
                    unit="L",
                    unit_price=Decimal("3.50"),
                    line_total=Decimal("3.50"),
                ),
                ReceiptPrice(
                    household_id=uuid.UUID(hid1),
                    document_import_id=doc.id,
                    item_name="Basmati Rice",
                    store_name="Fresh Mart",
                    purchase_date=date(2026, 12, 10),
                    quantity=Decimal("5.000"),
                    unit="kg",
                    unit_price=Decimal("2.40"),
                    line_total=Decimal("12.00"),
                ),
            ]
        )
        db.commit()

    base1 = f"/api/v1/households/{hid1}/prices"
    base2 = f"/api/v1/households/{hid2}/prices"

    # Auth & household isolation
    assert client.get(base1).status_code == 401
    assert client.get(base1, headers=h2).status_code == 403
    assert client.get(f"{base1}/summary", headers=h2).status_code == 403
    assert client.get(f"{base1}/items/Whole%20Milk", headers=h2).status_code == 403
    assert client.get(base2, headers=h2).json()["total"] == 0

    # List + filters
    all_rows = client.get(base1, headers=h1)
    assert all_rows.status_code == 200
    assert all_rows.json()["total"] == 3
    assert all_rows.json()["items"][0]["store_name"] == "Corner Store"

    filtered = client.get(base1, params={"store_name": "Fresh Mart"}, headers=h1)
    assert filtered.status_code == 200 and filtered.json()["total"] == 2

    # Summary
    summary = client.get(f"{base1}/summary", headers=h1).json()
    assert summary["total_records"] == 3
    assert summary["distinct_items"] == 2
    assert summary["distinct_stores"] == 2
    assert Decimal(summary["total_spend"]) == Decimal("21.50")
    assert summary["top_stores"][0]["store_name"] == "Fresh Mart"
    assert Decimal(summary["top_stores"][0]["total_spend"]) == Decimal("18.00")

    # Item-specific history (case-insensitive)
    milk_hist = client.get(f"{base1}/items/WHOLE%20MILK", headers=h1)
    assert milk_hist.status_code == 200
    stats = milk_hist.json()["stats"]
    assert stats["record_count"] == 2
    assert Decimal(stats["min_unit_price"]) == Decimal("3.00")
    assert Decimal(stats["max_unit_price"]) == Decimal("3.50")
    assert Decimal(stats["avg_unit_price"]) == Decimal("3.25")
    assert Decimal(stats["latest_unit_price"]) == Decimal("3.50")
    assert stats["latest_store_name"] == "Corner Store"

    # Invalid date range rejected
    assert client.get(base1, params={"start_date": "2026-12-20", "end_date": "2026-12-01"}, headers=h1).status_code == 422


# ---------------------------------------------------------------------------
# 2. Shopping List -> Inventory restock flow
# ---------------------------------------------------------------------------

def test_move_to_inventory_create_increase_mismatch_and_duplicate_guard(client: TestClient) -> None:
    h1 = _register_and_login(client, "p1_restock1@example.com", "Owner 1")
    h2 = _register_and_login(client, "p1_restock2@example.com", "Owner 2")
    hid1 = _create_household(client, h1, "Restock Home 1")
    hid2 = _create_household(client, h2, "Restock Home 2")

    shop_base = f"/api/v1/households/{hid1}/shopping-list"
    inv_base = f"/api/v1/households/{hid1}/inventory"

    # Existing inventory item: Milk (2 L)
    milk_inv = client.post(
        inv_base,
        json={"name": "Milk", "category": "Dairy", "quantity": "2", "unit": "L", "minimum_stock": "1"},
        headers=h1,
    ).json()

    # Pending shopping item cannot be moved (409)
    milk_shop = client.post(
        shop_base,
        json={"name": "Milk", "category": "Dairy", "quantity": "1.5", "unit": "L"},
        headers=h1,
    ).json()
    assert (
        client.post(
            f"{shop_base}/{milk_shop['id']}/move-to-inventory",
            json={"action": "increase", "inventory_item_id": milk_inv["id"]},
            headers=h1,
        ).status_code
        == 409
    )

    # Mark purchased
    assert client.patch(f"{shop_base}/{milk_shop['id']}", json={"is_purchased": True}, headers=h1).status_code == 200

    # Household isolation
    assert (
        client.post(
            f"{shop_base}/{milk_shop['id']}/move-to-inventory",
            json={"action": "increase", "inventory_item_id": milk_inv["id"]},
            headers=h2,
        ).status_code
        == 403
    )

    # Unit mismatch -> 409 and must NOT mark item restocked or alter inventory
    mismatch = client.post(
        f"{shop_base}/{milk_shop['id']}/move-to-inventory",
        json={"action": "increase", "inventory_item_id": milk_inv["id"], "unit": "ml"},
        headers=h1,
    )
    assert mismatch.status_code == 409
    assert "unit mismatch" in mismatch.json()["detail"].lower()
    assert Decimal(client.get(f"{inv_base}/{milk_inv['id']}", headers=h1).json()["quantity"]) == Decimal("2")

    # Concurrent restock requests -> strictly one 200 and one 409, quantity incremented ONCE
    def _restock():
        return client.post(
            f"{shop_base}/{milk_shop['id']}/move-to-inventory",
            json={"action": "increase", "inventory_item_id": milk_inv["id"]},
            headers=h1,
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(_restock)
        f2 = pool.submit(_restock)
        r1, r2 = f1.result(), f2.result()

    assert sorted([r1.status_code, r2.status_code]) == [200, 409]
    assert Decimal(client.get(f"{inv_base}/{milk_inv['id']}", headers=h1).json()["quantity"]) == Decimal("3.5")

    # Repeat restock after completion -> 409
    assert _restock().status_code == 409

    # Create-new-item restock flow
    oats_shop = client.post(
        shop_base,
        json={"name": "Rolled Oats", "category": "Grains", "quantity": "1", "unit": "kg"},
        headers=h1,
    ).json()
    client.patch(f"{shop_base}/{oats_shop['id']}", json={"is_purchased": True}, headers=h1)
    created_resp = client.post(
        f"{shop_base}/{oats_shop['id']}/move-to-inventory",
        json={"action": "create", "minimum_stock": "0.5"},
        headers=h1,
    )
    assert created_resp.status_code == 200, created_resp.text
    body = created_resp.json()
    assert body["inventory_item"]["name"] == "Rolled Oats"
    assert Decimal(body["inventory_item"]["quantity"]) == Decimal("1")
    assert body["shopping_item"]["restocked_at"] is not None
    assert body["shopping_item"]["restocked_inventory_item_id"] == body["inventory_item"]["id"]


def test_migration_0010_upgrade_and_downgrade(tmp_path: Path, monkeypatch) -> None:
    db_path = tmp_path / "m0010_test.db"
    db_url = f"sqlite:///{db_path}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    get_settings.cache_clear()
    reset_db_state()
    cfg = Config(str(BACKEND_ROOT / "alembic.ini"))

    try:
        command.upgrade(cfg, "0009_auth_sessions_and_invites")
        command.upgrade(cfg, "head")
        engine = create_engine(db_url)
        with engine.connect() as conn:
            cols = {
                row[1]
                for row in conn.execute(text("PRAGMA table_info(shopping_list_items)")).all()
            }
            assert "restocked_at" in cols
            assert "restocked_inventory_item_id" in cols
        engine.dispose()

        command.downgrade(cfg, "0009_auth_sessions_and_invites")
        engine = create_engine(db_url)
        with engine.connect() as conn:
            cols = {
                row[1]
                for row in conn.execute(text("PRAGMA table_info(shopping_list_items)")).all()
            }
            assert "restocked_at" not in cols
            assert "restocked_inventory_item_id" not in cols
        engine.dispose()
    finally:
        reset_db_state()
        get_settings.cache_clear()
