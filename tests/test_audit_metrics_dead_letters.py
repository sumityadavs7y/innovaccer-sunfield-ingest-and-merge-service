import json
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from sunfield.app import create_app
from sunfield.db import get_engine
from sunfield.ingest import ingest_directory
from sunfield.metrics import reset_requests
from sunfield.models import MergeAudit
from sunfield.settings import SunfieldSettings

ROOT = Path(__file__).resolve().parent.parent
REAL_DATA = ROOT / "data"
TOKEN = "test-token-stretch-0123456789abcdef"
MEMBER = "SYN-M-579712"


def _write_page(folder: Path, snapshot: str, **overrides) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    row = {
        "member_id": MEMBER,
        "first_name": "Thanh",
        "last_name": "Ellsworth",
        "sex": "M",
        "birth_year": 1972,
        "preferred_language": "en",
        "phone": "(909) 555-0180",
        "care_manager": "Chandra P.",
        "risk_tier": 1,
        "open_gaps": ["CBP", "GSD"],
        "last_contact_at": None,
        "last_contact_outcome": None,
        "outreach_consent": "granted",
        "deceased_date": None,
    }
    row.update(overrides)
    (folder / "members_page_1.json").write_text(
        json.dumps({"snapshot_date": snapshot, "page": 1, "data": [row]})
    )
    return folder


@pytest.fixture()
def client(migrated_database: None) -> TestClient:
    reset_requests()
    return TestClient(create_app(SunfieldSettings(_env_file=None, api_tokens=[TOKEN])))


# Merge audit trail


def test_creating_members_writes_one_created_entry_each(migrated_database):
    with Session(get_engine()) as session:
        ingest_directory(session, "sunfield", REAL_DATA)
        created = session.scalars(select(MergeAudit).where(MergeAudit.change == "created")).all()
    assert len(created) == 107


def test_a_changed_field_is_audited_by_fingerprint_only(migrated_database, tmp_path):
    with Session(get_engine()) as session:
        ingest_directory(session, "sunfield", _write_page(tmp_path / "old", "2026-12-01"))
        ingest_directory(
            session,
            "sunfield",
            _write_page(tmp_path / "new", "2026-12-14", first_name="Thanh Q"),
        )
        updates = session.scalars(select(MergeAudit).where(MergeAudit.change == "updated")).all()

    # The name and the snapshot it came from both changed; nothing else did.
    assert {u.field for u in updates} == {"first_name", "source_snapshot_date"}
    for change in updates:
        assert change.before_hash != change.after_hash
        assert len(change.before_hash) == 64 and len(change.after_hash) == 64
        assert change.snapshot_date.isoformat() == "2026-12-14"


def test_reloading_unchanged_data_adds_no_audit_entries(migrated_database):
    with Session(get_engine()) as session:
        ingest_directory(session, "sunfield", REAL_DATA)
        before = len(session.scalars(select(MergeAudit)).all())
        ingest_directory(session, "sunfield", REAL_DATA)
        after = len(session.scalars(select(MergeAudit)).all())
    assert after == before


def test_the_audit_endpoint_never_returns_values(client, migrated_database, tmp_path):
    with Session(get_engine()) as session:
        ingest_directory(session, "sunfield", _write_page(tmp_path / "old", "2026-12-01"))
        ingest_directory(
            session,
            "sunfield",
            _write_page(tmp_path / "new", "2026-12-14", first_name="Thanh Q"),
        )

    response = client.get("/admin/audit", params={"limit": 50})

    assert response.status_code == 200
    text = response.text
    assert "first_name" in text
    assert "Thanh" not in text
    assert "Ellsworth" not in text
    assert all("before_hash" in row for row in response.json())


# Metrics


def test_metrics_count_requests_by_route_template(client):
    client.get("/health")
    client.get("/v1/members/lookup")
    client.get("/v1/members/SYN-M-579712")

    text = client.get("/metrics").text

    assert 'sunfield_http_requests_total{method="GET",route="/health",status="200"} 1' in text
    assert 'route="/v1/members/{member_id}"' not in text
    assert 'route="unmatched",status="404"' in text
    assert "SYN-M-579712" not in text


def test_metrics_gauges_match_the_database(client, migrated_database):
    with Session(get_engine()) as session:
        ingest_directory(session, "sunfield", REAL_DATA)

    text = client.get("/metrics").text

    assert "\nsunfield_golden_members 107\n" in text
    assert "\nsunfield_outreach_eligible 23\n" in text
    assert "\nsunfield_dead_letters 5\n" in text
    assert "\nsunfield_last_ingest_failed 0\n" in text


def test_metrics_contain_no_member_data(client, migrated_database):
    with Session(get_engine()) as session:
        ingest_directory(session, "sunfield", REAL_DATA)
    client.get("/v1/members", headers={"Authorization": f"Bearer {TOKEN}"})

    text = client.get("/metrics").text

    assert not re.search(r"SYN-M-\d", text)
    assert "Chandra" not in text
    assert "555-0180" not in text


# Dead-letter review


def test_dead_letter_review_lists_reason_and_position_without_payloads(client, migrated_database):
    with Session(get_engine()) as session:
        ingest_directory(session, "sunfield", REAL_DATA)

    response = client.get("/admin/dead-letters", params={"limit": 50})

    assert response.status_code == 200
    rows = response.json()
    assert len(rows) == 5
    assert {row["reason"] for row in rows} == {"invalid_phone"}
    assert set(rows[0]) == {"id", "reason", "position", "source_file", "created_at"}
    assert "payload" not in response.text
    assert not re.search(r"\(\d{3}\) \d{3}-\d{4}|\b\d{10}\b", response.text)


def test_dead_letter_review_rejects_a_large_limit(client):
    assert client.get("/admin/dead-letters", params={"limit": 500}).status_code == 422
