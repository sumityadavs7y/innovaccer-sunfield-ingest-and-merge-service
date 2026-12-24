import json
import shutil
from pathlib import Path

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from sunfield.db.engine import get_engine
from sunfield.db.models import (
    ClaimEvent,
    DeadLetter,
    GoldenMember,
    IdentityLink,
    IngestRun,
    MemberObservation,
    Tenant,
)
from sunfield.domain.identity import resolve_identities
from sunfield.ingest import ingest_directory

ROOT = Path(__file__).resolve().parent.parent
REAL_DATA = ROOT / "data"
VALUE_FIELDS = (
    "first_name",
    "last_name",
    "phone",
    "care_manager",
    "risk_tier",
    "open_gaps",
    "last_contact_at",
    "last_contact_outcome",
    "outreach_consent",
    "deceased_date",
    "source_snapshot_date",
)


@pytest.fixture()
def session():
    with Session(get_engine()) as db:
        yield db


def _snapshot_of_golden(session: Session, tenant_slug: str) -> dict[str, dict]:
    rows = session.scalars(
        select(GoldenMember)
        .join(Tenant, Tenant.id == GoldenMember.tenant_id)
        .where(Tenant.slug == tenant_slug)
    )
    return {row.golden_key: {f: getattr(row, f) for f in VALUE_FIELDS} for row in rows}


def _write_page(folder: Path, snapshot: str, **row_overrides) -> Path:
    """A one-row export for SYN-M-579712 at the given snapshot."""
    folder.mkdir(parents=True, exist_ok=True)
    row = {
        "member_id": "SYN-M-579712",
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
    row.update(row_overrides)
    page = {"snapshot_date": snapshot, "page": 1, "data": [row]}
    path = folder / "members_page_1.json"
    path.write_text(json.dumps(page))
    return folder


def test_reloading_the_real_exports_changes_no_values(session):
    ingest_directory(session, "sunfield", REAL_DATA)
    before = _snapshot_of_golden(session, "sunfield")

    second = ingest_directory(session, "sunfield", REAL_DATA)

    assert second.identity.golden_created == 0
    assert second.identity.golden_updated == 0
    assert _snapshot_of_golden(session, "sunfield") == before
    assert len(before) == 107


def test_the_load_order_of_two_snapshots_does_not_change_the_result(session, tmp_path):
    older = _write_page(tmp_path / "older", "2026-12-01", care_manager="Farouk S.")
    newer = _write_page(tmp_path / "newer", "2026-12-14", care_manager="Chandra P.")

    # Same snapshots, loaded in opposite orders into two tenants.
    ingest_directory(session, "forward", older)
    ingest_directory(session, "forward", newer)
    ingest_directory(session, "backward", newer)
    ingest_directory(session, "backward", older)

    forward = _snapshot_of_golden(session, "forward")
    backward = _snapshot_of_golden(session, "backward")
    assert [v["care_manager"] for v in forward.values()] == ["Chandra P."]
    assert [v["care_manager"] for v in backward.values()] == ["Chandra P."]
    assert list(forward.values()) == list(backward.values())


def test_an_older_snapshot_loaded_last_does_not_overwrite_a_newer_one(session, tmp_path):
    newer = _write_page(tmp_path / "newer", "2026-12-14", care_manager="Chandra P.")
    older = _write_page(tmp_path / "older", "2026-12-01", care_manager="Farouk S.")

    ingest_directory(session, "sunfield", newer)
    result = ingest_directory(session, "sunfield", older)

    assert result.identity.golden_updated == 0
    values = _snapshot_of_golden(session, "sunfield")
    assert [v["care_manager"] for v in values.values()] == ["Chandra P."]


def test_a_later_revocation_updates_the_golden_record(session, tmp_path):
    first = _write_page(tmp_path / "first", "2026-12-01", outreach_consent="granted")
    second = _write_page(tmp_path / "second", "2026-12-14", outreach_consent="revoked")

    ingest_directory(session, "sunfield", first)
    result = ingest_directory(session, "sunfield", second)

    assert result.identity.golden_updated == 1
    assert [v["outreach_consent"] for v in _snapshot_of_golden(session, "sunfield").values()] == [
        "revoked"
    ]


def test_a_later_grant_does_not_undo_a_revocation(session, tmp_path):
    revoked = _write_page(tmp_path / "revoked", "2026-12-01", outreach_consent="revoked")
    granted = _write_page(tmp_path / "granted", "2026-12-14", outreach_consent="granted")

    ingest_directory(session, "sunfield", revoked)
    ingest_directory(session, "sunfield", granted)

    values = _snapshot_of_golden(session, "sunfield")
    assert [v["outreach_consent"] for v in values.values()] == ["revoked"]


def test_resolving_identities_after_a_merge_is_a_no_op(session, tmp_path):
    folder = _write_page(tmp_path / "one", "2026-12-14")
    ingest_directory(session, "sunfield", folder)
    tenant = session.scalar(select(Tenant).where(Tenant.slug == "sunfield"))

    report = resolve_identities(session, tenant, "sunfield")

    assert report.golden_created == 0
    assert report.golden_updated == 0
    assert session.scalar(select(IdentityLink.id).where(IdentityLink.tenant_id == tenant.id))


def _counts(session: Session) -> tuple[int, ...]:
    tables = (MemberObservation, ClaimEvent, DeadLetter, GoldenMember)
    return tuple(session.scalar(select(func.count()).select_from(t)) for t in tables)


def test_a_renamed_copy_of_the_same_bytes_is_skipped(session, tmp_path):
    data = tmp_path / "exports"
    shutil.copytree(REAL_DATA, data)
    ingest_directory(session, "sunfield", data)
    before = _counts(session)

    shutil.copy(data / "members_page_1.json", data / "members_page_1_copy.json")
    result = ingest_directory(session, "sunfield", data)

    assert _counts(session) == before
    copy = [f for f in result.files if f.name == "members_page_1_copy.json"][0]
    assert copy.skipped_unchanged is True


def test_a_reformatted_copy_adds_no_rows_and_is_counted_as_duplicates(session, tmp_path):
    data = tmp_path / "exports"
    shutil.copytree(REAL_DATA, data)
    ingest_directory(session, "sunfield", data)
    before = _counts(session)

    for name in ("members_page_1.json", "members_page_2.json", "recent_claims.json"):
        document = json.loads((data / name).read_text())
        (data / name).write_text(json.dumps(document, indent=4))
    result = ingest_directory(session, "sunfield", data)

    assert _counts(session) == before
    assert result.run.files_loaded == 3  # new bytes, so each file is recorded
    assert result.run.observations_added == 0
    assert result.run.claims_added == 0
    assert result.run.dead_lettered == 0
    assert result.run.duplicates_skipped == 112 + 8
    assert result.run.golden_created == 0
    assert result.run.golden_updated == 0


def test_each_run_is_recorded_and_a_replay_reports_no_changes(session):
    first = ingest_directory(session, "sunfield", REAL_DATA)
    second = ingest_directory(session, "sunfield", REAL_DATA)

    assert first.run.id != second.run.id
    assert first.run.observations_added == 107
    assert second.run.status == "succeeded"
    assert second.run.files_loaded == 0
    assert second.run.files_skipped == 3
    assert second.run.observations_added == 0
    assert second.run.claims_added == 0
    assert second.run.dead_lettered == 0
    assert second.run.golden_created == 0
    assert second.run.golden_updated == 0
    assert session.scalar(select(func.count()).select_from(IngestRun)) == 2


def test_an_unexpected_error_fails_the_run_and_keeps_nothing(session, monkeypatch):
    def explode(*args, **kwargs):
        raise RuntimeError("row value 'SYN-M-579712' must never reach the log")

    monkeypatch.setattr("sunfield.ingest.resolve_identities", explode)

    result = ingest_directory(session, "sunfield", REAL_DATA)

    assert result.run.status == "failed"
    assert result.run.error_code == "internal_error"
    assert _counts(session) == (0, 0, 0, 0)
