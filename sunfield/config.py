from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class SunfieldSettings(BaseSettings):
    """Sunfield-specific configuration. Database settings live in app.config.

    Read from environment variables (or .env locally): TENANT_ID and DATA_DIR.
    """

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


@lru_cache
def get_sunfield_settings() -> SunfieldSettings:
    return SunfieldSettings()
