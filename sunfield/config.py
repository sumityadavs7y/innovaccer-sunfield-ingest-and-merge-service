from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class SunfieldSettings(BaseSettings):
    """Sunfield-specific configuration. Database settings live in app.config.

    Read from environment variables (or .env locally): TENANT_ID, DATA_DIR and TENANT_TOKENS.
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
    tenant_tokens: dict[str, str] = Field(
        default_factory=dict,
        description=(
            "JSON map of bearer token to tenant slug, e.g. "
            '{"<random-token>": "sunfield"}. Empty means no one can call the API.'
        ),
    )


@lru_cache
def get_sunfield_settings() -> SunfieldSettings:
    return SunfieldSettings()
