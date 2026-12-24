from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from sunfield.api.app import create_app
from sunfield.settings import SunfieldSettings


@pytest.fixture()
def sunfield_client(migrated_database: None) -> TestClient:
    return TestClient(create_app())


def test_health_is_liveness_only(sunfield_client):
    response = sunfield_client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_ready_reports_database_up(sunfield_client):
    response = sunfield_client.get("/ready")
    assert response.status_code == 200
    assert response.json() == {"status": "ready", "database": "up"}


def test_docs_are_not_served(sunfield_client):
    assert sunfield_client.get("/docs").status_code == 404


def test_unknown_route_returns_404(sunfield_client):
    assert sunfield_client.get("/v1/does-not-exist").status_code == 404


def test_settings_defaults(monkeypatch):
    monkeypatch.delenv("TENANT_ID", raising=False)
    monkeypatch.delenv("DATA_DIR", raising=False)
    settings = SunfieldSettings(_env_file=None)
    assert settings.tenant_id == "sunfield"
    assert settings.data_dir == Path("data")


def test_settings_read_from_environment(monkeypatch):
    monkeypatch.setenv("TENANT_ID", "acme-plan")
    monkeypatch.setenv("DATA_DIR", "/srv/exports")
    settings = SunfieldSettings(_env_file=None)
    assert settings.tenant_id == "acme-plan"
    assert settings.data_dir == Path("/srv/exports")


@pytest.mark.parametrize("bad", ["", "Sunfield", "has space", "-leading", "x" * 64])
def test_tenant_id_must_be_a_safe_slug(monkeypatch, bad):
    monkeypatch.setenv("TENANT_ID", bad)
    with pytest.raises(ValidationError):
        SunfieldSettings(_env_file=None)
