from collections.abc import Awaitable, Callable
from typing import Any

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.routes import (
    auth,
    consumption,
    document_imports,
    households,
    inventory,
    notifications,
    prices,
    shopping_list,
    users,
)
from app.core.config import get_settings, validate_runtime_settings
from app.core.rate_limit import check_redis_health
from app.db.session import check_database_health
from app.services.ocr_service import configure_tesseract_once

_API_CSP = "default-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
_DOCS_CSP = (
    "default-src 'self'; "
    "script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; "
    "style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; "
    "img-src 'self' data: https://fastapi.tiangolo.com; "
    "font-src 'self' data: https://cdn.jsdelivr.net; "
    "frame-ancestors 'none'; "
    "base-uri 'self'"
)
_DOCS_PATHS = frozenset({"/docs", "/docs/oauth2-redirect", "/redoc"})


class SecurityHeadersMiddleware:
    """Pure ASGI middleware that attaches security headers to every HTTP response.

    Runs outside FastAPI/Starlette error handling so 4xx/5xx responses also carry
    consistent headers without producing duplicates.
    """

    def __init__(self, app: Any, *, is_production: bool) -> None:
        self.app = app
        self.is_production = is_production

    async def __call__(
        self,
        scope: dict[str, Any],
        receive: Callable[[], Awaitable[dict[str, Any]]],
        send: Callable[[dict[str, Any]], Awaitable[None]],
    ) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        path = scope.get("path", "")
        is_dev_docs = (not self.is_production) and path in _DOCS_PATHS
        csp = _DOCS_CSP if is_dev_docs else _API_CSP

        async def send_with_security_headers(message: dict[str, Any]) -> None:
            if message["type"] == "http.response.start":
                raw_headers: list[tuple[bytes, bytes]] = list(message.get("headers", []))
                managed: dict[bytes, bytes] = {
                    b"x-content-type-options": b"nosniff",
                    b"x-frame-options": b"DENY",
                    b"referrer-policy": b"strict-origin-when-cross-origin",
                    b"permissions-policy": b"camera=(), microphone=(), geolocation=(), payment=(), usb=()",
                    b"cross-origin-opener-policy": b"same-origin",
                    b"content-security-policy": csp.encode("latin-1"),
                }
                if self.is_production:
                    managed[b"strict-transport-security"] = b"max-age=31536000; includeSubDomains"

                filtered = [(k, v) for (k, v) in raw_headers if k.lower() not in managed]
                filtered.extend(managed.items())
                message["headers"] = filtered
            await send(message)

        await self.app(scope, receive, send_with_security_headers)


def create_app() -> FastAPI:
    settings = get_settings()
    validate_runtime_settings(settings)
    configure_tesseract_once(settings.tesseract_cmd)

    app = FastAPI(
        title=settings.app_name,
        version="0.2.0",
        docs_url=None if settings.is_production else "/docs",
        redoc_url=None if settings.is_production else "/redoc",
        openapi_url=(
            "/openapi.json"
            if (not settings.is_production or settings.expose_openapi_in_production)
            else None
        ),
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins_list,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", settings.csrf_header_name],
        expose_headers=["Retry-After"],
    )
    app.add_middleware(SecurityHeadersMiddleware, is_production=settings.is_production)

    @app.get("/health", tags=["health"])
    def health_check() -> JSONResponse:
        db_ok = check_database_health()
        redis_status = check_redis_health()
        redis_required = settings.rate_limit_enabled and (
            settings.normalized_rate_limit_backend == "redis"
            or (settings.is_production and settings.normalized_rate_limit_backend == "auto")
        )
        healthy = db_ok and ((not redis_required) or redis_status == "ok")
        payload = {
            "status": "ok" if healthy else "degraded",
            "database": "ok" if db_ok else "unavailable",
        }
        if redis_status != "disabled":
            payload["redis"] = redis_status
        return JSONResponse(status_code=200 if healthy else 503, content=payload)

    app.include_router(auth.router)
    app.include_router(users.router)
    app.include_router(households.router, prefix="/households")
    app.include_router(households.router, prefix="/api/v1/households")
    app.include_router(inventory.router)
    app.include_router(shopping_list.router)
    app.include_router(prices.router)
    app.include_router(consumption.router)
    app.include_router(notifications.router)
    app.include_router(document_imports.router)

    return app


app = create_app()
