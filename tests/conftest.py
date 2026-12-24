import os
import subprocess
import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

ROOT = Path(__file__).resolve().parent.parent
TEST_DB_URL = os.environ.get("TEST_DATABASE_URL", f"sqlite:///{ROOT / 'test.db'}")

# Configure before importing the app: settings and engines are read on first use.
os.environ["DATABASE_URL"] = TEST_DB_URL
os.environ["APP_ENV"] = "test"

from sunfield.api.app import create_app  # noqa: E402
from sunfield.db.engine import Base, get_engine  # noqa: E402
from sunfield.settings import SunfieldSettings  # noqa: E402


@pytest.fixture(scope="session", autouse=True)
def migrated_database() -> Iterator[None]:
    """Build the schema with the real Alembic migrations, not create_all."""
    engine = get_engine()
    Base.metadata.drop_all(engine)
    with engine.begin() as conn:
        conn.exec_driver_sql("DROP TABLE IF EXISTS alembic_version")
    subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=ROOT,
        check=True,
        env={**os.environ},
    )
    yield
    Base.metadata.drop_all(engine)


@pytest.fixture(autouse=True)
def clean_sunfield_tables(migrated_database: None) -> Iterator[None]:
    """Empty the Sunfield tables after every test, children before parents."""
    yield
    from sunfield.db.models import (
        ClaimEvent,
        DeadLetter,
        GapClosure,
        GoldenMember,
        IdentityLink,
        IngestRun,
        MemberObservation,
        MergeAudit,
        Outcome,
        SourceFile,
        Tenant,
    )

    with get_engine().begin() as conn:
        for model in (
            MergeAudit,
            DeadLetter,
            GapClosure,
            ClaimEvent,
            Outcome,
            IdentityLink,
            GoldenMember,
            MemberObservation,
            SourceFile,
            IngestRun,
            Tenant,
        ):
            conn.execute(model.__table__.delete())


@pytest.fixture()
def make_client() -> Callable[..., TestClient]:
    """Build an API test client for one bearer token. Each test file shares this one helper."""

    def _make(token: str, **settings_overrides: Any) -> TestClient:
        settings = SunfieldSettings(_env_file=None, api_tokens=[token], **settings_overrides)
        return TestClient(create_app(settings))

    return _make


@pytest.fixture()
def session() -> Iterator[Session]:
    """A database session for one test. Rows are cleaned up by clean_sunfield_tables."""
    with Session(get_engine()) as db:
        yield db
