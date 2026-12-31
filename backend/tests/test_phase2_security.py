from datetime import datetime, timedelta, timezone
from pathlib import Path
import uuid

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, text

from app.core.config import get_settings
from app.core.rate_limit import reset_rate_limiter
from app.core.security import hash_opaque_token
from app.db.session import get_session_factory, reset_db_state
from app.models.auth_session import RefreshTokenSession
from app.models.enums import InvitationStatus
from app.models.household import HouseholdMember
from app.models.household_invitation import HouseholdInvitation

BACKEND_ROOT = Path(__file__).resolve().parent.parent


def _register_and_login(
    client: TestClient,
    email: str,
    full_name: str = "User",
    password: str = "StrongPassword1!",
) -> tuple[dict, dict, str, dict[str, str]]:
    reg = client.post(
        "/auth/register",
        json={"email": email, "full_name": full_name, "password": password},
    )
    assert reg.status_code == 201, reg.text
    login = client.post("/auth/login", json={"email": email, "password": password})
    assert login.status_code == 200, login.text
    body = login.json()
    return reg.json(), body, body["csrf_token"], {"Authorization": f"Bearer {body['access_token']}"}


def _create_household(client: TestClient, headers: dict[str, str], name: str = "Secure Home") -> str:
    resp = client.post("/api/v1/households", json={"name": name}, headers=headers)
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


# ---------------------------------------------------------------------------
# 1. HTTP security headers
# ---------------------------------------------------------------------------

def test_security_headers_on_success_and_error_responses(client: TestClient) -> None:
    ok_resp = client.get("/health")
    assert ok_resp.status_code == 200
    for resp in (
        ok_resp,
        client.get("/auth/me"),  # 401
        client.get("/does-not-exist"),  # 404
    ):
        assert resp.headers["x-content-type-options"] == "nosniff"
        assert resp.headers["x-frame-options"] == "DENY"
        assert resp.headers["referrer-policy"] == "strict-origin-when-cross-origin"
        assert "default-src 'none'" in resp.headers["content-security-policy"]
        assert "frame-ancestors 'none'" in resp.headers["content-security-policy"]
        assert "permissions-policy" in resp.headers
        assert resp.headers["cross-origin-opener-policy"] == "same-origin"

    # Dev /docs uses relaxed CSP so Swagger UI continues working
    docs = client.get("/docs")
    assert docs.status_code == 200
    assert "cdn.jsdelivr.net" in docs.headers["content-security-policy"]

    # CORS preserves credentials & allows CSRF header
    preflight = client.options(
        "/auth/refresh",
        headers={
            "Origin": "http://localhost:5173",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "X-CSRF-Token",
        },
    )
    assert preflight.headers.get("access-control-allow-origin") == "http://localhost:5173"
    assert preflight.headers.get("access-control-allow-credentials") == "true"
    assert "x-csrf-token" in preflight.headers.get("access-control-allow-headers", "").lower()


# ---------------------------------------------------------------------------
# 2. JWT refresh-token rotation, reuse detection, CSRF, logout
# ---------------------------------------------------------------------------

def test_refresh_rotation_reuse_detection_csrf_and_logout(client: TestClient) -> None:
    settings = get_settings()
    user, login_body, csrf_1, auth_headers = _register_and_login(client, "sess@example.com", "Session User")
    assert login_body["expires_in"] == 15 * 60
    refresh_1 = client.cookies.get(settings.refresh_cookie_name)
    assert refresh_1 is not None and len(refresh_1) > 30

    # Raw refresh token MUST never be stored in DB
    with get_session_factory()() as db:
        stored = db.query(RefreshTokenSession).filter_by(user_id=uuid.UUID(user["id"])).one()
        assert stored.token_hash != refresh_1
        assert stored.token_hash == hash_opaque_token(refresh_1)
        assert stored.csrf_token_hash != csrf_1
        assert stored.csrf_token_hash == hash_opaque_token(csrf_1)

    # Missing CSRF token rejected (403)
    assert client.post("/auth/refresh").status_code == 403
    # Untrusted Origin rejected (403)
    assert (
        client.post(
            "/auth/refresh",
            headers={"X-CSRF-Token": csrf_1, "Origin": "https://evil.example.com"},
        ).status_code
        == 403
    )
    # Wrong CSRF token rejected (403)
    assert client.post("/auth/refresh", headers={"X-CSRF-Token": "wrong"}).status_code == 403

    # Valid refresh rotates token & issues new CSRF token
    ref1 = client.post(
        "/auth/refresh",
        headers={"X-CSRF-Token": csrf_1, "Origin": "http://localhost:5173"},
    )
    assert ref1.status_code == 200, ref1.text
    csrf_2 = ref1.json()["csrf_token"]
    refresh_2 = client.cookies.get(settings.refresh_cookie_name)
    assert refresh_2 is not None and refresh_2 != refresh_1
    assert csrf_2 != csrf_1

    # Reusing the OLD rotated token MUST fail (401) AND revoke the entire family (including refresh_2!)
    reuse = client.post(
        "/auth/refresh",
        headers={"X-CSRF-Token": csrf_1},
        cookies={settings.refresh_cookie_name: refresh_1, settings.csrf_cookie_name: csrf_1},
    )
    assert reuse.status_code == 401
    assert "reuse" in reuse.json()["detail"].lower()

    after_reuse = client.post(
        "/auth/refresh",
        headers={"X-CSRF-Token": csrf_2},
        cookies={settings.refresh_cookie_name: refresh_2, settings.csrf_cookie_name: csrf_2},
    )
    assert after_reuse.status_code == 401

    # New login -> logout revokes session and clears cookie
    client.cookies.clear()
    login2 = client.post("/auth/login", json={"email": "sess@example.com", "password": "StrongPassword1!"})
    assert login2.status_code == 200
    csrf_3 = login2.json()["csrf_token"]
    refresh_3 = client.cookies.get(settings.refresh_cookie_name)
    assert refresh_3 is not None

    # Logout with missing CSRF rejected
    assert client.post("/auth/logout").status_code == 403
    # Valid logout revokes & clears cookie
    lo = client.post("/auth/logout", headers={"X-CSRF-Token": csrf_3})
    assert lo.status_code == 204
    assert (
        client.post(
            "/auth/refresh",
            headers={"X-CSRF-Token": csrf_3},
            cookies={settings.refresh_cookie_name: refresh_3, settings.csrf_cookie_name: csrf_3},
        ).status_code
        == 401
    )

    # Expired refresh token rejected
    client.cookies.clear()
    login3 = client.post("/auth/login", json={"email": "sess@example.com", "password": "StrongPassword1!"})
    csrf_4 = login3.json()["csrf_token"]
    refresh_4 = client.cookies.get(settings.refresh_cookie_name)
    with get_session_factory()() as db:
        row = db.query(RefreshTokenSession).filter_by(token_hash=hash_opaque_token(refresh_4)).one()
        row.expires_at = datetime.now(timezone.utc) - timedelta(minutes=5)
        db.commit()
    exp_resp = client.post("/auth/refresh", headers={"X-CSRF-Token": csrf_4})
    assert exp_resp.status_code == 401
    assert "expired" in exp_resp.json()["detail"].lower()

    # logout-all revokes all active sessions for user
    client.post("/auth/login", json={"email": "sess@example.com", "password": "StrongPassword1!"})
    logout_all = client.post("/auth/logout-all", headers=auth_headers)
    assert logout_all.status_code == 200
    assert logout_all.json()["revoked_sessions"] >= 1


# ---------------------------------------------------------------------------
# 3. Secure household invitation flow
# ---------------------------------------------------------------------------

def test_household_invitation_lifecycle_and_security(client: TestClient) -> None:
    _, _, _, owner_headers = _register_and_login(client, "invowner@example.com", "Owner")
    invitee, _, _, invitee_headers = _register_and_login(client, "invitee@example.com", "Invitee")
    _, _, _, wrong_headers = _register_and_login(client, "wrong@example.com", "Wrong User")
    hid = _create_household(client, owner_headers, "Invite Home")

    # Non-owner cannot invite
    assert (
        client.post(
            f"/api/v1/households/{hid}/invitations",
            json={"email": "someone@example.com"},
            headers=wrong_headers,
        ).status_code
        == 403
    )

    # Same response for registered vs unregistered emails (no enumeration leak!)
    inv_unreg = client.post(
        f"/api/v1/households/{hid}/invitations",
        json={"email": "doesnotexist@example.com"},
        headers=owner_headers,
    )
    inv_reg = client.post(
        f"/api/v1/households/{hid}/invitations",
        json={"email": "INVITEE@example.com"},
        headers=owner_headers,
    )
    assert inv_unreg.status_code == 201 and inv_reg.status_code == 201
    assert inv_reg.json()["delivery_status"] == "not_configured"
    raw_token = inv_reg.json()["dev_invitation_token"]
    assert raw_token is not None

    # Raw token MUST NOT be stored in DB
    with get_session_factory()() as db:
        stored = db.get(HouseholdInvitation, uuid.UUID(inv_reg.json()["id"]))
        assert stored is not None
        assert stored.token_hash != raw_token
        assert stored.token_hash == hash_opaque_token(raw_token)

    # Duplicate active pending invitation rejected (409)
    assert (
        client.post(
            f"/api/v1/households/{hid}/invitations",
            json={"email": "invitee@example.com"},
            headers=owner_headers,
        ).status_code
        == 409
    )

    # GET /invitations shows pending invite to invitee (without raw token!)
    my_invs = client.get("/api/v1/households/invitations", headers=invitee_headers)
    assert my_invs.status_code == 200
    assert len(my_invs.json()) == 1
    assert "dev_invitation_token" not in my_invs.json()[0]
    assert "token_hash" not in my_invs.json()[0]

    # Wrong user CANNOT accept another person's invitation (403)
    assert (
        client.post(
            f"/api/v1/households/invitations/{raw_token}/accept",
            headers=wrong_headers,
        ).status_code
        == 403
    )

    # Correct user accepts invitation transactionally -> becomes MEMBER
    acc = client.post(
        f"/api/v1/households/invitations/{raw_token}/accept",
        headers=invitee_headers,
    )
    assert acc.status_code == 200, acc.text
    assert acc.json()["id"] == hid
    assert acc.json()["role"] == "MEMBER"

    # Reusing accepted invitation token rejected (409)
    assert (
        client.post(
            f"/api/v1/households/invitations/{raw_token}/accept",
            headers=invitee_headers,
        ).status_code
        == 409
    )

    # Inviting already-member rejected (409)
    assert (
        client.post(
            f"/api/v1/households/{hid}/invitations",
            json={"email": invitee["email"]},
            headers=owner_headers,
        ).status_code
        == 409
    )

    # Revoke pending invitation -> cannot be accepted (409)
    unreg_id = inv_unreg.json()["id"]
    unreg_tok = inv_unreg.json()["dev_invitation_token"]
    assert client.post(f"/api/v1/households/invitations/{unreg_id}/revoke", headers=wrong_headers).status_code == 403
    rev = client.post(f"/api/v1/households/invitations/{unreg_id}/revoke", headers=owner_headers)
    assert rev.status_code == 200 and rev.json()["status"] == InvitationStatus.REVOKED.value
    assert (
        client.post(f"/api/v1/households/invitations/{unreg_tok}/accept", headers=wrong_headers).status_code
        == 409
    )

    # Expired invitation rejected (409)
    inv_exp = client.post(
        f"/api/v1/households/{hid}/invitations",
        json={"email": "wrong@example.com"},
        headers=owner_headers,
    )
    exp_tok = inv_exp.json()["dev_invitation_token"]
    with get_session_factory()() as db:
        row = db.get(HouseholdInvitation, uuid.UUID(inv_exp.json()["id"]))
        row.expires_at = datetime.now(timezone.utc) - timedelta(hours=1)
        db.commit()
    exp_acc = client.post(
        f"/api/v1/households/invitations/{exp_tok}/accept",
        headers=wrong_headers,
    )
    assert exp_acc.status_code == 409
    assert "expired" in exp_acc.json()["detail"].lower()

    # Verify wrong user was NOT added to household
    with get_session_factory()() as db:
        members = db.query(HouseholdMember).filter_by(household_id=uuid.UUID(hid)).all()
        assert len(members) == 2


# ---------------------------------------------------------------------------
# 4. Rate limiting fail-closed in production without Redis
# ---------------------------------------------------------------------------

def test_rate_limiter_fails_closed_when_redis_unavailable(client: TestClient, monkeypatch) -> None:
    monkeypatch.setenv("RATE_LIMIT_BACKEND", "redis")
    monkeypatch.setenv("REDIS_URL", "redis://127.0.0.1:1/0")
    monkeypatch.setenv("RATE_LIMIT_ALLOW_MEMORY_FALLBACK", "false")
    get_settings.cache_clear()
    reset_rate_limiter()

    try:
        resp = client.post(
            "/auth/login",
            json={"email": "nobody@example.com", "password": "StrongPassword1!"},
        )
        assert resp.status_code == 503
        assert "unavailable" in resp.json()["detail"].lower()
    finally:
        reset_rate_limiter()
        get_settings.cache_clear()


# ---------------------------------------------------------------------------
# 5. Migration 0009 upgrade & downgrade
# ---------------------------------------------------------------------------

def test_migration_0009_upgrade_and_downgrade(tmp_path: Path, monkeypatch) -> None:
    db_path = tmp_path / "m0009_test.db"
    db_url = f"sqlite:///{db_path}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    get_settings.cache_clear()
    reset_db_state()
    cfg = Config(str(BACKEND_ROOT / "alembic.ini"))

    try:
        command.upgrade(cfg, "0008_hardening_unique_indexes")
        command.upgrade(cfg, "head")
        engine = create_engine(db_url)
        with engine.connect() as conn:
            tables = {
                row[0]
                for row in conn.execute(text("SELECT name FROM sqlite_master WHERE type = 'table'")).all()
            }
            assert "refresh_token_sessions" in tables
            assert "household_invitations" in tables
            indexes = {
                row[0]
                for row in conn.execute(
                    text("SELECT name FROM sqlite_master WHERE type = 'index' AND tbl_name = 'household_invitations'")
                ).all()
            }
            assert "uq_household_invitations_pending_hh_lower_email" in indexes
        engine.dispose()

        command.downgrade(cfg, "0008_hardening_unique_indexes")
        engine = create_engine(db_url)
        with engine.connect() as conn:
            tables = {
                row[0]
                for row in conn.execute(text("SELECT name FROM sqlite_master WHERE type = 'table'")).all()
            }
            assert "refresh_token_sessions" not in tables
            assert "household_invitations" not in tables
        engine.dispose()
    finally:
        reset_db_state()
        get_settings.cache_clear()
