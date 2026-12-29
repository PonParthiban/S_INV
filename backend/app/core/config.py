from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "Smart Pantry API"
    database_url: str = "postgresql+psycopg://smart_pantry:smart_pantry_dev@localhost:5432/smart_pantry"
    db_pool_size: int = 5
    db_max_overflow: int = 10
    db_pool_timeout: int = 30
    db_pool_recycle: int = 1800
    secret_key: str = ""
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 60
    cors_origins: str = "http://localhost:5173"

    # Document scanner settings
    document_storage_dir: str = "uploads"
    document_max_file_size_mb: int = 10
    document_max_pdf_pages: int = 5
    tesseract_cmd: str = ""
    ai_extraction_provider: str = ""
    ai_extraction_api_key: str = ""

    @property
    def cors_origins_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
