from datetime import date, datetime, timedelta, timezone
from pathlib import Path
import uuid

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, inspect
from sqlalchemy.exc import IntegrityError

from app.core.config import get_settings
from app.db.session import get_session_factory, reset_db_state
from app.models import Notification

BACKEND_ROOT = Path(__file__).resolve().parent.parent
FIXED_TODAY = date(2026, 12, 29)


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
    category: str = "Dairy",
    quantity: str = "5",
    unit: str = "pcs",
    minimum_stock: str = "1",
    expiry_date: str | None = None,
) -> dict:
    payload: dict = {
        "name": name,
        "category": category,
        "quantity": quantity,
        "unit": unit,
        "minimum_stock": minimum_stock,
    }
    if expiry_date is not None:
        payload["expiry_date"] = expiry_date
    resp = client.post(f"/api/v1/households/{hid}/inventory", json=payload, headers=headers)
    assert resp.status_code == 201, resp.text
    return resp.json()


def test_expiry_and_stock_alert_generation_boundaries(client: TestClient, monkeypatch) -> None:
    monkeypatch.setattr("app.services.notification_service.get_server_today", lambda: FIXED_TODAY)
    headers = _register_and_login(client, "owner@example.com", "Owner")
    hid = _create_household(client, headers)

    _add_inventory(client, hid, headers, "Expired Milk", quantity="2", minimum_stock="1", expiry_date=(FIXED_TODAY - timedelta(days=1)).isoformat())
    _add_inventory(client, hid, headers, "Today Yogurt", quantity="2", minimum_stock="1", expiry_date=FIXED_TODAY.isoformat())
    _add_inventory(client, hid, headers, "Day3 Cheese", quantity="2", minimum_stock="1", expiry_date=(FIXED_TODAY + timedelta(days=3)).isoformat())
    _add_inventory(client, hid, headers, "Day7 Butter", quantity="2", minimum_stock="1", expiry_date=(FIXED_TODAY + timedelta(days=7)).isoformat())
    _add_inventory(client, hid, headers, "Day8 Safe", quantity="5", minimum_stock="1", expiry_date=(FIXED_TODAY + timedelta(days=8)).isoformat())
    _add_inventory(client, hid, headers, "Low Sugar", category="Spices", quantity="1", minimum_stock="2")
    _add_inventory(client, hid, headers, "Empty Salt", category="Spices", quantity="0", minimum_stock="1")

    base = f"/api/v1/households/{hid}/notifications"

    # First generation creates 6 alerts (4 expiry + 1 low stock + 1 out of stock; Day8 Safe excluded)
    first = client.post(f"{base}/generate", headers=headers)
    assert first.status_code == 200, first.text
    body = first.json()
    assert body["created_count"] == 6
    assert body["skipped_existing_count"] == 0
    assert body["resolved_count"] == 0
    assert body["total_unread"] == 6

    # Second generation is strictly idempotent (zero duplicates!)
    second = client.post(f"{base}/generate", headers=headers)
    assert second.status_code == 200
    assert second.json()["created_count"] == 0
    assert second.json()["skipped_existing_count"] == 6
    assert second.json()["resolved_count"] == 0
    assert second.json()["total_unread"] == 6

    # Verify titles cover every boundary
    all_notes = client.get(base, headers=headers).json()["items"]
    titles = {n["title"] for n in all_notes}
    assert "Expired Milk has expired" in titles
    assert "Today Yogurt expires today" in titles
    assert "Day3 Cheese expires in 3 days" in titles
    assert "Day7 Butter expires in 7 days" in titles
    assert "Low Sugar is running low" in titles
    assert "Empty Salt is out of stock" in titles
    assert not any("Day8 Safe" in t for t in titles)


def test_alert_lifecycle_resolution_and_threshold_progression(client: TestClient, monkeypatch) -> None:
    monkeypatch.setattr("app.services.notification_service.get_server_today", lambda: FIXED_TODAY)
    headers = _register_and_login(client, "owner@example.com", "Owner")
    hid = _create_household(client, headers)

    milk = _add_inventory(
        client,
        hid,
        headers,
        "Milk",
        quantity="1",
        minimum_stock="2",
        expiry_date=(FIXED_TODAY + timedelta(days=6)).isoformat(),
    )
    base = f"/api/v1/households/{hid}/notifications"

    gen1 = client.post(f"{base}/generate", headers=headers).json()
    assert gen1["created_count"] == 2  # LOW_STOCK + 7d expiry

    # Restock milk and advance clock so 6d expiry becomes 3d bucket
    client.patch(f"/api/v1/households/{hid}/inventory/{milk['id']}", json={"quantity": "5"}, headers=headers)
    monkeypatch.setattr(
        "app.services.notification_service.get_server_today",
        lambda: FIXED_TODAY + timedelta(days=3),
    )

    gen2 = client.post(f"{base}/generate", headers=headers).json()
    # Creates new 3d alert; resolves stale unread LOW_STOCK and 7d alerts!
    assert gen2["created_count"] == 1
    assert gen2["resolved_count"] == 2
    assert gen2["total_unread"] == 1

    remaining = client.get(base, headers=headers).json()["items"]
    assert len(remaining) == 1
    assert remaining[0]["title"] == "Milk expires in 3 days"


def test_read_transitions_mark_all_delete_and_item_deletion(client: TestClient, monkeypatch) -> None:
    monkeypatch.setattr("app.services.notification_service.get_server_today", lambda: FIXED_TODAY)
    headers = _register_and_login(client, "owner@example.com", "Owner")
    hid = _create_household(client, headers)

    oil = _add_inventory(client, hid, headers, "Olive Oil", category="Oils", quantity="0", minimum_stock="1")
    eggs = _add_inventory(client, hid, headers, "Eggs", category="Dairy", quantity="1", minimum_stock="6")
    base = f"/api/v1/households/{hid}/notifications"

    client.post(f"{base}/generate", headers=headers)
    items = client.get(base, headers=headers).json()["items"]
    assert len(items) == 2

    # Mark first read (sets read_at), idempotent repeat preserves read_at
    first_id = items[0]["id"]
    marked = client.patch(f"{base}/{first_id}/read", headers=headers)
    assert marked.status_code == 200
    assert marked.json()["is_read"] is True
    first_read_at = marked.json()["read_at"]
    assert first_read_at is not None

    re_marked = client.patch(f"{base}/{first_id}/read", headers=headers)
    assert re_marked.json()["read_at"] == first_read_at

    # Mark all read updates only remaining unread notification
    mark_all = client.patch(f"{base}/read-all", headers=headers)
    assert mark_all.status_code == 200
    assert mark_all.json()["updated_count"] == 1
    assert client.get(f"{base}/summary", headers=headers).json()["unread_count"] == 0

    # Delete inventory item -> notification survives with inventory_item_id=None
    client.delete(f"/api/v1/households/{hid}/inventory/{oil['id']}", headers=headers)
    after_del = client.get(base, headers=headers).json()["items"]
    oil_note = next(n for n in after_del if "Olive Oil" in n["title"])
    assert oil_note["inventory_item_id"] is None

    # Re-generating does not recreate alerts for deleted item
    regen = client.post(f"{base}/generate", headers=headers).json()
    assert regen["created_count"] == 0

    # Delete notification
    del_resp = client.delete(f"{base}/{oil_note['id']}", headers=headers)
    assert del_resp.status_code == 204
    assert client.get(base, headers=headers).json()["total"] == 1
    assert eggs["id"] is not None


def test_notification_summary_filtering_pagination_and_isolation(client: TestClient, monkeypatch) -> None:
    monkeypatch.setattr("app.services.notification_service.get_server_today", lambda: FIXED_TODAY)
    h1_headers = _register_and_login(client, "u1@example.com", "User 1")
    h2_headers = _register_and_login(client, "u2@example.com", "User 2")
    hid1 = _create_household(client, h1_headers, "H1")
    hid2 = _create_household(client, h2_headers, "H2")

    _add_inventory(client, hid1, h1_headers, "Milk", quantity="0", minimum_stock="1", expiry_date=FIXED_TODAY.isoformat())
    _add_inventory(client, hid1, h1_headers, "Flour", category="Grains", quantity="1", minimum_stock="2")
    _add_inventory(client, hid2, h2_headers, "Juice", category="Beverages", quantity="0", minimum_stock="1")

    base1 = f"/api/v1/households/{hid1}/notifications"
    base2 = f"/api/v1/households/{hid2}/notifications"

    # Unauthenticated -> 401
    assert client.get(base1).status_code == 401
    assert client.get(f"{base1}/summary").status_code == 401
    assert client.post(f"{base1}/generate").status_code == 401

    # Generate for both households separately
    client.post(f"{base1}/generate", headers=h1_headers)
    client.post(f"{base2}/generate", headers=h2_headers)

    # Non-member -> 403
    assert client.get(base1, headers=h2_headers).status_code == 403
    assert client.get(f"{base1}/summary", headers=h2_headers).status_code == 403
    assert client.post(f"{base1}/generate", headers=h2_headers).status_code == 403
    assert client.patch(f"{base1}/read-all", headers=h2_headers).status_code == 403

    # Summary checks
    summary = client.get(f"{base1}/summary", headers=h1_headers).json()
    assert summary["total_count"] == 3  # 1 EXPIRY + 1 OUT_OF_STOCK + 1 LOW_STOCK
    assert summary["unread_count"] == 3
    assert summary["counts_by_type"] == {
        "EXPIRY": 1,
        "LOW_STOCK": 1,
        "OUT_OF_STOCK": 1,
        "PREDICTED_DEPLETION": 0,
    }

    # Filter by type and read status + pagination
    expiry_only = client.get(base1, params={"type": "EXPIRY"}, headers=h1_headers).json()
    assert expiry_only["total"] == 1
    first_id = expiry_only["items"][0]["id"]
    client.patch(f"{base1}/{first_id}/read", headers=h1_headers)

    assert client.get(base1, params={"is_read": "true"}, headers=h1_headers).json()["total"] == 1
    assert client.get(base1, params={"is_read": "false"}, headers=h1_headers).json()["total"] == 2
    p1 = client.get(base1, params={"page": 1, "page_size": 2, "sort_order": "asc"}, headers=h1_headers).json()
    assert p1["total"] == 3 and p1["total_pages"] == 2 and len(p1["items"]) == 2

    # Cross-household ID -> 404
    assert client.patch(f"{base2}/{first_id}/read", headers=h2_headers).status_code == 404
    assert client.delete(f"{base2}/{first_id}", headers=h2_headers).status_code == 404


def test_notification_db_constraints(client: TestClient) -> None:
    headers = _register_and_login(client, "owner@example.com", "Owner")
    hid = uuid.UUID(_create_household(client, headers))

    with get_session_factory()() as db:
        db.add(
            Notification(
                household_id=hid,
                type="LOW_STOCK",
                dedup_key="stock:1:low_stock",
                title="Low item",
                message="Running low.",
                is_read=False,
                read_at=None,
            )
        )
        db.commit()

        # Duplicate dedup_key in same household rejected
        with pytest.raises(IntegrityError):
            db.add(
                Notification(
                    household_id=hid,
                    type="LOW_STOCK",
                    dedup_key="stock:1:low_stock",
                    title="Dup",
                    message="Duplicate.",
                    is_read=False,
                    read_at=None,
                )
            )
            db.commit()
        db.rollback()

        # read_at consistency rejected
        with pytest.raises(IntegrityError):
            db.add(
                Notification(
                    household_id=hid,
                    type="EXPIRY",
                    dedup_key="expiry:1:today",
                    title="Today",
                    message="Expires today.",
                    is_read=True,
                    read_at=None,
                )
            )
            db.commit()
        db.rollback()

        with pytest.raises(IntegrityError):
            db.add(
                Notification(
                    household_id=hid,
                    type="EXPIRY",
                    dedup_key="expiry:2:today",
                    title="Today 2",
                    message="Expires today.",
                    is_read=False,
                    read_at=datetime.now(timezone.utc),
                )
            )
            db.commit()
        db.rollback()


def test_notification_migration_upgrade_downgrade(tmp_path: Path, monkeypatch) -> None:
    db_path = tmp_path / "notifications_migration.db"
    db_url = f"sqlite:///{db_path}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    get_settings.cache_clear()
    reset_db_state()
    cfg = Config(str(BACKEND_ROOT / "alembic.ini"))

    try:
        command.upgrade(cfg, "0004_add_consumption_records")
        engine = create_engine(db_url)
        with engine.begin() as conn:
            conn.exec_driver_sql(
                "INSERT INTO households (id, name) VALUES ('11111111111111111111111111111111', 'Home')"
            )
            conn.exec_driver_sql(
                "INSERT INTO inventory_items (id, household_id, name, category, quantity, unit, minimum_stock) "
                "VALUES ('22222222222222222222222222222222', '11111111111111111111111111111111', 'Milk', 'Dairy', 1, 'L', 2)"
            )
        engine.dispose()

        command.upgrade(cfg, "head")
        engine = create_engine(db_url)
        inspector = inspect(engine)
        assert "notifications" in inspector.get_table_names()
        indexes = {idx["name"] for idx in inspector.get_indexes("notifications")}
        assert "ix_notifications_household_id" in indexes
        assert "ix_notifications_inventory_item_id" in indexes
        assert "ix_notifications_household_is_read" in indexes
        assert "ix_notifications_household_type" in indexes
        assert "ix_notifications_household_created_at" in indexes
        with engine.connect() as conn:
            assert conn.exec_driver_sql("SELECT name FROM inventory_items").scalar() == "Milk"
        engine.dispose()

        command.downgrade(cfg, "0004_add_consumption_records")
        engine = create_engine(db_url)
        inspector = inspect(engine)
        assert "notifications" not in inspector.get_table_names()
        with engine.connect() as conn:
            assert conn.exec_driver_sql("SELECT name FROM inventory_items").scalar() == "Milk"
        engine.dispose()
    finally:
        reset_db_state()
        get_settings.cache_clear()
