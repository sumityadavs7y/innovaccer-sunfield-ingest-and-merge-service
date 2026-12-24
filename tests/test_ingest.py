import json
import shutil
from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db import get_engine
from sunfield.ingest import ingest_directory
from sunfield.models import (
    ClaimEvent,
    DeadLetter,
    GoldenMember,
    IdentityLink,
    IngestRun,
    MemberObservation,
    Outcome,
    SourceFile,
    Tenant,
)

ROOT = Path(__file__).resolve().parent.parent
REAL_DATA = ROOT / "data"


@pytest.fixture(autouse=True)
def clean_sunfield_tables(migrated_database: None) -> Iterator[None]:
    yield
    with Session(get_engine()) as session:
        for model in (
            DeadLetter,
            ClaimEvent,
            Outcome,
            IdentityLink,
            GoldenMember,
            MemberObservation,
            SourceFile,
            IngestRun,
            Tenant,
        ):
            session.query(model).delete()
        session.commit()


@pytest.fixture()
def session() -> Iterator[Session]:
    with Session(get_engine()) as db:
        yield db


def _count(session: Session, model, **filters) -> int:
    query = select(func.count()).select_from(model)
    for name, value in filters.items():
        query = query.where(getattr(model, name) == value)
    return session.scalar(query)


def _copy_real_data(target: Path) -> Path:
    target.mkdir(parents=True, exist_ok=True)
    for path in REAL_DATA.glob("*.json"):
        shutil.copy(path, target / path.name)
    return target


def test_real_exports_load_with_the_expected_counts(session):
    result = ingest_directory(session, "sunfield", REAL_DATA)

    assert result.run.status == "succeeded"
    assert result.run.members_seen == 107
    assert result.run.claims_seen == 8
    assert result.run.rejected == 5
    assert _count(session, MemberObservation) == 107
    assert _count(session, ClaimEvent) == 8
    assert _count(session, DeadLetter) == 5


def test_the_five_bad_phone_rows_are_dead_lettered_with_their_positions(session):
    ingest_directory(session, "sunfield", REAL_DATA)

    letters = session.scalars(select(DeadLetter).order_by(DeadLetter.position)).all()
    assert {letter.reason for letter in letters} == {"invalid_phone"}
    payload_ids = {letter.payload["member_id"] for letter in letters}
    assert payload_ids == {
        "SYN-M-259723",
        "SYN-M-782304",
        "SYN-M-356340",
        "SYN-M-566905",
        "SYN-M-593721",
    }
    assert all(letter.position >= 1 for letter in letters)


def test_both_member_pages_and_the_claims_file_are_recorded(session):
    result = ingest_directory(session, "sunfield", REAL_DATA)

    names = {report.name: report for report in result.files}
    assert set(names) == {"members_page_1.json", "members_page_2.json", "recent_claims.json"}
    for report in result.files:
        assert (
            report.accepted + report.rejected
            == {
                "members_page_1.json": 100,
                "members_page_2.json": 12,
                "recent_claims.json": 8,
            }[report.name]
        )
    stored = {source.name: source.record_count for source in session.scalars(select(SourceFile))}
    assert stored == {
        "members_page_1.json": 100,
        "members_page_2.json": 12,
        "recent_claims.json": 8,
    }


def test_loading_the_same_files_again_adds_nothing(session):
    ingest_directory(session, "sunfield", REAL_DATA)
    before = (
        _count(session, MemberObservation),
        _count(session, ClaimEvent),
        _count(session, DeadLetter),
        _count(session, SourceFile),
    )

    second = ingest_directory(session, "sunfield", REAL_DATA)

    after = (
        _count(session, MemberObservation),
        _count(session, ClaimEvent),
        _count(session, DeadLetter),
        _count(session, SourceFile),
    )
    assert after == before
    assert second.run.status == "succeeded"
    assert all(report.skipped_unchanged for report in second.files)


def test_a_changed_file_is_loaded_as_a_new_source(session, tmp_path):
    data = _copy_real_data(tmp_path / "exports")
    ingest_directory(session, "sunfield", data)

    page = json.loads((data / "members_page_2.json").read_text())
    page["data"] = page["data"][:3]
    (data / "members_page_2.json").write_text(json.dumps(page))
    result = ingest_directory(session, "sunfield", data)

    page_two = [r for r in result.files if r.name == "members_page_2.json"][0]
    assert page_two.skipped_unchanged is False
    assert _count(session, SourceFile, name="members_page_2.json") == 2


def test_an_unreadable_file_fails_the_run_and_stores_no_rows(session, tmp_path):
    data = tmp_path / "broken"
    data.mkdir()
    (data / "members_page_1.json").write_text("{not json")

    result = ingest_directory(session, "sunfield", data)

    assert result.run.status == "failed"
    assert result.run.error_code == "file_not_json"
    assert _count(session, SourceFile) == 0
    assert _count(session, MemberObservation) == 0


def test_a_file_without_a_data_list_fails_the_run(session, tmp_path):
    data = tmp_path / "wrong-shape"
    data.mkdir()
    (data / "members_page_1.json").write_text(json.dumps({"snapshot_date": "2026-12-14"}))

    result = ingest_directory(session, "sunfield", data)

    assert result.run.status == "failed"
    assert result.run.error_code == "file_structure_invalid"


def test_a_repeated_claim_is_dead_lettered_not_stored_twice(session, tmp_path):
    data = tmp_path / "claims"
    data.mkdir()
    row = {
        "member_id": "SYN-M-763800",
        "code": "GSD",
        "service_date": "2026-12-18",
        "received_date": "2026-12-20",
        "note": "closes_gap",
    }
    (data / "recent_claims.json").write_text(json.dumps({"data": [row, row]}))

    result = ingest_directory(session, "sunfield", data)

    assert result.run.claims_seen == 1
    assert _count(session, ClaimEvent) == 1
    reasons = [letter.reason for letter in session.scalars(select(DeadLetter))]
    assert reasons == ["duplicate_claim"]


def test_one_tenant_never_sees_another_tenants_rows(session):
    ingest_directory(session, "sunfield", REAL_DATA)
    ingest_directory(session, "other-plan", REAL_DATA)

    sunfield = session.scalar(select(Tenant).where(Tenant.slug == "sunfield"))
    other = session.scalar(select(Tenant).where(Tenant.slug == "other-plan"))
    assert _count(session, MemberObservation, tenant_id=sunfield.id) == 107
    assert _count(session, MemberObservation, tenant_id=other.id) == 107
    assert _count(session, DeadLetter, tenant_id=sunfield.id) == 5
    assert _count(session, DeadLetter, tenant_id=other.id) == 5
