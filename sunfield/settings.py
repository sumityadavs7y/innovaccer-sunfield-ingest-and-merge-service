"""All configuration, read from environment variables (or .env locally).

DatabaseSettings: the SQLAlchemy URL and log level. Used by the engine and by Alembic.
SunfieldSettings: the tenant, the data folder and the API tokens. Used by the app and ingest.
"""

from datetime import date
from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class DatabaseSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_env: str = Field(default="development", pattern="^(development|test|production)$")
    database_url: str = Field(
        default="postgresql+psycopg://hello:hello@localhost:5432/hello",
        description="SQLAlchemy URL. Production uses PostgreSQL.",
    )
    log_level: str = "INFO"


class SunfieldSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    tenant_id: str = Field(
        default="sunfield",
        pattern=r"^[a-z0-9][a-z0-9-]{0,62}$",
        description="The one tenant this deployment serves. Every query is scoped to it.",
    )
    data_dir: Path = Field(
        default=Path("data"),
        description="Folder holding the Sunfield export files for ingest.",
    )
    api_tokens: list[str] = Field(
        default_factory=list,
        description=(
            'JSON list of bearer tokens allowed to call the API, e.g. ["<random-token>"]. '
            "Empty means no one can call it. Every valid token reads the default tenant."
        ),
    )
    measure_year_end: dict[str, date] = Field(
        default_factory=lambda: {"GSD": date(2026, 12, 31), "CBP": date(2026, 12, 31)},
        description=(
            'Year-end date per measure, as JSON, e.g. {"GSD": "2026-12-31"}. '
            "Update each measure year. Measures not listed count as outside the window."
        ),
    )
    window_days: int = Field(
        default=30,
        ge=1,
        description="A gap counts as in-window when its measure ends within this many days.",
    )
    today_weighting: bool = Field(
        default=True,
        description=(
            "Turn the in-window weighting on or off in Today's 20. Off counts every gap as 1."
        ),
    )
    in_window_weight: float = Field(
        default=1.5, ge=1.0, description="Weight of an in-window gap in Today's 20."
    )
    never_contacted_weeks: float = Field(
        default=52.0, ge=0, description="Staleness, in weeks, for a member never contacted."
    )


@lru_cache
def get_database_settings() -> DatabaseSettings:
    return DatabaseSettings()


@lru_cache
def get_sunfield_settings() -> SunfieldSettings:
    return SunfieldSettings()
