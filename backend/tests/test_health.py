from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.main import create_app


def test_health_check_ok(monkeypatch) -> None:
    monkeypatch.setattr("app.main.check_database_health", lambda: True)
    client = TestClient(create_app())
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": "ok"}


def test_health_check_database_unavailable(monkeypatch) -> None:
    monkeypatch.setattr("app.main.check_database_health", lambda: False)
    client = TestClient(create_app())
    response = client.get("/health")
    assert response.status_code == 503
    assert response.json() == {"status": "degraded", "database": "unavailable"}


def test_cors_allows_configured_frontend_origin_only(monkeypatch) -> None:
    monkeypatch.setenv("CORS_ORIGINS", "https://pantry.example.com")
    get_settings.cache_clear()
    try:
        client = TestClient(create_app())

        allowed = client.options(
            "/health",
            headers={
                "Origin": "https://pantry.example.com",
                "Access-Control-Request-Method": "GET",
            },
        )
        assert allowed.headers.get("access-control-allow-origin") == "https://pantry.example.com"

        disallowed = client.options(
            "/health",
            headers={
                "Origin": "https://evil.example.com",
                "Access-Control-Request-Method": "GET",
            },
        )
        assert "access-control-allow-origin" not in disallowed.headers
    finally:
        get_settings.cache_clear()
