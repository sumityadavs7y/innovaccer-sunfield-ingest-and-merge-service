import logging
import time
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, Request, Response, status
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from sunfield.api.admin import router as admin_router
from sunfield.api.members import router as member_router
from sunfield.api.metrics import record_request, render
from sunfield.db.engine import get_session, ping_database
from sunfield.logging_setup import configure_logging
from sunfield.settings import SunfieldSettings, get_sunfield_settings

SessionDep = Annotated[Session, Depends(get_session)]

logger = logging.getLogger("sunfield")
access_log = logging.getLogger("sunfield.access")


class HealthResponse(BaseModel):
    status: Literal["ok"]


class ReadyResponse(BaseModel):
    status: Literal["ready", "not ready"]
    database: Literal["up", "down"]


def create_app(settings: SunfieldSettings | None = None) -> FastAPI:
    """Build the Sunfield API. Kept as a factory so tests can pass their own settings."""
    configure_logging()
    settings = settings or get_sunfield_settings()
    app = FastAPI(
        title="Sunfield ingest-and-merge",
        version="0.1.0",
        docs_url=None,
        redoc_url=None,
    )
    app.state.sunfield_settings = settings
    app.include_router(member_router)
    app.include_router(admin_router)

    @app.middleware("http")
    async def log_request(request: Request, call_next):
        """One line per request: method, route template, status and duration.

        The raw URL, query string, headers and body are never logged. The route template
        has no IDs in it, so the log cannot carry them.
        """
        started = time.perf_counter()
        response = await call_next(request)
        route = request.scope.get("route")
        route_path = route.path if route is not None else "unmatched"
        record_request(request.method, route_path, response.status_code)
        access_log.info(
            "request",
            extra={
                "method": request.method,
                "route": route.path if route is not None else "unmatched",
                "status_code": response.status_code,
                "duration_ms": round((time.perf_counter() - started) * 1000, 1),
            },
        )
        return response

    @app.get("/metrics", response_class=PlainTextResponse)
    def metrics(request: Request, session: SessionDep) -> PlainTextResponse:
        """Prometheus text format. Counts only."""
        slug = request.app.state.sunfield_settings.tenant_id
        return PlainTextResponse(render(session, slug), media_type="text/plain; version=0.0.4")

    @app.get("/health", response_model=HealthResponse)
    def health() -> HealthResponse:
        """Liveness: the process is up. Does not touch the database."""
        return HealthResponse(status="ok")

    @app.get("/ready", response_model=ReadyResponse)
    def ready(response: Response) -> ReadyResponse:
        """Readiness: the database answers. Returns 503 otherwise."""
        if ping_database():
            return ReadyResponse(status="ready", database="up")
        logger.warning("readiness_failed")
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return ReadyResponse(status="not ready", database="down")

    logger.info("app_created")
    return app


app = create_app()
