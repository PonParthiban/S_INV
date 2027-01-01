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
    access_token_expire_minutes: int = 15
    refresh_token_expire_days: int = 14
    refresh_cookie_name: str = "sp_refresh_token"
    csrf_cookie_name: str = "sp_csrf_token"
    csrf_header_name: str = "X-CSRF-Token"
    refresh_cookie_path: str = "/auth"
    cookie_samesite: str = "lax"
    cookie_secure: bool | None = None
    cookie_domain: str = ""
    invitation_expire_hours: int = 48
    invitation_email_provider: str = ""
    invitation_email_from: str = ""
    invitation_email_api_key: str = ""
    invitation_app_base_url: str = ""
    cors_origins: str = "http://localhost:5173"
    expose_openapi_in_production: bool = False

    # Session & invitation cleanup retention
    refresh_revoked_retention_days: int = 7
    invitation_retention_days: int = 30

    # Proxy & rate limiting settings
    trusted_proxies: str = ""
    redis_url: str = ""
    redis_require_tls: bool = False
    redis_ssl_ca_certs: str = ""
    redis_ssl_cert_reqs: str = "required"  # required | optional | none
    rate_limit_backend: str = "auto"  # auto | redis | memory
    rate_limit_allow_memory_fallback: bool = False
    rate_limit_enabled: bool = True
    rate_limit_auth_login_per_minute: int = 10
    rate_limit_auth_register_per_minute: int = 5
    rate_limit_auth_refresh_per_minute: int = 30
    rate_limit_auth_me_per_minute: int = 60
    rate_limit_upload_per_minute: int = 10
    rate_limit_process_per_minute: int = 10
    rate_limit_notifications_generate_per_minute: int = 6
    rate_limit_invitations_per_minute: int = 20
    rate_limit_assistant_per_minute: int = 20

    # AI Assistant settings (provider-independent; no hardcoded API keys)
    ai_assistant_provider: str = "auto"  # auto | openai_compatible | local | disabled
    ai_assistant_base_url: str = ""
    ai_assistant_api_key: str = ""
    ai_assistant_model: str = "gpt-4o-mini"
    ai_assistant_timeout_seconds: int = 30
    ai_assistant_max_steps: int = 4
    ai_assistant_max_tool_calls: int = 6
    ai_assistant_max_message_chars: int = 2000
    ai_assistant_max_history_messages: int = 16
    ai_assistant_max_history_chars: int = 12000
    ai_assistant_action_expire_minutes: int = 30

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

    @property
    def effective_cookie_secure(self) -> bool:
        if self.cookie_secure is not None:
            return self.cookie_secure
        return self.is_production

    @property
    def normalized_cookie_samesite(self) -> str:
        val = self.cookie_samesite.strip().lower()
        return val if val in ("lax", "strict", "none") else "lax"

    @property
    def normalized_redis_ssl_cert_reqs(self) -> str:
        val = self.redis_ssl_cert_reqs.strip().lower()
        return val if val in ("required", "optional", "none") else "required"

    @property
    def normalized_rate_limit_backend(self) -> str:
        val = self.rate_limit_backend.strip().lower()
        return val if val in ("auto", "redis", "memory") else "auto"

    @property
    def normalized_ai_assistant_provider(self) -> str:
        val = self.ai_assistant_provider.strip().lower()
        return val if val in ("auto", "openai_compatible", "local", "disabled") else "auto"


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
    for origin in origins:
        if not origin.lower().startswith("https://"):
            raise RuntimeError("CORS_ORIGINS must use https:// origins in production")

    if settings.cookie_secure is False:
        raise RuntimeError("COOKIE_SECURE cannot be false in production")

    raw_samesite = settings.cookie_samesite.strip().lower()
    if raw_samesite not in ("lax", "strict", "none"):
        raise RuntimeError("COOKIE_SAMESITE must be one of: lax, strict, none")

    if raw_samesite == "none" and not settings.effective_cookie_secure:
        raise RuntimeError("COOKIE_SAMESITE=none requires COOKIE_SECURE=true")

    if not settings.refresh_cookie_path.startswith("/"):
        raise RuntimeError("REFRESH_COOKIE_PATH must start with '/'")

    cookie_domain = settings.cookie_domain.strip()
    if cookie_domain and ("://" in cookie_domain or "/" in cookie_domain or " " in cookie_domain):
        raise RuntimeError("COOKIE_DOMAIN must be a valid bare domain name without scheme or path")

    if settings.access_token_expire_minutes < 1 or settings.access_token_expire_minutes > 60:
        raise RuntimeError("ACCESS_TOKEN_EXPIRE_MINUTES must be between 1 and 60 in production")

    if settings.rate_limit_enabled:
        backend = settings.normalized_rate_limit_backend
        if backend == "memory":
            raise RuntimeError("RATE_LIMIT_BACKEND=memory is disallowed in production")
        redis_url = settings.redis_url.strip()
        if not redis_url:
            raise RuntimeError("REDIS_URL must be configured when rate limiting is enabled in production")
        if not (redis_url.startswith("redis://") or redis_url.startswith("rediss://")):
            raise RuntimeError("REDIS_URL must use redis:// or rediss:// scheme")
        if settings.redis_require_tls and not redis_url.startswith("rediss://"):
            raise RuntimeError("REDIS_URL must use rediss:// when REDIS_REQUIRE_TLS=true")
        if redis_url.startswith("rediss://") and settings.redis_ssl_ca_certs.strip():
            from pathlib import Path
            if not Path(settings.redis_ssl_ca_certs.strip()).is_file():
                raise RuntimeError("REDIS_SSL_CA_CERTS path does not exist")


@lru_cache
def get_settings() -> Settings:
    return Settings()
