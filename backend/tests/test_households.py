from decimal import Decimal
import uuid

from fastapi.testclient import TestClient
import pytest
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session

from app.db.session import get_db, get_session_factory
from app.main import create_app
from app.models import Household, HouseholdMember, InventoryItem, User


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


def _create_household(client: TestClient, headers: dict[str, str], name: str = "Main Kitchen") -> dict:
    resp = client.post("/api/v1/households", json={"name": name}, headers=headers)
    assert resp.status_code == 201, resp.text
    return resp.json()


def _invite_and_accept(
    client: TestClient,
    hid: str,
    owner_headers: dict[str, str],
    member_email: str,
    member_headers: dict[str, str],
) -> dict:
    inv = client.post(
        f"/api/v1/households/{hid}/invitations",
        json={"email": member_email},
        headers=owner_headers,
    )
    assert inv.status_code == 201, inv.text
    acc = client.post(
        f"/api/v1/households/invitations/{inv.json()['dev_invitation_token']}/accept",
        headers=member_headers,
    )
    assert acc.status_code == 200, acc.text
    return acc.json()


def test_update_and_delete_household_owner_only(client: TestClient) -> None:
    _, owner_headers = _register_and_login(client, "owner@example.com", "Owner")
    member, member_headers = _register_and_login(client, "member@example.com", "Member")
    _, outsider_headers = _register_and_login(client, "outsider@example.com", "Outsider")

    household = _create_household(client, owner_headers, "Old Kitchen")
    hid = household["id"]

    # Add member via consent-based invitation flow
    _invite_and_accept(client, hid, owner_headers, member["email"], member_headers)

    # Blank name rejected
    assert (
        client.patch(f"/api/v1/households/{hid}", json={"name": "  "}, headers=owner_headers).status_code
        == 422
    )

    # Member and outsider cannot update or delete
    assert (
        client.patch(f"/api/v1/households/{hid}", json={"name": "Hacked"}, headers=member_headers).status_code
        == 403
    )
    assert (
        client.patch(f"/api/v1/households/{hid}", json={"name": "Hacked"}, headers=outsider_headers).status_code
        == 403
    )
    assert client.delete(f"/api/v1/households/{hid}", headers=member_headers).status_code == 403
    assert client.delete(f"/api/v1/households/{hid}", headers=outsider_headers).status_code == 403

    # Owner updates name (also verify /households alias sees updated name)
    updated = client.patch(
        f"/api/v1/households/{hid}",
        json={"name": "  New Kitchen  "},
        headers=owner_headers,
    )
    assert updated.status_code == 200
    assert updated.json()["name"] == "New Kitchen"
    assert updated.json()["role"] == "OWNER"
    assert client.get(f"/households/{hid}", headers=member_headers).json()["name"] == "New Kitchen"

    # Seed an inventory item to confirm cascade delete preserves users
    with get_session_factory()() as db:
        db.add(
            InventoryItem(
                household_id=uuid.UUID(hid),
                name="Rice",
                category="Grains",
                quantity=Decimal("1"),
                unit="kg",
                minimum_stock=Decimal("0"),
            )
        )
        db.commit()

    # Owner deletes household
    deleted = client.delete(f"/api/v1/households/{hid}", headers=owner_headers)
    assert deleted.status_code == 204
    assert client.get(f"/api/v1/households/{hid}", headers=owner_headers).status_code == 403

    with get_session_factory()() as db:
        assert db.get(Household, uuid.UUID(hid)) is None
        assert db.query(HouseholdMember).filter_by(household_id=uuid.UUID(hid)).count() == 0
        assert db.query(InventoryItem).filter_by(household_id=uuid.UUID(hid)).count() == 0
        assert db.query(User).count() == 3


def test_add_list_members_and_isolation(client: TestClient) -> None:
    owner, owner_headers = _register_and_login(client, "owner@example.com", "Owner")
    member, member_headers = _register_and_login(client, "member@example.com", "Member")
    _, outsider_headers = _register_and_login(client, "outsider@example.com", "Outsider")

    h1 = _create_household(client, owner_headers, "Household One")
    h2 = _create_household(client, outsider_headers, "Household Two")

    # Unauthenticated
    assert client.post(f"/api/v1/households/{h1['id']}/members", json={"email": member["email"]}).status_code == 401
    assert client.get(f"/api/v1/households/{h1['id']}/members").status_code == 401

    # Direct member addition is deprecated (410 Gone) to prevent user enumeration & unconsented joins
    deprecated = client.post(
        f"/api/v1/households/{h1['id']}/members",
        json={"email": "nobody@example.com"},
        headers=owner_headers,
    )
    assert deprecated.status_code == 410

    # Inviting owner as duplicate -> 409
    dup_owner = client.post(
        f"/api/v1/households/{h1['id']}/invitations",
        json={"email": owner["email"].upper()},
        headers=owner_headers,
    )
    assert dup_owner.status_code == 409

    # Owner invites member (case-insensitive email) and member explicitly accepts
    inv_resp = client.post(
        f"/api/v1/households/{h1['id']}/invitations",
        json={"email": "  MEMBER@Example.com  "},
        headers=owner_headers,
    )
    assert inv_resp.status_code == 201
    assert inv_resp.json()["email"] == "member@example.com"
    assert inv_resp.json()["status"] == "PENDING"

    acc_resp = client.post(
        f"/api/v1/households/invitations/{inv_resp.json()['dev_invitation_token']}/accept",
        headers=member_headers,
    )
    assert acc_resp.status_code == 200
    assert acc_resp.json()["role"] == "MEMBER"

    # Inviting existing member -> 409
    dup_member = client.post(
        f"/api/v1/households/{h1['id']}/invitations",
        json={"email": member["email"]},
        headers=owner_headers,
    )
    assert dup_member.status_code == 409

    # Member cannot invite other members -> 403
    assert (
        client.post(
            f"/api/v1/households/{h1['id']}/invitations",
            json={"email": "outsider@example.com"},
            headers=member_headers,
        ).status_code
        == 403
    )

    # Both owner and member can list members; password_hash never exposed
    members_resp = client.get(f"/api/v1/households/{h1['id']}/members", headers=member_headers)
    assert members_resp.status_code == 200
    members = members_resp.json()
    assert len(members) == 2
    assert members[0]["role"] == "OWNER"
    assert members[0]["user_id"] == owner["id"]
    assert members[1]["role"] == "MEMBER"
    assert members[1]["user_id"] == member["id"]
    assert all("password_hash" not in m for m in members)

    # Cross-household isolation
    assert client.get(f"/api/v1/households/{h1['id']}/members", headers=outsider_headers).status_code == 403
    assert client.get(f"/api/v1/households/{h2['id']}/members", headers=owner_headers).status_code == 403
    assert (
        client.get(f"/households/{h1['id']}/members", headers=owner_headers).status_code == 200
    )


def test_remove_household_member_rules(client: TestClient) -> None:
    owner, owner_headers = _register_and_login(client, "owner@example.com", "Owner")
    member1, member1_headers = _register_and_login(client, "m1@example.com", "Member 1")
    member2, _ = _register_and_login(client, "m2@example.com", "Member 2")
    _, outsider_headers = _register_and_login(client, "outsider@example.com", "Outsider")

    hid = _create_household(client, owner_headers)["id"]
    for member_obj, m_headers in ((member1, member1_headers), (member2, _register_and_login(client, "m2b@example.com", "Member 2b")[1])):
        if member_obj is member2:
            continue
        _invite_and_accept(client, hid, owner_headers, member_obj["email"], m_headers)
    # Add member2 via DB since we don't have member2's token above
    with get_session_factory()() as db:
        db.add(HouseholdMember(household_id=uuid.UUID(hid), user_id=uuid.UUID(member2["id"]), role="MEMBER"))
        db.commit()

    # Owner cannot remove self -> 409
    assert (
        client.delete(
            f"/api/v1/households/{hid}/members/{owner['id']}",
            headers=owner_headers,
        ).status_code
        == 409
    )

    # Member cannot remove another member -> 403
    assert (
        client.delete(
            f"/api/v1/households/{hid}/members/{member2['id']}",
            headers=member1_headers,
        ).status_code
        == 403
    )

    # Outsider cannot remove member -> 403
    assert (
        client.delete(
            f"/api/v1/households/{hid}/members/{member1['id']}",
            headers=outsider_headers,
        ).status_code
        == 403
    )

    # Removing nonexistent member -> 404
    assert (
        client.delete(
            f"/api/v1/households/{hid}/members/{uuid.uuid4()}",
            headers=owner_headers,
        ).status_code
        == 404
    )

    # Owner removes member1 -> 204, member1 loses access
    removed = client.delete(
        f"/api/v1/households/{hid}/members/{member1['id']}",
        headers=owner_headers,
    )
    assert removed.status_code == 204
    assert client.get(f"/api/v1/households/{hid}", headers=member1_headers).status_code == 403
    remaining = client.get(f"/api/v1/households/{hid}/members", headers=owner_headers).json()
    assert {m["user_id"] for m in remaining} == {owner["id"], member2["id"]}


def test_role_updates_and_ownership_transfer(client: TestClient) -> None:
    owner, owner_headers = _register_and_login(client, "owner@example.com", "Owner")
    member, member_headers = _register_and_login(client, "member@example.com", "Member")
    outsider, outsider_headers = _register_and_login(client, "outsider@example.com", "Outsider")

    hid = _create_household(client, owner_headers)["id"]
    _invite_and_accept(client, hid, owner_headers, member["email"], member_headers)

    # Member cannot change roles or transfer ownership
    assert (
        client.patch(
            f"/api/v1/households/{hid}/members/{member['id']}/role",
            json={"role": "OWNER"},
            headers=member_headers,
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"/api/v1/households/{hid}/transfer-ownership",
            json={"user_id": member["id"]},
            headers=member_headers,
        ).status_code
        == 403
    )

    # Invalid role -> 422
    assert (
        client.patch(
            f"/api/v1/households/{hid}/members/{member['id']}/role",
            json={"role": "ADMIN"},
            headers=owner_headers,
        ).status_code
        == 422
    )

    # Owner cannot change own role through role endpoint -> 409
    assert (
        client.patch(
            f"/api/v1/households/{hid}/members/{owner['id']}/role",
            json={"role": "MEMBER"},
            headers=owner_headers,
        ).status_code
        == 409
    )

    # Owner cannot promote to OWNER through ordinary role update -> 409
    assert (
        client.patch(
            f"/api/v1/households/{hid}/members/{member['id']}/role",
            json={"role": "OWNER"},
            headers=owner_headers,
        ).status_code
        == 409
    )

    # Setting MEMBER -> MEMBER succeeds idempotently
    same_role = client.patch(
        f"/api/v1/households/{hid}/members/{member['id']}/role",
        json={"role": "MEMBER"},
        headers=owner_headers,
    )
    assert same_role.status_code == 200
    assert same_role.json()["role"] == "MEMBER"

    # Nonexistent member role update -> 404
    assert (
        client.patch(
            f"/api/v1/households/{hid}/members/{outsider['id']}/role",
            json={"role": "MEMBER"},
            headers=owner_headers,
        ).status_code
        == 404
    )

    # Transfer ownership to self -> 409
    assert (
        client.post(
            f"/api/v1/households/{hid}/transfer-ownership",
            json={"user_id": owner["id"]},
            headers=owner_headers,
        ).status_code
        == 409
    )

    # Transfer ownership to non-member -> 404
    assert (
        client.post(
            f"/api/v1/households/{hid}/transfer-ownership",
            json={"user_id": outsider["id"]},
            headers=owner_headers,
        ).status_code
        == 404
    )

    # Transfer ownership to member -> 200; roles swap atomically
    transferred = client.post(
        f"/api/v1/households/{hid}/transfer-ownership",
        json={"user_id": member["id"]},
        headers=owner_headers,
    )
    assert transferred.status_code == 200
    assert transferred.json()["user_id"] == member["id"]
    assert transferred.json()["role"] == "OWNER"

    # Former owner is now MEMBER and cannot perform owner actions
    assert client.get(f"/api/v1/households/{hid}", headers=owner_headers).json()["role"] == "MEMBER"
    assert client.get(f"/api/v1/households/{hid}", headers=member_headers).json()["role"] == "OWNER"
    assert client.delete(f"/api/v1/households/{hid}", headers=owner_headers).status_code == 403
    assert client.get(f"/api/v1/households/{hid}/members", headers=outsider_headers).status_code == 403


def test_invitation_commit_integrity_error_rolls_back_to_409(test_env: str) -> None:
    app = create_app()
    with TestClient(app) as client:
        _, owner_headers = _register_and_login(client, "owner@example.com", "Owner")
        target, _ = _register_and_login(client, "target@example.com", "Target")
        hid = _create_household(client, owner_headers)["id"]

        # Simulate a concurrent insert IntegrityError during commit
        with get_session_factory()() as db:
            rolled_back = False
            original_commit = db.commit
            original_rollback = db.rollback

            def failing_commit() -> None:
                raise IntegrityError("INSERT", {}, Exception("UNIQUE constraint failed"))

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
                    f"/api/v1/households/{hid}/invitations",
                    json={"email": target["email"]},
                    headers=owner_headers,
                )
            finally:
                app.dependency_overrides.clear()
                db.commit = original_commit  # type: ignore[method-assign]
                db.rollback = original_rollback  # type: ignore[method-assign]

        assert resp.status_code == 409
        assert rolled_back is True
        members = client.get(f"/api/v1/households/{hid}/members", headers=owner_headers).json()
        assert len(members) == 1


def test_ownership_transfer_rolls_back_on_db_error(test_env: str) -> None:
    app = create_app()
    with TestClient(app, raise_server_exceptions=False) as client:
        owner, owner_headers = _register_and_login(client, "owner@example.com", "Owner")
        member, member_headers = _register_and_login(client, "member@example.com", "Member")
        hid = _create_household(client, owner_headers)["id"]
        _invite_and_accept(client, hid, owner_headers, member["email"], member_headers)

        with get_session_factory()() as db:
            rolled_back = False
            original_commit = db.commit
            original_rollback = db.rollback

            def failing_commit() -> None:
                raise OperationalError("UPDATE", {}, Exception("db write failure"))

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
                    f"/api/v1/households/{hid}/transfer-ownership",
                    json={"user_id": member["id"]},
                    headers=owner_headers,
                )
            finally:
                app.dependency_overrides.clear()
                db.commit = original_commit  # type: ignore[method-assign]
                db.rollback = original_rollback  # type: ignore[method-assign]

        assert resp.status_code == 500
        assert rolled_back is True

        # Roles must remain unchanged after rollback
        members = {
            m["user_id"]: m["role"]
            for m in client.get(f"/api/v1/households/{hid}/members", headers=owner_headers).json()
        }
        assert members[owner["id"]] == "OWNER"
        assert members[member["id"]] == "MEMBER"
