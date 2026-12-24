import logging
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import Depends, FastAPI, Query, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_session, ping_database
from app.models import Greeting
from app.schemas import (
    GreetingIn,
    GreetingOut,
    HealthResponse,
    HelloResponse,
    ReadyResponse,
)

logging.basicConfig(level=get_settings().log_level)
logger = logging.getLogger("hello")

SessionDep = Annotated[Session, Depends(get_session)]


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("starting app env=%s", get_settings().app_env)
    yield
    logger.info("stopping app")


app = FastAPI(
    title="Hello API",
    version="1.0.0",
    lifespan=lifespan,
    docs_url="/docs" if get_settings().app_env != "production" else None,
    redoc_url=None,
)


@app.get("/", response_model=HelloResponse)
def hello_world() -> HelloResponse:
    return HelloResponse(message="Hello, World!")


@app.get("/health", response_model=HealthResponse)
def health() -> HealthResponse:
    """Liveness: the process is up. Does not touch the database."""
    return HealthResponse(status="ok")


@app.get("/ready", response_model=ReadyResponse)
def ready(response: Response) -> ReadyResponse:
    """Readiness: the app can serve traffic, including a working database."""
    if ping_database():
        return ReadyResponse(status="ready", database="up")
    response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return ReadyResponse(status="not ready", database="down")


@app.post("/greetings", response_model=GreetingOut, status_code=status.HTTP_201_CREATED)
def create_greeting(payload: GreetingIn, session: SessionDep) -> Greeting:
    greeting = Greeting(name=payload.name.strip())
    session.add(greeting)
    session.commit()
    session.refresh(greeting)
    return greeting


@app.get("/greetings", response_model=list[GreetingOut])
def list_greetings(
    session: SessionDep,
    limit: int = Query(default=20, ge=1, le=100),
) -> list[Greeting]:
    rows = session.scalars(select(Greeting).order_by(Greeting.id.desc()).limit(limit))
    return list(rows)
