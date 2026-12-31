from collections.abc import Generator
from pathlib import Path

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
import pytest

from app.core.config import get_settings
from app.core.rate_limit import reset_rate_limiter
from app.db.session import reset_db_state
from app.main import create_app

BACKEND_ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def test_env(tmp_path: Path, monkeypatch) -> Generator[str, None, None]:
    db_path = tmp_path / "api_test.db"
    db_url = f"sqlite:///{db_path}"
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("SECRET_KEY", "test-secret-key-for-smart-pantry-pytest-32bytes")
    monkeypatch.setenv("JWT_ALGORITHM", "HS256")
    monkeypatch.setenv("ACCESS_TOKEN_EXPIRE_MINUTES", "15")
    monkeypatch.setenv("REFRESH_TOKEN_EXPIRE_DAYS", "14")
    monkeypatch.setenv("RATE_LIMIT_BACKEND", "memory")
    monkeypatch.setenv("REDIS_URL", "")
    monkeypatch.setenv("COOKIE_SECURE", "false")
    get_settings.cache_clear()
    reset_rate_limiter()
    reset_db_state()

    alembic_cfg = Config(str(BACKEND_ROOT / "alembic.ini"))
    command.upgrade(alembic_cfg, "head")

    try:
        yield db_url
    finally:
        reset_db_state()
        reset_rate_limiter()
        get_settings.cache_clear()


@pytest.fixture
def client(test_env: str) -> Generator[TestClient, None, None]:
    with TestClient(create_app()) as test_client:
        yield test_client
