from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
import uuid

from fastapi.testclient import TestClient
import pytest

from app.main import create_app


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


def _add_item(
    client: TestClient,
    hid: str,
    headers: dict[str, str],
    name: str,
    category: str = "Grains",
    quantity: str = "2",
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


def test_inventory_crud_owner_and_member(client: TestClient) -> None:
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

    # Owner creates item with decimal quantity
    created = _add_item(
        client,
        hid,
        owner_headers,
        name="  Basmati Rice  ",
        category="Grains",
        quantity="2.500",
        unit="kg",
        minimum_stock="1.000",
    )
    item_id = created["id"]
    assert created["household_id"] == hid
    assert created["name"] == "Basmati Rice"
    assert Decimal(created["quantity"]) == Decimal("2.500")
    assert Decimal(created["minimum_stock"]) == Decimal("1.000")
    assert created["stock_status"] == "IN_STOCK"

    # Member can read and partially update item
    fetched = client.get(f"/api/v1/households/{hid}/inventory/{item_id}", headers=member_headers)
    assert fetched.status_code == 200
    assert fetched.json()["name"] == "Basmati Rice"

    updated = client.patch(
        f"/api/v1/households/{hid}/inventory/{item_id}",
        json={"quantity": "1.000"},
        headers=member_headers,
    )
    assert updated.status_code == 200
    assert updated.json()["name"] == "Basmati Rice"
    assert updated.json()["category"] == "Grains"
    assert Decimal(updated.json()["quantity"]) == Decimal("1.000")
    assert updated.json()["stock_status"] == "LOW_STOCK"

    # Explicit null rejected on partial update
    null_update = client.patch(
        f"/api/v1/households/{hid}/inventory/{item_id}",
        json={"name": None},
        headers=member_headers,
    )
    assert null_update.status_code == 422

    # Member can delete item
    deleted = client.delete(f"/api/v1/households/{hid}/inventory/{item_id}", headers=member_headers)
    assert deleted.status_code == 204
    assert client.get(f"/api/v1/households/{hid}/inventory/{item_id}", headers=owner_headers).status_code == 404


def test_inventory_household_isolation_and_auth(client: TestClient) -> None:
    _, h1_headers = _register_and_login(client, "u1@example.com", "User 1")
    _, h2_headers = _register_and_login(client, "u2@example.com", "User 2")
    hid1 = _create_household(client, h1_headers, "H1")
    hid2 = _create_household(client, h2_headers, "H2")

    item1 = _add_item(client, hid1, h1_headers, name="Olive Oil", category="Oils", quantity="1", unit="L")

    # Unauthenticated blocked everywhere
    base = f"/api/v1/households/{hid1}/inventory"
    assert client.get(base).status_code == 401
    assert client.get(f"{base}/summary").status_code == 401
    assert client.post(base, json={}).status_code == 401
    assert client.get(f"{base}/{item1['id']}").status_code == 401
    assert client.patch(f"{base}/{item1['id']}", json={"quantity": "2"}).status_code == 401
    assert client.patch(f"{base}/{item1['id']}/quantity", json={"delta": "1"}).status_code == 401
    assert client.delete(f"{base}/{item1['id']}").status_code == 401

    # Non-member gets 403 on household 1 endpoints
    assert client.get(base, headers=h2_headers).status_code == 403
    assert client.get(f"{base}/summary", headers=h2_headers).status_code == 403
    assert client.get(f"{base}/{item1['id']}", headers=h2_headers).status_code == 403
    assert client.patch(f"{base}/{item1['id']}", json={"name": "Stolen"}, headers=h2_headers).status_code == 403
    assert client.patch(f"{base}/{item1['id']}/quantity", json={"delta": "-1"}, headers=h2_headers).status_code == 403
    assert client.delete(f"{base}/{item1['id']}", headers=h2_headers).status_code == 403

    # Using item1's ID under household 2 returns 404 (cannot escape household scope)
    h2_base = f"/api/v1/households/{hid2}/inventory"
    assert client.get(f"{h2_base}/{item1['id']}", headers=h2_headers).status_code == 404
    assert client.patch(f"{h2_base}/{item1['id']}", json={"name": "Hack"}, headers=h2_headers).status_code == 404
    assert client.patch(f"{h2_base}/{item1['id']}/quantity", json={"delta": "1"}, headers=h2_headers).status_code == 404
    assert client.delete(f"{h2_base}/{item1['id']}", headers=h2_headers).status_code == 404


@pytest.mark.parametrize(
    "payload",
    [
        {"name": "Milk", "category": "Dairy", "quantity": "-1", "unit": "L", "minimum_stock": "0"},
        {"name": "Milk", "category": "Dairy", "quantity": "1", "unit": "L", "minimum_stock": "-0.1"},
        {"name": "Soap", "category": "Cleaning", "quantity": "1", "unit": "pcs", "minimum_stock": "0"},
        {"name": "Flour", "category": "Grains", "quantity": "1", "unit": "oz", "minimum_stock": "0"},
        {"name": "   ", "category": "Other", "quantity": "1", "unit": "pcs", "minimum_stock": "0"},
    ],
)
def test_inventory_validation_errors(client: TestClient, payload: dict) -> None:
    _, headers = _register_and_login(client, "owner@example.com", "Owner")
    hid = _create_household(client, headers)
    resp = client.post(f"/api/v1/households/{hid}/inventory", json=payload, headers=headers)
    assert resp.status_code == 422


def test_search_filter_sort_and_pagination(client: TestClient) -> None:
    _, headers = _register_and_login(client, "owner@example.com", "Owner")
    hid = _create_household(client, headers)

    _add_item(client, hid, headers, name="Brown Rice", category="Grains", quantity="5", unit="kg", minimum_stock="2")
    _add_item(client, hid, headers, name="White Rice", category="Grains", quantity="1", unit="kg", minimum_stock="2")
    _add_item(client, hid, headers, name="Whole Milk", category="Dairy", quantity="0", unit="L", minimum_stock="1")
    _add_item(client, hid, headers, name="Black Pepper", category="Spices", quantity="100", unit="g", minimum_stock="50")
    _add_item(client, hid, headers, name="50% Dark Choc", category="Snacks", quantity="2", unit="packets", minimum_stock="2")

    base = f"/api/v1/households/{hid}/inventory"

    # Case-insensitive search
    search_resp = client.get(base, params={"search": "rice"}, headers=headers)
    assert search_resp.status_code == 200
    assert {i["name"] for i in search_resp.json()["items"]} == {"Brown Rice", "White Rice"}

    # Wildcard escaping (literal '%')
    pct_resp = client.get(base, params={"search": "50%"}, headers=headers)
    assert pct_resp.status_code == 200
    assert [i["name"] for i in pct_resp.json()["items"]] == ["50% Dark Choc"]

    # Category filter
    dairy = client.get(base, params={"category": "Dairy"}, headers=headers)
    assert dairy.status_code == 200
    assert [i["name"] for i in dairy.json()["items"]] == ["Whole Milk"]

    # low_stock filter (quantity <= minimum_stock includes 0)
    low = client.get(base, params={"low_stock": "true"}, headers=headers)
    assert low.status_code == 200
    assert {i["name"] for i in low.json()["items"]} == {"White Rice", "Whole Milk", "50% Dark Choc"}

    ok = client.get(base, params={"low_stock": "false"}, headers=headers)
    assert ok.status_code == 200
    assert {i["name"] for i in ok.json()["items"]} == {"Brown Rice", "Black Pepper"}

    # Sorting by name asc
    sorted_name = client.get(base, params={"sort_by": "name", "sort_order": "asc"}, headers=headers)
    assert sorted_name.status_code == 200
    names = [i["name"] for i in sorted_name.json()["items"]]
    assert names == sorted(names)

    # Sorting by quantity desc
    sorted_qty = client.get(base, params={"sort_by": "quantity", "sort_order": "desc"}, headers=headers)
    assert sorted_qty.status_code == 200
    qtys = [Decimal(i["quantity"]) for i in sorted_qty.json()["items"]]
    assert qtys == sorted(qtys, reverse=True)

    # Pagination
    p1 = client.get(base, params={"sort_by": "name", "sort_order": "asc", "page": 1, "page_size": 2}, headers=headers)
    p2 = client.get(base, params={"sort_by": "name", "sort_order": "asc", "page": 2, "page_size": 2}, headers=headers)
    p3 = client.get(base, params={"sort_by": "name", "sort_order": "asc", "page": 3, "page_size": 2}, headers=headers)
    p4 = client.get(base, params={"sort_by": "name", "sort_order": "asc", "page": 4, "page_size": 2}, headers=headers)
    assert p1.json()["total"] == 5
    assert p1.json()["total_pages"] == 3
    assert len(p1.json()["items"]) == 2
    assert len(p2.json()["items"]) == 2
    assert len(p3.json()["items"]) == 1
    assert p4.json()["items"] == []

    # Invalid query params
    assert client.get(base, params={"category": "Invalid"}, headers=headers).status_code == 422
    assert client.get(base, params={"sort_by": "price"}, headers=headers).status_code == 422
    assert client.get(base, params={"sort_order": "up"}, headers=headers).status_code == 422
    assert client.get(base, params={"page": 0}, headers=headers).status_code == 422
    assert client.get(base, params={"page_size": 101}, headers=headers).status_code == 422


def test_stock_status_and_quantity_delta_endpoint(client: TestClient) -> None:
    _, headers = _register_and_login(client, "owner@example.com", "Owner")
    hid = _create_household(client, headers)

    # quantity=0, minimum_stock=0 -> OUT_OF_STOCK
    zero_item = _add_item(client, hid, headers, name="Salt", category="Spices", quantity="0", unit="g", minimum_stock="0")
    assert zero_item["stock_status"] == "OUT_OF_STOCK"

    item = _add_item(client, hid, headers, name="Oats", category="Grains", quantity="2.000", unit="kg", minimum_stock="1.500")
    assert item["stock_status"] == "IN_STOCK"

    url = f"/api/v1/households/{hid}/inventory/{item['id']}/quantity"

    # Decimal increment
    inc = client.patch(url, json={"delta": "0.750"}, headers=headers)
    assert inc.status_code == 200
    assert Decimal(inc.json()["quantity"]) == Decimal("2.750")

    # Decrement into LOW_STOCK
    dec = client.patch(url, json={"delta": "-1.250"}, headers=headers)
    assert dec.status_code == 200
    assert Decimal(dec.json()["quantity"]) == Decimal("1.500")
    assert dec.json()["stock_status"] == "LOW_STOCK"

    # Attempting to go below 0 -> 409 and unchanged
    below_zero = client.patch(url, json={"delta": "-2"}, headers=headers)
    assert below_zero.status_code == 409
    current = client.get(f"/api/v1/households/{hid}/inventory/{item['id']}", headers=headers)
    assert Decimal(current.json()["quantity"]) == Decimal("1.500")

    # Exact decrement to 0 -> OUT_OF_STOCK
    to_zero = client.patch(url, json={"delta": "-1.500"}, headers=headers)
    assert to_zero.status_code == 200
    assert Decimal(to_zero.json()["quantity"]) == Decimal("0")
    assert to_zero.json()["stock_status"] == "OUT_OF_STOCK"

    # Missing item -> 404
    assert (
        client.patch(
            f"/api/v1/households/{hid}/inventory/{uuid.uuid4()}/quantity",
            json={"delta": "1"},
            headers=headers,
        ).status_code
        == 404
    )


def test_concurrent_quantity_updates_no_lost_updates(test_env: str) -> None:
    app = create_app()
    with TestClient(app) as client:
        _, headers = _register_and_login(client, "owner@example.com", "Owner")
        hid = _create_household(client, headers)
        item = _add_item(
            client,
            hid,
            headers,
            name="Eggs",
            category="Dairy",
            quantity="10",
            unit="pcs",
            minimum_stock="4",
        )
        url = f"/api/v1/households/{hid}/inventory/{item['id']}/quantity"

    def send_delta(delta: str) -> int:
        with TestClient(app) as thread_client:
            resp = thread_client.patch(url, json={"delta": delta}, headers=headers)
            return resp.status_code

    deltas = ["1"] * 6 + ["-1"] * 4
    with ThreadPoolExecutor(max_workers=5) as pool:
        statuses = list(pool.map(send_delta, deltas))

    assert all(code == 200 for code in statuses), statuses

    with TestClient(app) as client:
        final = client.get(f"/api/v1/households/{hid}/inventory/{item['id']}", headers=headers)
        assert final.status_code == 200
        # 10 + 6 - 4 = 12 (no lost updates)
        assert Decimal(final.json()["quantity"]) == Decimal("12")


def test_inventory_summary_endpoint(client: TestClient) -> None:
    _, h1_headers = _register_and_login(client, "owner1@example.com", "Owner 1")
    _, h2_headers = _register_and_login(client, "owner2@example.com", "Owner 2")
    hid1 = _create_household(client, h1_headers, "H1")
    hid2 = _create_household(client, h2_headers, "H2")

    # Empty summary
    empty = client.get(f"/api/v1/households/{hid1}/inventory/summary", headers=h1_headers)
    assert empty.status_code == 200
    assert empty.json()["total_items"] == 0
    assert empty.json()["in_stock_count"] == 0
    assert empty.json()["low_stock_count"] == 0
    assert empty.json()["out_of_stock_count"] == 0
    assert empty.json()["quantity_by_unit"] == {}
    assert empty.json()["recently_updated"] == []
    assert len(empty.json()["category_counts"]) == 8

    # Populate household 1
    _add_item(client, hid1, h1_headers, name="Rice", category="Grains", quantity="2.5", unit="kg", minimum_stock="1")
    _add_item(client, hid1, h1_headers, name="Flour", category="Grains", quantity="1.0", unit="kg", minimum_stock="1")
    _add_item(client, hid1, h1_headers, name="Milk", category="Dairy", quantity="0", unit="L", minimum_stock="1")
    _add_item(client, hid1, h1_headers, name="Eggs", category="Dairy", quantity="12", unit="pcs", minimum_stock="6")
    _add_item(client, hid1, h1_headers, name="Apples", category="Produce", quantity="3", unit="pcs", minimum_stock="5")
    _add_item(client, hid1, h1_headers, name="Oil", category="Oils", quantity="0.5", unit="L", minimum_stock="0.5")

    # Populate household 2 (must not leak into household 1 summary)
    _add_item(client, hid2, h2_headers, name="Juice", category="Beverages", quantity="5", unit="L", minimum_stock="1")

    summary_resp = client.get(f"/api/v1/households/{hid1}/inventory/summary", headers=h1_headers)
    assert summary_resp.status_code == 200
    summary = summary_resp.json()

    assert summary["total_items"] == 6
    assert summary["in_stock_count"] == 2  # Rice, Eggs
    assert summary["low_stock_count"] == 3  # Flour, Apples, Oil
    assert summary["out_of_stock_count"] == 1  # Milk
    assert (
        summary["in_stock_count"] + summary["low_stock_count"] + summary["out_of_stock_count"]
        == summary["total_items"]
    )

    assert summary["category_counts"]["Grains"] == 2
    assert summary["category_counts"]["Dairy"] == 2
    assert summary["category_counts"]["Produce"] == 1
    assert summary["category_counts"]["Oils"] == 1
    assert summary["category_counts"]["Beverages"] == 0

    # Grouped strictly by unit (never summing across incompatible units)
    qty_by_unit = {u: Decimal(v) for u, v in summary["quantity_by_unit"].items()}
    assert qty_by_unit == {
        "L": Decimal("0.5"),
        "kg": Decimal("3.5"),
        "pcs": Decimal("15"),
    }
    assert len(summary["recently_updated"]) == 5
