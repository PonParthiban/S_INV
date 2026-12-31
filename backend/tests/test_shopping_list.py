from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
import uuid

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, inspect
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.session import get_session_factory, reset_db_state
from app.models import ShoppingListItem

BACKEND_ROOT = Path(__file__).resolve().parent.parent


def _register_and_login(
    client: TestClient,
    email: str,
    full_name: str,
    password: str = "Str0ngPass!",
) -> tuple[dict, dict[str, str]]:
    reg = client.post(
        "/auth/register",
        json={"email": email, "full_name": full_name, "password": password},
    )
    assert reg.status_code == 201, reg.text
    login = client.post("/auth/login", json={"email": email, "password": password})
    assert login.status_code == 200, login.text
    return reg.json(), {"Authorization": f"Bearer {login.json()['access_token']}"}


def _create_household(client: TestClient, headers: dict[str, str], name: str = "Kitchen") -> str:
    resp = client.post("/api/v1/households", json={"name": name}, headers=headers)
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


def _add_shopping_item(
    client: TestClient,
    hid: str,
    headers: dict[str, str],
    name: str,
    category: str = "Dairy",
    quantity: str = "1",
    unit: str = "L",
    notes: str | None = None,
) -> dict:
    payload: dict = {"name": name, "category": category, "quantity": quantity, "unit": unit}
    if notes is not None:
        payload["notes"] = notes
    resp = client.post(f"/api/v1/households/{hid}/shopping-list", json=payload, headers=headers)
    assert resp.status_code == 201, resp.text
    return resp.json()


def test_shopping_list_crud_owner_and_member(client: TestClient) -> None:
    _, owner_headers = _register_and_login(client, "owner@example.com", "Owner")
    member, member_headers = _register_and_login(client, "member@example.com", "Member")
    hid = _create_household(client, owner_headers)
    inv_resp = client.post(
        f"/api/v1/households/{hid}/invitations",
        json={"email": member["email"]},
        headers=owner_headers,
    )
    assert inv_resp.status_code == 201, inv_resp.text
    acc_resp = client.post(
        f"/api/v1/households/invitations/{inv_resp.json()['dev_invitation_token']}/accept",
        headers=member_headers,
    )
    assert acc_resp.status_code == 200, acc_resp.text

    created = _add_shopping_item(
        client,
        hid,
        owner_headers,
        name="  Whole Milk  ",
        category="Dairy",
        quantity="2.500",
        unit="L",
        notes="  Organic if available  ",
    )
    item_id = created["id"]
    assert created["name"] == "Whole Milk"
    assert Decimal(created["quantity"]) == Decimal("2.500")
    assert created["is_purchased"] is False
    assert created["purchased_at"] is None
    assert created["notes"] == "Organic if available"

    # Member retrieves & edits
    fetched = client.get(f"/api/v1/households/{hid}/shopping-list/{item_id}", headers=member_headers)
    assert fetched.status_code == 200
    assert fetched.json()["name"] == "Whole Milk"

    updated = client.patch(
        f"/api/v1/households/{hid}/shopping-list/{item_id}",
        json={"quantity": "3", "notes": "   "},
        headers=member_headers,
    )
    assert updated.status_code == 200
    assert Decimal(updated.json()["quantity"]) == Decimal("3")
    assert updated.json()["notes"] is None

    # Member deletes
    deleted = client.delete(f"/api/v1/households/{hid}/shopping-list/{item_id}", headers=member_headers)
    assert deleted.status_code == 204
    assert client.get(f"/api/v1/households/{hid}/shopping-list/{item_id}", headers=owner_headers).status_code == 404


def test_purchase_unpurchase_transitions_and_inventory_unchanged(client: TestClient) -> None:
    _, headers = _register_and_login(client, "owner@example.com", "Owner")
    hid = _create_household(client, headers)

    inv = client.post(
        f"/api/v1/households/{hid}/inventory",
        json={"name": "Eggs", "category": "Dairy", "quantity": "2", "unit": "pcs", "minimum_stock": "6"},
        headers=headers,
    ).json()

    item = _add_shopping_item(client, hid, headers, name="Eggs", category="Dairy", quantity="12", unit="pcs")
    url = f"/api/v1/households/{hid}/shopping-list/{item['id']}"

    # Mark purchased -> purchased_at set
    purchased = client.patch(url, json={"is_purchased": True}, headers=headers)
    assert purchased.status_code == 200
    assert purchased.json()["is_purchased"] is True
    first_purchased_at = purchased.json()["purchased_at"]
    assert first_purchased_at is not None

    # Idempotent re-mark purchased -> preserves purchased_at
    repurchased = client.patch(url, json={"is_purchased": True}, headers=headers)
    assert repurchased.status_code == 200
    assert repurchased.json()["purchased_at"] == first_purchased_at

    # Inventory quantity must NOT change automatically
    inv_after = client.get(f"/api/v1/households/{hid}/inventory/{inv['id']}", headers=headers).json()
    assert Decimal(inv_after["quantity"]) == Decimal("2")

    # Unmark purchased -> purchased_at cleared
    unpurchased = client.patch(url, json={"is_purchased": False}, headers=headers)
    assert unpurchased.status_code == 200
    assert unpurchased.json()["is_purchased"] is False
    assert unpurchased.json()["purchased_at"] is None


def test_purchased_at_db_constraint(client: TestClient) -> None:
    _, headers = _register_and_login(client, "owner@example.com", "Owner")
    hid = uuid.UUID(_create_household(client, headers))

    with get_session_factory()() as db:
        # is_purchased=True with purchased_at=None rejected
        with pytest.raises(IntegrityError):
            db.add(
                ShoppingListItem(
                    household_id=hid,
                    name="Butter",
                    category="Dairy",
                    quantity=Decimal("1"),
                    unit="packets",
                    is_purchased=True,
                    purchased_at=None,
                )
            )
            db.commit()
        db.rollback()

        # is_purchased=False with purchased_at set rejected
        with pytest.raises(IntegrityError):
            db.add(
                ShoppingListItem(
                    household_id=hid,
                    name="Butter",
                    category="Dairy",
                    quantity=Decimal("1"),
                    unit="packets",
                    is_purchased=False,
                    purchased_at=datetime.now(timezone.utc),
                )
            )
            db.commit()
        db.rollback()


def test_duplicate_pending_handling(client: TestClient) -> None:
    _, headers = _register_and_login(client, "owner@example.com", "Owner")
    hid = _create_household(client, headers)

    milk = _add_shopping_item(client, hid, headers, name="Milk")
    # Case-insensitive duplicate rejected while pending
    dup = client.post(
        f"/api/v1/households/{hid}/shopping-list",
        json={"name": "MILK", "category": "Dairy", "quantity": "1", "unit": "L"},
        headers=headers,
    )
    assert dup.status_code == 409

    # Mark first purchased -> allowed to add a new pending Milk entry
    client.patch(
        f"/api/v1/households/{hid}/shopping-list/{milk['id']}",
        json={"is_purchased": True},
        headers=headers,
    )
    second_milk = _add_shopping_item(client, hid, headers, name="milk")
    assert second_milk["id"] != milk["id"]

    # Unpurchasing the first while second is pending -> 409 conflict
    conflict = client.patch(
        f"/api/v1/households/{hid}/shopping-list/{milk['id']}",
        json={"is_purchased": False},
        headers=headers,
    )
    assert conflict.status_code == 409

    # Renaming another pending item to collide -> 409 conflict
    bread = _add_shopping_item(client, hid, headers, name="Bread", category="Grains", unit="packets")
    rename_conflict = client.patch(
        f"/api/v1/households/{hid}/shopping-list/{bread['id']}",
        json={"name": "Milk"},
        headers=headers,
    )
    assert rename_conflict.status_code == 409


def test_shopping_list_isolation_auth_and_validation(client: TestClient) -> None:
    _, h1_headers = _register_and_login(client, "u1@example.com", "User 1")
    _, h2_headers = _register_and_login(client, "u2@example.com", "User 2")
    hid1 = _create_household(client, h1_headers, "H1")
    hid2 = _create_household(client, h2_headers, "H2")

    item1 = _add_shopping_item(client, hid1, h1_headers, name="Oil", category="Oils", unit="L")
    base1 = f"/api/v1/households/{hid1}/shopping-list"
    base2 = f"/api/v1/households/{hid2}/shopping-list"

    # Unauthenticated -> 401
    assert client.get(base1).status_code == 401
    assert client.get(f"{base1}/summary").status_code == 401
    assert client.post(base1, json={}).status_code == 401

    # Non-member -> 403
    assert client.get(base1, headers=h2_headers).status_code == 403
    assert client.get(f"{base1}/summary", headers=h2_headers).status_code == 403
    assert client.get(f"{base1}/{item1['id']}", headers=h2_headers).status_code == 403
    assert client.patch(f"{base1}/{item1['id']}", json={"is_purchased": True}, headers=h2_headers).status_code == 403
    assert client.delete(f"{base1}/{item1['id']}", headers=h2_headers).status_code == 403

    # Cross-household item ID -> 404
    assert client.get(f"{base2}/{item1['id']}", headers=h2_headers).status_code == 404
    assert client.delete(f"{base2}/{item1['id']}", headers=h2_headers).status_code == 404

    # Validation errors -> 422
    for bad_payload in (
        {"name": "Milk", "category": "Dairy", "quantity": "0", "unit": "L"},
        {"name": "Milk", "category": "Dairy", "quantity": "-1", "unit": "L"},
        {"name": "Soap", "category": "Invalid", "quantity": "1", "unit": "pcs"},
        {"name": "Flour", "category": "Grains", "quantity": "1", "unit": "oz"},
        {"name": "   ", "category": "Other", "quantity": "1", "unit": "pcs"},
    ):
        assert client.post(base1, json=bad_payload, headers=h1_headers).status_code == 422

    # Explicit null on non-nullable update field -> 422
    assert (
        client.patch(f"{base1}/{item1['id']}", json={"is_purchased": None}, headers=h1_headers).status_code
        == 422
    )


def test_search_filter_sort_pagination_and_summary(client: TestClient) -> None:
    _, headers = _register_and_login(client, "owner@example.com", "Owner")
    hid = _create_household(client, headers)

    a = _add_shopping_item(client, hid, headers, "Apple Juice", "Beverages", "2", "L")
    _add_shopping_item(client, hid, headers, "Apples", "Produce", "6", "pcs")
    _add_shopping_item(client, hid, headers, "Basmati Rice", "Grains", "5", "kg")
    d = _add_shopping_item(client, hid, headers, "50% Cocoa", "Snacks", "1", "packets")

    base = f"/api/v1/households/{hid}/shopping-list"
    client.patch(f"{base}/{a['id']}", json={"is_purchased": True}, headers=headers)

    # Search + wildcard escape
    assert {i["name"] for i in client.get(base, params={"search": "apple"}, headers=headers).json()["items"]} == {
        "Apple Juice",
        "Apples",
    }
    assert [i["name"] for i in client.get(base, params={"search": "50%"}, headers=headers).json()["items"]] == [
        "50% Cocoa"
    ]

    # Category & purchase filters
    assert [i["name"] for i in client.get(base, params={"category": "Grains"}, headers=headers).json()["items"]] == [
        "Basmati Rice"
    ]
    assert [i["name"] for i in client.get(base, params={"is_purchased": "true"}, headers=headers).json()["items"]] == [
        "Apple Juice"
    ]
    assert len(client.get(base, params={"is_purchased": "false"}, headers=headers).json()["items"]) == 3

    # Sort by name asc + pagination
    p1 = client.get(base, params={"sort_by": "name", "sort_order": "asc", "page": 1, "page_size": 2}, headers=headers).json()
    p2 = client.get(base, params={"sort_by": "name", "sort_order": "asc", "page": 2, "page_size": 2}, headers=headers).json()
    assert p1["total"] == 4 and p1["total_pages"] == 2
    assert [i["name"] for i in p1["items"] + p2["items"]] == [
        d["name"],
        "Apple Juice",
        "Apples",
        "Basmati Rice",
    ]

    # Summary
    summary = client.get(f"{base}/summary", headers=headers).json()
    assert summary["total_items"] == 4
    assert summary["pending_count"] == 3
    assert summary["purchased_count"] == 1
    assert summary["category_counts"]["Beverages"] == 1
    assert summary["category_counts"]["Produce"] == 1
    assert summary["category_counts"]["Grains"] == 1
    assert summary["category_counts"]["Snacks"] == 1
    assert summary["category_counts"]["Dairy"] == 0


def test_shopping_list_migration_upgrade_downgrade(tmp_path: Path, monkeypatch) -> None:
    db_path = tmp_path / "shopping_migration.db"
    db_url = f"sqlite:///{db_path}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    get_settings.cache_clear()
    reset_db_state()
    cfg = Config(str(BACKEND_ROOT / "alembic.ini"))

    try:
        command.upgrade(cfg, "0002_add_expiry_date")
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
        assert "shopping_list_items" in inspector.get_table_names()
        indexes = {idx["name"] for idx in inspector.get_indexes("shopping_list_items")}
        assert "ix_shopping_list_items_household_id" in indexes
        assert "ix_shopping_list_items_household_purchased" in indexes
        assert "ix_shopping_list_items_household_category" in indexes
        assert "ix_shopping_list_items_household_created_at" in indexes
        with engine.connect() as conn:
            assert conn.exec_driver_sql("SELECT name FROM inventory_items").scalar() == "Milk"
        engine.dispose()

        command.downgrade(cfg, "0002_add_expiry_date")
        engine = create_engine(db_url)
        inspector = inspect(engine)
        assert "shopping_list_items" not in inspector.get_table_names()
        with engine.connect() as conn:
            assert conn.exec_driver_sql("SELECT name FROM inventory_items").scalar() == "Milk"
        engine.dispose()
    finally:
        reset_db_state()
        get_settings.cache_clear()
