from datetime import datetime, timedelta, timezone
import logging
from pathlib import Path
import uuid

from fastapi.testclient import TestClient
import pytest

from app.core.config import Settings, get_settings, validate_runtime_settings
from app.core.rate_limit import _build_redis_client, check_redis_health, reset_rate_limiter
from app.core.security import hash_opaque_token
from app.db.session import get_session_factory
from app.main import create_app
from app.models.auth_session import RefreshTokenSession
from app.models.enums import HouseholdRole, InvitationStatus
from app.models.household import Household, HouseholdMember
from app.models.household_invitation import HouseholdInvitation
from app.models.user import User
from app.services.invitation_email import (
    InvitationEmailMessage,
    get_invitation_email_provider,
)
from app.services.maintenance import (
    cleanup_expired_auth_sessions,
    cleanup_expired_invitations,
    run_security_cleanup_once,
)

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
STRONG_SECRET = "V8k!mN3pQ9rS2tU5vW7xY1zA4bC6dE8fG0hJ2kL4mN6p"
STRONG_DB_URL = "postgresql+psycopg://prod_user:StrongDbPass99!@db:5432/smart_pantry"


def _prod_settings(**overrides) -> Settings:
    base = {
        "app_env": "production",
        "database_url": STRONG_DB_URL,
        "secret_key": STRONG_SECRET,
        "cors_origins": "https://pantry.example.com",
        "redis_url": "rediss://:strong-redis-pass@redis.example.com:6380/0",
        "cookie_secure": True,
    }
    base.update(overrides)
    return Settings(**base)


# ---------------------------------------------------------------------------
# 1. Production CSP & FastAPI hardening
# ---------------------------------------------------------------------------

def test_production_nginx_csp_has_no_localhost_or_unsafe_scripts() -> None:
    template = (REPO_ROOT / "frontend" / "nginx.prod.conf.template").read_text(encoding="utf-8")
    active_config = "\n".join(
        line for line in template.splitlines() if not line.lstrip().startswith("#")
    )
    assert "localhost" not in active_config.lower()
    assert "127.0.0.1" not in active_config
    assert "unsafe-eval" not in active_config
    assert "script-src 'self';" in active_config
    assert "connect-src ${CSP_CONNECT_SRC};" in active_config
    assert "Strict-Transport-Security" in active_config
    assert "upgrade-insecure-requests" in active_config
    assert "server_tokens off;" in active_config
    assert "proxy_set_header X-Forwarded-For $remote_addr;" in active_config


def test_production_fastapi_hides_docs_and_sets_hsts(test_env: str, monkeypatch) -> None:
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("DATABASE_URL", test_env)
    monkeypatch.setenv("SECRET_KEY", STRONG_SECRET)
    monkeypatch.setenv("CORS_ORIGINS", "https://pantry.example.com")
    monkeypatch.setenv("COOKIE_SECURE", "true")
    monkeypatch.setenv("REDIS_URL", "rediss://:pass@redis.example.com:6380/0")
    monkeypatch.setenv("RATE_LIMIT_ENABLED", "false")
    get_settings.cache_clear()
    try:
        app = create_app()
        with TestClient(app) as prod_client:
            assert prod_client.get("/docs").status_code == 404
            assert prod_client.get("/redoc").status_code == 404
            assert prod_client.get("/openapi.json").status_code == 404

            health = prod_client.get("/health")
            assert health.status_code == 200
            assert "max-age=31536000" in health.headers["strict-transport-security"]
            assert "default-src 'none'" in health.headers["content-security-policy"]
    finally:
        get_settings.cache_clear()


# ---------------------------------------------------------------------------
# 2. Dev vs Prod cookies & startup validation
# ---------------------------------------------------------------------------

def test_dev_vs_prod_cookie_settings_and_startup_validations(tmp_path: Path) -> None:
    dev = Settings(app_env="development", secret_key="dev-key", database_url="sqlite:///x.db")
    assert dev.effective_cookie_secure is False

    prod = _prod_settings(cookie_secure=None)
    assert prod.effective_cookie_secure is True
    validate_runtime_settings(prod)

    with pytest.raises(RuntimeError, match="https://"):
        validate_runtime_settings(_prod_settings(cors_origins="http://pantry.example.com"))

    with pytest.raises(RuntimeError, match="COOKIE_SAMESITE"):
        validate_runtime_settings(_prod_settings(cookie_samesite="invalid"))

    with pytest.raises(RuntimeError, match="REFRESH_COOKIE_PATH"):
        validate_runtime_settings(_prod_settings(refresh_cookie_path="auth"))

    with pytest.raises(RuntimeError, match="COOKIE_DOMAIN"):
        validate_runtime_settings(_prod_settings(cookie_domain="https://pantry.example.com"))

    with pytest.raises(RuntimeError, match="ACCESS_TOKEN_EXPIRE_MINUTES"):
        validate_runtime_settings(_prod_settings(access_token_expire_minutes=120))

    with pytest.raises(RuntimeError, match="redis:// or rediss://"):
        validate_runtime_settings(_prod_settings(redis_url="http://redis:6379/0"))

    with pytest.raises(RuntimeError, match="rediss://"):
        validate_runtime_settings(
            _prod_settings(redis_url="redis://:pass@redis:6379/0", redis_require_tls=True)
        )

    with pytest.raises(RuntimeError, match="REDIS_SSL_CA_CERTS"):
        validate_runtime_settings(
            _prod_settings(redis_ssl_ca_certs=str(tmp_path / "missing-ca.pem"))
        )


# ---------------------------------------------------------------------------
# 3. Refresh session & invitation cleanup invariants
# ---------------------------------------------------------------------------

def test_cleanup_preserves_active_and_recent_records(test_env: str) -> None:
    now = datetime.now(timezone.utc)
    with get_session_factory()() as db:
        user = User(email="clean@example.com", full_name="Clean", password_hash="$argon2id$test")
        hh = Household(name="Clean Home")
        db.add_all([user, hh])
        db.flush()

        # Sessions
        active = RefreshTokenSession(
            user_id=user.id,
            family_id=uuid.uuid4(),
            token_hash=hash_opaque_token("active"),
            csrf_token_hash=hash_opaque_token("csrf-active"),
            expires_at=now + timedelta(days=5),
        )
        expired_unused = RefreshTokenSession(
            user_id=user.id,
            family_id=uuid.uuid4(),
            token_hash=hash_opaque_token("expired-unused"),
            csrf_token_hash=hash_opaque_token("csrf-exp"),
            expires_at=now - timedelta(hours=1),
        )
        revoked_recent_unexpired = RefreshTokenSession(
            user_id=user.id,
            family_id=uuid.uuid4(),
            token_hash=hash_opaque_token("revoked-recent"),
            csrf_token_hash=hash_opaque_token("csrf-rr"),
            expires_at=now + timedelta(days=3),
            revoked_at=now - timedelta(days=1),
            revocation_reason="rotated",
        )
        revoked_old_expired = RefreshTokenSession(
            user_id=user.id,
            family_id=uuid.uuid4(),
            token_hash=hash_opaque_token("revoked-old"),
            csrf_token_hash=hash_opaque_token("csrf-ro"),
            expires_at=now - timedelta(days=2),
            revoked_at=now - timedelta(days=10),
            revocation_reason="logout",
        )
        db.add_all([active, expired_unused, revoked_recent_unexpired, revoked_old_expired])

        # Invitations
        valid_pending = HouseholdInvitation(
            household_id=hh.id,
            invited_by=user.id,
            email="valid@example.com",
            token_hash=hash_opaque_token("inv-valid"),
            role=HouseholdRole.MEMBER.value,
            status=InvitationStatus.PENDING.value,
            expires_at=now + timedelta(hours=24),
        )
        overdue_pending = HouseholdInvitation(
            household_id=hh.id,
            invited_by=user.id,
            email="overdue@example.com",
            token_hash=hash_opaque_token("inv-overdue"),
            role=HouseholdRole.MEMBER.value,
            status=InvitationStatus.PENDING.value,
            expires_at=now - timedelta(hours=2),
        )
        old_revoked = HouseholdInvitation(
            household_id=hh.id,
            invited_by=user.id,
            email="oldrev@example.com",
            token_hash=hash_opaque_token("inv-oldrev"),
            role=HouseholdRole.MEMBER.value,
            status=InvitationStatus.REVOKED.value,
            expires_at=now - timedelta(days=40),
            revoked_at=now - timedelta(days=40),
            updated_at=now - timedelta(days=40),
        )
        recent_accepted = HouseholdInvitation(
            household_id=hh.id,
            invited_by=user.id,
            email="recacc@example.com",
            token_hash=hash_opaque_token("inv-recacc"),
            role=HouseholdRole.MEMBER.value,
            status=InvitationStatus.ACCEPTED.value,
            expires_at=now - timedelta(days=1),
            accepted_at=now - timedelta(days=2),
            updated_at=now - timedelta(days=2),
        )
        db.add_all([valid_pending, overdue_pending, old_revoked, recent_accepted])
        db.commit()

        summary = run_security_cleanup_once(
            db,
            now=now,
            revoked_retention_days=7,
            invitation_retention_days=30,
            batch_size=1,
        )
        assert summary.sessions_deleted == 2
        assert summary.invitations_expired == 1
        assert summary.invitations_deleted == 1
        assert summary.skipped_locked is False

        remaining_sessions = {
            r.token_hash for r in db.query(RefreshTokenSession).all()
        }
        assert remaining_sessions == {
            hash_opaque_token("active"),
            hash_opaque_token("revoked-recent"),
        }

        remaining_invites = {
            r.email: r.status for r in db.query(HouseholdInvitation).all()
        }
        assert remaining_invites == {
            "valid@example.com": InvitationStatus.PENDING.value,
            "overdue@example.com": InvitationStatus.EXPIRED.value,
            "recacc@example.com": InvitationStatus.ACCEPTED.value,
        }

        # Idempotent re-run performs zero additional changes
        second = run_security_cleanup_once(
            db,
            now=now,
            revoked_retention_days=7,
            invitation_retention_days=30,
        )
        assert second.sessions_deleted == 0
        assert second.invitations_expired == 0
        assert second.invitations_deleted == 0


# ---------------------------------------------------------------------------
# 4. Redis TLS/auth client configuration & failure behavior
# ---------------------------------------------------------------------------

def test_redis_tls_client_kwargs_and_health_status(monkeypatch, tmp_path: Path) -> None:
    ca_file = tmp_path / "ca.pem"
    ca_file.write_text("dummy")

    monkeypatch.setenv("REDIS_SSL_CERT_REQS", "required")
    monkeypatch.setenv("REDIS_SSL_CA_CERTS", str(ca_file))
    get_settings.cache_clear()

    captured: dict = {}

    def _fake_from_url(url: str, **kwargs):
        captured["url"] = url
        captured["kwargs"] = kwargs
        return object()

    with monkeypatch.context() as mp:
        mp.setattr("app.core.rate_limit.redis.Redis.from_url", _fake_from_url)
        _build_redis_client("rediss://:mysecret@redis.example.com:6380/1")

    assert captured["url"].startswith("rediss://")
    assert captured["kwargs"]["ssl_cert_reqs"] == "required"
    assert captured["kwargs"]["ssl_ca_certs"] == str(ca_file)

    # Disabled when memory backend selected
    monkeypatch.setenv("RATE_LIMIT_BACKEND", "memory")
    monkeypatch.setenv("REDIS_URL", "")
    get_settings.cache_clear()
    reset_rate_limiter()
    assert check_redis_health() == "disabled"

    # Unavailable when redis backend points to unreachable host
    monkeypatch.setenv("RATE_LIMIT_BACKEND", "redis")
    monkeypatch.setenv("REDIS_URL", "redis://127.0.0.1:1/0")
    get_settings.cache_clear()
    reset_rate_limiter()
    assert check_redis_health() == "unavailable"


# ---------------------------------------------------------------------------
# 5. Email invitation provider boundary
# ---------------------------------------------------------------------------

def test_invitation_email_provider_boundary_and_prod_token_suppression(
    client: TestClient,
    monkeypatch,
    caplog,
) -> None:
    raw_tok = "super-secret-invite-token-value"
    msg = InvitationEmailMessage(
        recipient_email="guest@example.com",
        household_name="Test Home",
        inviter_name="Owner",
        expires_at=datetime.now(timezone.utc) + timedelta(hours=48),
        accept_url=None,
        raw_token=raw_tok,
    )

    with caplog.at_level(logging.DEBUG):
        monkeypatch.setenv("INVITATION_EMAIL_PROVIDER", "")
        get_settings.cache_clear()
        unconf = get_invitation_email_provider().send_invitation(msg)
        assert unconf.status == "not_configured"
        assert raw_tok not in caplog.text

        monkeypatch.setenv("INVITATION_EMAIL_PROVIDER", "postmark")
        monkeypatch.setenv("INVITATION_EMAIL_API_KEY", "")
        get_settings.cache_clear()
        misconf = get_invitation_email_provider().send_invitation(msg)
        assert misconf.status == "misconfigured"
        assert raw_tok not in caplog.text

    # In production mode, POST /invitations MUST suppress dev_invitation_token
    monkeypatch.setenv("INVITATION_EMAIL_PROVIDER", "")
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("RATE_LIMIT_ENABLED", "false")
    get_settings.cache_clear()
    try:
        reg = client.post(
            "/auth/register",
            json={"email": "prodowner@example.com", "full_name": "Prod Owner", "password": "StrongPassword1!"},
        )
        assert reg.status_code == 201
        tok = client.post(
            "/auth/login",
            json={"email": "prodowner@example.com", "password": "StrongPassword1!"},
        ).json()["access_token"]
        headers = {"Authorization": f"Bearer {tok}"}
        hh = client.post("/api/v1/households", json={"name": "Prod Home"}, headers=headers).json()
        inv = client.post(
            f"/api/v1/households/{hh['id']}/invitations",
            json={"email": "guest@example.com"},
            headers=headers,
        )
        assert inv.status_code == 201, inv.text
        assert inv.json()["dev_invitation_token"] is None
        assert inv.json()["delivery_status"] == "not_configured"
    finally:
        get_settings.cache_clear()
