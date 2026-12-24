"""Another tenant's data must never show up in any Sunfield endpoint, page or metric."""

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from sunfield.api.app import create_app
from sunfield.db.engine import get_engine
from sunfield.ingest import ingest_directory
from sunfield.settings import SunfieldSettings
from tests.factories import REPO_ROOT

ROOT = REPO_ROOT
REAL_DATA = ROOT / "data"
TOKEN = "test-token-isolation-0123456789abcdef"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
OTHER_MEMBER = "SYN-M-900001"
OTHER_BAD = "SYN-M-900002"


def _other_tenant_export(folder: Path) -> Path:
    """Two rows for another tenant: one eligible member on a worklist, one bad phone."""
    folder.mkdir(parents=True, exist_ok=True)
    base = {
        "first_name": "Other",
        "last_name": "Tenant",
        "sex": "F",
        "birth_year": 1960,
        "preferred_language": "en",
        "care_manager": "Chandra P.",
        "risk_tier": 4,
        "open_gaps": ["CBP"],
        "last_contact_at": None,
        "last_contact_outcome": None,
        "outreach_consent": "granted",
        "deceased_date": None,
    }
    good = {**base, "member_id": OTHER_MEMBER, "phone": "(909) 555-0199"}
    bad = {**base, "member_id": OTHER_BAD, "phone": "123"}
    page = {"snapshot_date": "2026-12-14", "page": 1, "data": [good, bad]}
    (folder / "members_page_1.json").write_text(json.dumps(page))
    return folder


@pytest.fixture()
def tenants(migrated_database, tmp_path):
    """Load the real Sunfield exports first, then the other tenant, so its rows are the newest."""
    with Session(get_engine()) as session:
        ingest_directory(session, "sunfield", REAL_DATA)
        ingest_directory(session, "other-plan", _other_tenant_export(tmp_path / "other"))
    return TestClient(create_app(SunfieldSettings(_env_file=None, api_tokens=[TOKEN])))


def test_lookup_cannot_see_another_tenants_member(tenants):
    response = tenants.post("/v1/members/lookup", json={"member_id": OTHER_MEMBER}, headers=AUTH)
    assert response.status_code == 404


def test_search_and_worklist_leave_out_another_tenants_members(tenants):
    search = tenants.get(
        "/v1/members", params={"care_manager": "Chandra P.", "limit": 200}, headers=AUTH
    ).json()
    worklist = tenants.get(
        "/v1/worklist", params={"care_manager": "Chandra P."}, headers=AUTH
    ).json()

    found = {item["member_id"] for item in search["items"]}
    ranked = {entry["member"]["member_id"] for entry in worklist["items"]}
    assert OTHER_MEMBER not in found and OTHER_BAD not in found
    assert OTHER_MEMBER not in ranked


def test_admin_status_counts_only_sunfield(tenants):
    body = tenants.get("/admin/status").json()

    assert body["tenant"] == "sunfield"
    assert body["counts"]["golden_members"] == 107
    assert body["counts"]["dead_letters"] == 5
    assert body["counts"]["dead_letters_by_reason"] == {"invalid_phone": 5}
    assert len(body["runs"]) == 1
    assert "other-plan" not in tenants.get("/admin").text


def test_dead_letter_review_lists_only_sunfield_rows(tenants):
    rows = tenants.get("/admin/dead-letters", params={"limit": 100}).json()

    assert len(rows) == 5
    assert all(row["reason"] == "invalid_phone" for row in rows)


def test_audit_trail_has_only_sunfield_changes(tenants, migrated_database):
    # The other tenant loaded last, so its audit rows are the newest. None may be listed.
    from sqlalchemy import select

    from sunfield.db.models import GoldenMember, Tenant

    with Session(get_engine()) as session:
        other_golden_ids = set(
            session.scalars(
                select(GoldenMember.id)
                .join(Tenant, Tenant.id == GoldenMember.tenant_id)
                .where(Tenant.slug == "other-plan")
            )
        )
    assert other_golden_ids

    rows = tenants.get("/admin/audit", params={"limit": 100}).json()

    assert len(rows) == 100
    assert not {row["golden_member_id"] for row in rows} & other_golden_ids


def test_metrics_count_only_sunfield(tenants):
    text = tenants.get("/metrics").text

    assert "\nsunfield_golden_members 107\n" in text
    assert "\nsunfield_dead_letters 5\n" in text
    assert OTHER_MEMBER not in text and "other-plan" not in text
