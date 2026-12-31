from datetime import timedelta
import uuid

from fastapi.testclient import TestClient
import jwt
import pytest

from app.core.config import get_settings
from app.core.security import create_access_token, decode_access_token, hash_password, verify_password
from app.db.session import get_session_factory
from app.models.user import User


def _register_user(
    client: TestClient,
    email: str = "alice@example.com",
    full_name: str = "Alice Pantry",
    password: str = "Str0ngPass!",
) -> dict:
    response = client.post(
        "/auth/register",
        json={"email": email, "full_name": full_name, "password": password},
    )
    assert response.status_code == 201, response.text
    return response.json()


def _login_token(
    client: TestClient,
    email: str = "alice@example.com",
    password: str = "Str0ngPass!",
) -> str:
    response = client.post(
        "/auth/login",
        json={"email": email, "password": password},
    )
    assert response.status_code == 200, response.text
    return response.json()["access_token"]


def _auth_headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_password_hashing_and_verification() -> None:
    hashed = hash_password("MySecret123!")
    assert hashed != "MySecret123!"
    assert hashed.startswith("$argon2")
    assert verify_password("MySecret123!", hashed) is True
    assert verify_password("WrongPassword!", hashed) is False
    assert verify_password("MySecret123!", "not-a-valid-hash") is False


def test_jwt_generation_decoding_and_expiration(test_env: str) -> None:
    user_id = str(uuid.uuid4())
    token = create_access_token(subject=user_id, expires_delta=timedelta(minutes=5))
    payload = decode_access_token(token)
    assert payload["sub"] == user_id
    assert payload["type"] == "access"
    assert "iat" in payload and "exp" in payload

    expired = create_access_token(subject=user_id, expires_delta=timedelta(seconds=-1))
    with pytest.raises(jwt.ExpiredSignatureError):
        decode_access_token(expired)

    wrong_type = jwt.encode(
        {
            "sub": user_id,
            "iat": payload["iat"],
            "exp": payload["exp"],
            "type": "refresh",
        },
        get_settings().secret_key,
        algorithm=get_settings().jwt_algorithm,
    )
    with pytest.raises(jwt.InvalidTokenError):
        decode_access_token(wrong_type)


def test_jwt_requires_secret_key(monkeypatch) -> None:
    monkeypatch.setenv("SECRET_KEY", "")
    get_settings.cache_clear()
    try:
        with pytest.raises(RuntimeError, match="SECRET_KEY"):
            create_access_token(subject=str(uuid.uuid4()))
    finally:
        get_settings.cache_clear()


def test_register_success_and_password_hash_not_exposed(client: TestClient) -> None:
    data = _register_user(client, email="  Alice@Example.COM  ", full_name="  Alice  ")
    assert data["email"] == "alice@example.com"
    assert data["full_name"] == "Alice"
    assert "password" not in data
    assert "password_hash" not in data

    with get_session_factory()() as db:
        user = db.get(User, uuid.UUID(data["id"]))
        assert user is not None
        assert user.password_hash != "Str0ngPass!"
        assert user.password_hash.startswith("$argon2")
        assert verify_password("Str0ngPass!", user.password_hash) is True


def test_register_duplicate_email_case_insensitive(client: TestClient) -> None:
    _register_user(client, email="alice@example.com")
    duplicate = client.post(
        "/auth/register",
        json={"email": "ALICE@example.com", "full_name": "Alice 2", "password": "AnotherPass1!"},
    )
    assert duplicate.status_code == 409


@pytest.mark.parametrize(
    "payload",
    [
        {"email": "not-an-email", "full_name": "Alice", "password": "Str0ngPass!"},
        {"email": "alice@example.com", "full_name": "   ", "password": "Str0ngPass!"},
        {"email": "alice@example.com", "full_name": "Alice", "password": "short"},
    ],
)
def test_register_validation_errors(client: TestClient, payload: dict) -> None:
    response = client.post("/auth/register", json=payload)
    assert response.status_code == 422


def test_login_success_and_invalid_credentials(client: TestClient) -> None:
    _register_user(client, email="bob@example.com", password="CorrectPassword1!")

    ok = client.post(
        "/auth/login",
        json={"email": "BOB@example.com", "password": "CorrectPassword1!"},
    )
    assert ok.status_code == 200
    body = ok.json()
    assert body["token_type"] == "bearer"
    assert body["expires_in"] == 900
    assert isinstance(body["access_token"], str) and len(body["access_token"]) > 20
    assert isinstance(body["csrf_token"], str) and len(body["csrf_token"]) > 20

    wrong_pw = client.post(
        "/auth/login",
        json={"email": "bob@example.com", "password": "WrongPassword!"},
    )
    assert wrong_pw.status_code == 401
    assert wrong_pw.json()["detail"] == "Invalid email or password"

    unknown_user = client.post(
        "/auth/login",
        json={"email": "ghost@example.com", "password": "CorrectPassword1!"},
    )
    assert unknown_user.status_code == 401
    assert unknown_user.json()["detail"] == "Invalid email or password"


@pytest.mark.parametrize("endpoint", ["/auth/me", "/api/v1/users/me"])
def test_protected_profile_endpoints(client: TestClient, endpoint: str) -> None:
    registered = _register_user(client, email="carol@example.com", full_name="Carol")
    token = _login_token(client, email="carol@example.com")

    assert client.get(endpoint).status_code == 401
    assert client.get(endpoint, headers=_auth_headers("invalid.jwt.token")).status_code == 401

    expired = create_access_token(subject=registered["id"], expires_delta=timedelta(seconds=-10))
    assert client.get(endpoint, headers=_auth_headers(expired)).status_code == 401

    missing_user = create_access_token(subject=str(uuid.uuid4()))
    assert client.get(endpoint, headers=_auth_headers(missing_user)).status_code == 401

    ok = client.get(endpoint, headers=_auth_headers(token))
    assert ok.status_code == 200
    profile = ok.json()
    assert profile["id"] == registered["id"]
    assert profile["email"] == "carol@example.com"
    assert profile["full_name"] == "Carol"
    assert "password_hash" not in profile


def test_household_creation_ownership_and_access_control(client: TestClient) -> None:
    _register_user(client, email="owner@example.com", full_name="Owner")
    _register_user(client, email="outsider@example.com", full_name="Outsider")
    owner_token = _login_token(client, email="owner@example.com")
    outsider_token = _login_token(client, email="outsider@example.com")

    # Unauthenticated blocked
    assert client.post("/households", json={"name": "Kitchen"}).status_code == 401
    assert client.get("/households").status_code == 401

    # Blank name rejected
    assert (
        client.post(
            "/households",
            json={"name": "   "},
            headers=_auth_headers(owner_token),
        ).status_code
        == 422
    )

    # Creator becomes OWNER
    created = client.post(
        "/households",
        json={"name": "Main Kitchen"},
        headers=_auth_headers(owner_token),
    )
    assert created.status_code == 201
    household = created.json()
    assert household["name"] == "Main Kitchen"
    assert household["role"] == "OWNER"

    # Owner sees household in list and detail
    owner_list = client.get("/households", headers=_auth_headers(owner_token))
    assert owner_list.status_code == 200
    assert [h["id"] for h in owner_list.json()] == [household["id"]]

    owner_detail = client.get(f"/households/{household['id']}", headers=_auth_headers(owner_token))
    assert owner_detail.status_code == 200
    assert owner_detail.json()["role"] == "OWNER"

    # Outsider does not see it and gets 403 on detail
    outsider_list = client.get("/households", headers=_auth_headers(outsider_token))
    assert outsider_list.status_code == 200
    assert outsider_list.json() == []

    outsider_detail = client.get(
        f"/households/{household['id']}",
        headers=_auth_headers(outsider_token),
    )
    assert outsider_detail.status_code == 403

    # Non-existent household also returns 403 (prevents household ID enumeration)
    assert (
        client.get(f"/households/{uuid.uuid4()}", headers=_auth_headers(owner_token)).status_code
        == 403
    )
