from datetime import date, timedelta
from pathlib import Path

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, inspect

from app.core.config import get_settings
from app.db.session import reset_db_state
from app.schemas.inventory import ExpiryStatus, compute_expiry_status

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


def _add_item(
    client: TestClient,
    hid: str,
    headers: dict[str, str],
    name: str,
    expiry_date: str | None = None,
    category: str = "Dairy",
) -> dict:
    payload: dict = {
        "name": name,
        "category": category,
        "quantity": "1",
        "unit": "pcs",
        "minimum_stock": "0",
    }
    if expiry_date is not None:
        payload["expiry_date"] = expiry_date
    resp = client.post(f"/api/v1/households/{hid}/inventory", json=payload, headers=headers)
    assert resp.status_code == 201, resp.text
    return resp.json()


def test_compute_expiry_status_boundaries() -> None:
    assert compute_expiry_status(None, FIXED_TODAY) == ExpiryStatus.NO_EXPIRY
    assert compute_expiry_status(FIXED_TODAY - timedelta(days=1), FIXED_TODAY) == ExpiryStatus.EXPIRED
    assert compute_expiry_status(FIXED_TODAY, FIXED_TODAY) == ExpiryStatus.EXPIRING_TODAY
    assert compute_expiry_status(FIXED_TODAY + timedelta(days=1), FIXED_TODAY) == ExpiryStatus.EXPIRING_SOON
    assert compute_expiry_status(FIXED_TODAY + timedelta(days=3), FIXED_TODAY) == ExpiryStatus.EXPIRING_SOON
    assert compute_expiry_status(FIXED_TODAY + timedelta(days=7), FIXED_TODAY) == ExpiryStatus.EXPIRING_SOON
    assert compute_expiry_status(FIXED_TODAY + timedelta(days=8), FIXED_TODAY) == ExpiryStatus.SAFE


def test_expiry_date_validation_and_clearing(client: TestClient, monkeypatch) -> None:
    monkeypatch.setattr("app.api.routes.inventory.get_server_today", lambda: FIXED_TODAY)
    headers = _register_and_login(client, "owner@example.com", "Owner")
    hid = _create_household(client, headers)

    # Invalid calendar date rejected
    bad = client.post(
        f"/api/v1/households/{hid}/inventory",
        json={
            "name": "Bad Milk",
            "category": "Dairy",
            "quantity": "1",
            "unit": "L",
            "minimum_stock": "0",
            "expiry_date": "2026-02-30",
        },
        headers=headers,
    )
    assert bad.status_code == 422

    # Timestamp string rejected (must be date, not datetime)
    ts = client.post(
        f"/api/v1/households/{hid}/inventory",
        json={
            "name": "TS Milk",
            "category": "Dairy",
            "quantity": "1",
            "unit": "L",
            "minimum_stock": "0",
            "expiry_date": "2026-12-30T10:00:00Z",
        },
        headers=headers,
    )
    assert ts.status_code == 422

    # Create without expiry date
    item = _add_item(client, hid, headers, name="Rice", category="Grains")
    assert item["expiry_date"] is None
    assert item["expiry_status"] == "NO_EXPIRY"

    # Update to add expiry date
    exp = (FIXED_TODAY + timedelta(days=3)).isoformat()
    updated = client.patch(
        f"/api/v1/households/{hid}/inventory/{item['id']}",
        json={"expiry_date": exp},
        headers=headers,
    )
    assert updated.status_code == 200
    assert updated.json()["expiry_date"] == exp
    assert updated.json()["expiry_status"] == "EXPIRING_SOON"

    # Update to clear expiry date back to null
    cleared = client.patch(
        f"/api/v1/households/{hid}/inventory/{item['id']}",
        json={"expiry_date": None},
        headers=headers,
    )
    assert cleared.status_code == 200
    assert cleared.json()["expiry_date"] is None
    assert cleared.json()["expiry_status"] == "NO_EXPIRY"


def test_expiry_filters_sorting_and_summary_boundaries(client: TestClient, monkeypatch) -> None:
    monkeypatch.setattr("app.api.routes.inventory.get_server_today", lambda: FIXED_TODAY)
    h1_headers = _register_and_login(client, "u1@example.com", "User 1")
    h2_headers = _register_and_login(client, "u2@example.com", "User 2")
    hid1 = _create_household(client, h1_headers, "H1")
    hid2 = _create_household(client, h2_headers, "H2")

    # Populate every exact boundary
    _add_item(client, hid1, h1_headers, "Expired Item", (FIXED_TODAY - timedelta(days=1)).isoformat())
    _add_item(client, hid1, h1_headers, "Today Item", FIXED_TODAY.isoformat())
    _add_item(client, hid1, h1_headers, "Day 3 Item", (FIXED_TODAY + timedelta(days=3)).isoformat())
    _add_item(client, hid1, h1_headers, "Day 7 Item", (FIXED_TODAY + timedelta(days=7)).isoformat())
    _add_item(client, hid1, h1_headers, "Day 8 Item", (FIXED_TODAY + timedelta(days=8)).isoformat())
    _add_item(client, hid1, h1_headers, "Day 30 Item", (FIXED_TODAY + timedelta(days=30)).isoformat())
    _add_item(client, hid1, h1_headers, "Day 31 Item", (FIXED_TODAY + timedelta(days=31)).isoformat())
    _add_item(client, hid1, h1_headers, "No Expiry Item", None, category="Spices")

    # Household 2 item (must not leak)
    _add_item(client, hid2, h2_headers, "Other Expired", (FIXED_TODAY - timedelta(days=5)).isoformat())

    base = f"/api/v1/households/{hid1}/inventory"

    # Mutually exclusive expiry_status filters
    def names_for(status_value: str) -> set[str]:
        resp = client.get(base, params={"expiry_status": status_value}, headers=h1_headers)
        assert resp.status_code == 200
        return {item["name"] for item in resp.json()["items"]}

    assert names_for("EXPIRED") == {"Expired Item"}
    assert names_for("EXPIRING_TODAY") == {"Today Item"}
    assert names_for("EXPIRING_SOON") == {"Day 3 Item", "Day 7 Item"}
    assert names_for("SAFE") == {"Day 8 Item", "Day 30 Item", "Day 31 Item"}
    assert names_for("NO_EXPIRY") == {"No Expiry Item"}

    # Invalid filter rejected
    assert client.get(base, params={"expiry_status": "BOGUS"}, headers=h1_headers).status_code == 422

    # Sorting by expiry_date asc keeps NULL last
    asc = client.get(
        base,
        params={"sort_by": "expiry_date", "sort_order": "asc"},
        headers=h1_headers,
    )
    assert asc.status_code == 200
    asc_names = [i["name"] for i in asc.json()["items"]]
    assert asc_names == [
        "Expired Item",
        "Today Item",
        "Day 3 Item",
        "Day 7 Item",
        "Day 8 Item",
        "Day 30 Item",
        "Day 31 Item",
        "No Expiry Item",
    ]

    # Sorting by expiry_date desc also keeps NULL last
    desc = client.get(
        base,
        params={"sort_by": "expiry_date", "sort_order": "desc"},
        headers=h1_headers,
    )
    assert desc.status_code == 200
    desc_names = [i["name"] for i in desc.json()["items"]]
    assert desc_names[-1] == "No Expiry Item"
    assert desc_names[0] == "Day 31 Item"

    # Expiry summary endpoint
    summary_resp = client.get(f"{base}/expiry-summary", headers=h1_headers)
    assert summary_resp.status_code == 200
    summary = summary_resp.json()
    assert summary["as_of_date"] == FIXED_TODAY.isoformat()
    assert summary["timezone"] == "UTC"
    assert summary["total_with_expiry"] == 7
    assert summary["expired_count"] == 1
    assert summary["expiring_today_count"] == 1
    assert summary["expiring_within_3_days_count"] == 2  # Today + Day 3
    assert summary["expiring_within_7_days_count"] == 3  # Today + Day 3 + Day 7
    assert summary["expiring_within_30_days_count"] == 5  # Today + Day 3 + Day 7 + Day 8 + Day 30
    assert summary["no_expiry_count"] == 1
    assert [i["name"] for i in summary["upcoming_items"]] == [
        "Today Item",
        "Day 3 Item",
        "Day 7 Item",
        "Day 8 Item",
        "Day 30 Item",
    ]

    # Auth and cross-household isolation on expiry-summary
    assert client.get(f"{base}/expiry-summary").status_code == 401
    assert client.get(f"{base}/expiry-summary", headers=h2_headers).status_code == 403


def test_expiry_migration_upgrade_downgrade_preserves_existing_rows(
    tmp_path: Path,
    monkeypatch,
) -> None:
    db_path = tmp_path / "expiry_migration.db"
    db_url = f"sqlite:///{db_path}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    get_settings.cache_clear()
    reset_db_state()
    cfg = Config(str(BACKEND_ROOT / "alembic.ini"))

    try:
        # Migrate to 0001 and insert an existing inventory row before 0002
        command.upgrade(cfg, "0001_initial_schema")
        engine = create_engine(db_url)
        with engine.begin() as conn:
            conn.exec_driver_sql(
                "INSERT INTO households (id, name) VALUES ('11111111111111111111111111111111', 'Home')"
            )
            conn.exec_driver_sql(
                "INSERT INTO inventory_items (id, household_id, name, category, quantity, unit, minimum_stock) "
                "VALUES ('22222222222222222222222222222222', '11111111111111111111111111111111', 'Rice', 'Grains', 2, 'kg', 1)"
            )
        engine.dispose()

        # Upgrade to head (0002) and verify column, index, and preserved row
        command.upgrade(cfg, "head")
        engine = create_engine(db_url)
        inspector = inspect(engine)
        cols = {col["name"] for col in inspector.get_columns("inventory_items")}
        assert "expiry_date" in cols
        indexes = {idx["name"] for idx in inspector.get_indexes("inventory_items")}
        assert "ix_inventory_items_household_expiry_date" in indexes
        with engine.connect() as conn:
            row = conn.exec_driver_sql("SELECT name, expiry_date FROM inventory_items").one()
            assert row[0] == "Rice"
            assert row[1] is None
        engine.dispose()

        # Downgrade back to 0001 and verify data preserved without expiry_date
        command.downgrade(cfg, "0001_initial_schema")
        engine = create_engine(db_url)
        inspector = inspect(engine)
        cols = {col["name"] for col in inspector.get_columns("inventory_items")}
        assert "expiry_date" not in cols
        with engine.connect() as conn:
            row = conn.exec_driver_sql("SELECT name FROM inventory_items").one()
            assert row[0] == "Rice"
        engine.dispose()
    finally:
        reset_db_state()
        get_settings.cache_clear()
