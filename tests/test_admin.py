import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from sunfield.app import create_app
from sunfield.db import get_engine
from sunfield.ingest import ingest_directory
from sunfield.settings import SunfieldSettings

ROOT = Path(__file__).resolve().parent.parent
REAL_DATA = ROOT / "data"


@pytest.fixture()
def client(migrated_database: None) -> TestClient:
    settings = SunfieldSettings(_env_file=None, api_tokens=["test-token-admin-0123456789abcdef"])
    return TestClient(create_app(settings))


def _ingest(path: Path) -> None:
    with Session(get_engine()) as session:
        ingest_directory(session, "sunfield", path)


def test_before_any_ingest_the_status_is_empty(client):
    response = client.get("/admin/status")

    assert response.status_code == 200
    body = response.json()
    assert body["tenant"] is None
    assert body["runs"] == []
    assert body["counts"]["golden_members"] == 0
    assert body["counts"]["dead_letters"] == 0


def test_the_status_needs_no_token(client):
    assert client.get("/admin/status").status_code == 200
    assert client.get("/admin").status_code == 200


def test_counts_match_the_loaded_exports(client):
    _ingest(REAL_DATA)

    counts = client.get("/admin/status").json()["counts"]

    assert counts["source_files"] == 3
    assert counts["member_observations"] == 107
    assert counts["claim_events"] == 8
    assert counts["golden_members"] == 107
    assert counts["outreach_eligible"] == 23
    assert counts["identity_links"] == 107
    assert counts["gap_closures"] == 4
    assert counts["dead_letters"] == 5
    assert counts["dead_letters_by_reason"] == {"invalid_phone": 5}


def test_the_latest_run_is_listed_first_with_what_it_changed(client):
    _ingest(REAL_DATA)
    _ingest(REAL_DATA)

    runs = client.get("/admin/status").json()["runs"]

    assert len(runs) == 2
    assert runs[0]["run_id"] > runs[1]["run_id"]
    assert runs[0]["status"] == "succeeded"
    assert runs[0]["files_skipped"] == 3
    assert runs[0]["observations_added"] == 0
    assert runs[1]["observations_added"] == 107
    assert runs[1]["golden_created"] == 107


def test_a_failed_run_shows_its_sanitized_error_code(client, tmp_path):
    broken = tmp_path / "broken"
    broken.mkdir()
    (broken / "members_page_1.json").write_text("{not json")
    _ingest(broken)

    run = client.get("/admin/status").json()["runs"][0]

    assert run["status"] == "failed"
    assert run["error_code"] == "file_not_json"


def test_the_page_shows_counts_and_runs_as_html(client):
    _ingest(REAL_DATA)

    response = client.get("/admin")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert "Sunfield ingest status" in response.text
    assert "invalid_phone" in response.text
    assert ">107<" in response.text


def test_the_page_and_status_contain_no_member_data(client):
    _ingest(REAL_DATA)

    page = client.get("/admin").text
    status = client.get("/admin/status").text

    for text in (page, status):
        assert "SYN-M-" not in text
        assert "Ellsworth" not in text
        assert "555-0180" not in text


def test_dead_letter_payloads_are_not_exposed(client):
    _ingest(REAL_DATA)
    body = client.get("/admin/status").json()
    assert set(body["counts"]) == {
        "source_files",
        "member_observations",
        "claim_events",
        "golden_members",
        "outreach_eligible",
        "identity_links",
        "gap_closures",
        "dead_letters",
        "dead_letters_by_reason",
    }
    assert "payload" not in json.dumps(body)
