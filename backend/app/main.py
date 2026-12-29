from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.routes import auth, households, inventory, users
from app.core.config import get_settings
from app.db.session import check_database_health


def create_app() -> FastAPI:
    settings = get_settings()

    app = FastAPI(
        title=settings.app_name,
        version="0.1.0",
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins_list,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type"],
    )

    @app.get("/health", tags=["health"])
    def health_check() -> JSONResponse:
        db_ok = check_database_health()
        if db_ok:
            return JSONResponse(
                status_code=200,
                content={"status": "ok", "database": "ok"},
            )
        return JSONResponse(
            status_code=503,
            content={"status": "degraded", "database": "unavailable"},
        )

    app.include_router(auth.router)
    app.include_router(users.router)
    app.include_router(households.router, prefix="/households")
    app.include_router(households.router, prefix="/api/v1/households")
    app.include_router(inventory.router)

    return app


app = create_app()
