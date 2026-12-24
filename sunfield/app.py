import logging
from typing import Literal

from fastapi import FastAPI, Response, status
from pydantic import BaseModel

from app.db import ping_database
from sunfield.api import router as member_router
from sunfield.config import SunfieldSettings, get_sunfield_settings

logger = logging.getLogger("sunfield")


class HealthResponse(BaseModel):
    status: Literal["ok"]


class ReadyResponse(BaseModel):
    status: Literal["ready", "not ready"]
    database: Literal["up", "down"]


def create_app(settings: SunfieldSettings | None = None) -> FastAPI:
    """Build the Sunfield API. Kept as a factory so tests can pass their own settings."""
    settings = settings or get_sunfield_settings()
    app = FastAPI(
        title="Sunfield ingest-and-merge",
        version="0.1.0",
        docs_url=None,
        redoc_url=None,
    )
    app.state.sunfield_settings = settings
    app.include_router(member_router)

    @app.get("/health", response_model=HealthResponse)
    def health() -> HealthResponse:
        """Liveness: the process is up. Does not touch the database."""
        return HealthResponse(status="ok")

    @app.get("/ready", response_model=ReadyResponse)
    def ready(response: Response) -> ReadyResponse:
        """Readiness: the database answers. Returns 503 otherwise."""
        if ping_database():
            return ReadyResponse(status="ready", database="up")
        logger.warning("readiness failed: database unreachable")
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return ReadyResponse(status="not ready", database="down")

    logger.info("sunfield app created tenant=%s", settings.tenant_id)
    return app


app = create_app()
