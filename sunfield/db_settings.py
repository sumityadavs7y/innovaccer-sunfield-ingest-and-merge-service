from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class DatabaseSettings(BaseSettings):
    """Database settings, read from environment variables (or .env locally)."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_env: str = Field(default="development", pattern="^(development|test|production)$")
    database_url: str = Field(
        default="postgresql+psycopg://hello:hello@localhost:5432/hello",
        description="SQLAlchemy URL. Production uses PostgreSQL.",
    )
    log_level: str = "INFO"


@lru_cache
def get_settings() -> DatabaseSettings:
    return DatabaseSettings()
