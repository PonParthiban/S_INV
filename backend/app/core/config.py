from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict

WEAK_SECRET_PLACEHOLDERS = frozenset(
    {
        "",
        "dev-only-change-me-in-production",
        "replace-with-a-long-random-secret-key",
        "change-me",
        "changeme",
        "secret",
        "password",
        "your-secret-key",
        "supersecret",
    }
)

WEAK_DB_PASSWORDS = frozenset(
    {
        "smart_pantry_dev",
        "change-me-local-postgres-password",
    }
)

MIN_PRODUCTION_SECRET_LENGTH = 32
MIN_PRODUCTION_SECRET_UNIQUE_CHARS = 10


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "Smart Pantry API"
    app_env: str = "development"
    database_url: str = ""
    db_pool_size: int = 5
    db_max_overflow: int = 10
    db_pool_timeout: int = 30
    db_pool_recycle: int = 1800
    secret_key: str = ""
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 60
    cors_origins: str = "http://localhost:5173"

    # Proxy & rate limiting settings
    trusted_proxies: str = ""
    rate_limit_enabled: bool = True
    rate_limit_auth_login_per_minute: int = 10
    rate_limit_auth_register_per_minute: int = 5
    rate_limit_auth_me_per_minute: int = 60
    rate_limit_upload_per_minute: int = 10
    rate_limit_process_per_minute: int = 10
    rate_limit_notifications_generate_per_minute: int = 6

    # Document scanner & OCR safety limits
    document_storage_dir: str = "uploads"
    document_max_file_size_mb: int = 10
    document_max_pdf_pages: int = 5
    document_max_image_width: int = 8000
    document_max_image_height: int = 8000
    document_max_image_pixels: int = 25_000_000
    document_max_preprocessed_dimension: int = 3000
    pdf_max_page_dimension_pt: int = 20_000
    pdf_max_render_dimension: int = 3000
    pdf_max_render_pixels: int = 9_000_000
    ocr_timeout_seconds: int = 30
    tesseract_cmd: str = ""
    ai_extraction_provider: str = ""
    ai_extraction_api_key: str = ""

    @property
    def normalized_env(self) -> str:
        return self.app_env.strip().lower() or "development"

    @property
    def is_production(self) -> bool:
        return self.normalized_env == "production"

    @property
    def cors_origins_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    @property
    def trusted_proxies_list(self) -> list[str]:
        return [entry.strip() for entry in self.trusted_proxies.split(",") if entry.strip()]


def validate_secret_key(secret_key: str, app_env: str = "development") -> str:
    """Validate SECRET_KEY strength without ever logging or echoing its value."""
    normalized = secret_key.strip()
    if not normalized:
        raise RuntimeError("SECRET_KEY environment variable must be configured")

    if app_env.strip().lower() == "production":
        if normalized.lower() in WEAK_SECRET_PLACEHOLDERS:
            raise RuntimeError("SECRET_KEY uses a disallowed default or placeholder value")
        if len(normalized) < MIN_PRODUCTION_SECRET_LENGTH:
            raise RuntimeError(
                f"SECRET_KEY must be at least {MIN_PRODUCTION_SECRET_LENGTH} characters in production"
            )
        if len(set(normalized)) < MIN_PRODUCTION_SECRET_UNIQUE_CHARS:
            raise RuntimeError("SECRET_KEY does not have sufficient character diversity for production")

    return normalized


def validate_runtime_settings(settings: Settings) -> None:
    """Fail fast on insecure production configuration without revealing secret values."""
    if not settings.is_production:
        return

    validate_secret_key(settings.secret_key, settings.app_env)

    db_url = settings.database_url.strip()
    if not db_url:
        raise RuntimeError("DATABASE_URL environment variable must be configured in production")
    for weak_pw in WEAK_DB_PASSWORDS:
        if f":{weak_pw}@" in db_url:
            raise RuntimeError("DATABASE_URL uses a disallowed development password in production")

    origins = settings.cors_origins_list
    if not origins or "*" in origins:
        raise RuntimeError("CORS_ORIGINS must list explicit frontend origins in production")


@lru_cache
def get_settings() -> Settings:
    return Settings()
