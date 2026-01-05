"""Application configuration using pydantic-settings."""

from functools import lru_cache
from typing import Optional

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings loaded from environment variables."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",  # Allow extra env vars without validation errors
    )

    # Database
    database_url: str = "postgresql+asyncpg://user:password@localhost:5432/bimmer_scraper"

    # Location Settings
    zip_code: str = "98101"  # Seattle, WA
    search_radius: int = 100

    # Scraper Settings
    scrape_delay_min: float = 1.0
    scrape_delay_max: float = 3.0
    max_concurrent_requests: int = 5
    request_timeout: int = 30

    # Proxy Configuration
    proxy_url: Optional[str] = None

    # Playwright Settings
    playwright_headless: bool = True

    # API Settings
    api_host: str = "0.0.0.0"
    api_port: int = 8000
    debug: bool = False


@lru_cache
def get_settings() -> Settings:
    """Get cached settings instance."""
    return Settings()
