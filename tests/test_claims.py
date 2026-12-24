import json
import shutil
from datetime import date
from pathlib import Path

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from sunfield.db.engine import get_engine
from sunfield.db.models import GapClosure, GoldenMember, IdentityLink, Tenant
from sunfield.domain.claims import ClaimFact, apply_closures, closing_claims
from sunfield.ingest import ingest_directory

ROOT = Path(__file__).resolve().parent.parent
REAL_DATA = ROOT / "data"
SNAPSHOT = date(2026, 12, 14)


def fact(claim_id, code, note, service, member="SYN-M-1", content_hash=None):
    return ClaimFact(
        claim_id=claim_id,
        member_key=member,
        code=code,
        note=note,
        service_date=service,
        content_hash=content_hash or f"{claim_id:064d}",
    )


# Pure rules


def test_a_gap_closing_claim_after_the_snapshot_closes_its_gap():
    closing = closing_claims([fact(1, "GSD", "closes_gap", date(2026, 12, 18))], SNAPSHOT)
    assert set(closing) == {"GSD"}


def test_a_gap_closing_claim_on_or_before_the_snapshot_does_not_count():
    facts = [
        fact(1, "GSD", "closes_gap", date(2026, 12, 14)),
        fact(2, "CBP", "closes_gap", date(2026, 11, 2)),
    ]
    assert closing_claims(facts, SNAPSHOT) == {}


@pytest.mark.parametrize("code", ["FLU", "A1C-LAB", "AWV"])
def test_informational_claims_never_close_anything(code):
    closing = closing_claims([fact(1, code, "informational", date(2026, 12, 18))], SNAPSHOT)
    assert closing == {}


def test_the_earliest_qualifying_claim_is_the_one_recorded():
    later = fact(1, "GSD", "closes_gap", date(2026, 12, 20), content_hash="a" * 64)
    earlier = fact(2, "GSD", "closes_gap", date(2026, 12, 17), content_hash="b" * 64)
    assert closing_claims([later, earlier], SNAPSHOT)["GSD"].claim_id == 2


def test_a_tie_on_service_date_is_broken_by_content_hash():
    low = fact(1, "CBP", "closes_gap", date(2026, 12, 18), content_hash="a" * 64)
    high = fact(2, "CBP", "closes_gap", date(2026, 12, 18), content_hash="f" * 64)
    assert closing_claims([high, low], SNAPSHOT)["CBP"].claim_id == 1
    assert closing_claims([low, high], SNAPSHOT)["CBP"].claim_id == 1


def test_a_closure_removes_only_the_matching_gap():
    closing = {"GSD": fact(1, "GSD", "closes_gap", date(2026, 12, 18))}
    remaining, closed = apply_closures(["CBP", "GSD"], closing)
    assert remaining == ["CBP"]
    assert set(closed) == {"GSD"}


def test_a_closure_for_a_gap_the_member_does_not_have_changes_nothing():
    closing = {"GSD": fact(1, "GSD", "closes_gap", date(2026, 12, 18))}
    remaining, closed = apply_closures(["CBP"], closing)
    assert remaining == ["CBP"]
    assert closed == {}


# Against the database


@pytest.fixture()
def session() -> Session:
    with Session(get_engine()) as db:
        yield db


def _gaps(session: Session, tenant_slug: str, source_key: str) -> list[str]:
    member = session.scalar(
        select(GoldenMember)
        .join(IdentityLink, IdentityLink.golden_member_id == GoldenMember.id)
        .join(Tenant, Tenant.id == IdentityLink.tenant_id)
        .where(Tenant.slug == tenant_slug, IdentityLink.source_key == source_key)
    )
    return member.open_gaps


def _with_extra_claims(folder: Path, extra: list[dict]) -> Path:
    shutil.copytree(REAL_DATA, folder)
    claims = json.loads((folder / "recent_claims.json").read_text())
    claims["data"].extend(extra)
    (folder / "recent_claims.json").write_text(json.dumps(claims))
    return folder


def test_the_real_gap_closing_claims_close_four_gaps(session):
    result = ingest_directory(session, "sunfield", REAL_DATA)

    assert session.scalar(select(func.count()).select_from(GapClosure)) == 4
    assert result.identity.gap_closures_changed == 4
    assert _gaps(session, "sunfield", "SYN-M-763800") == ["CBP"]
    assert _gaps(session, "sunfield", "SYN-M-399652") == ["CBP"]
    assert _gaps(session, "sunfield", "SYN-M-239119") == []
    assert _gaps(session, "sunfield", "SYN-M-774828") == []


def test_informational_claims_leave_their_members_gaps_alone(session):
    ingest_directory(session, "sunfield", REAL_DATA)

    assert _gaps(session, "sunfield", "SYN-M-195410") == ["CBP"]  # FLU
    assert _gaps(session, "sunfield", "SYN-M-852445") == ["CBP"]  # A1C-LAB
    assert _gaps(session, "sunfield", "SYN-M-592392") == ["CBP", "GSD"]  # A1C-LAB
    assert _gaps(session, "sunfield", "SYN-M-408356") == ["CBP", "GSD"]  # AWV


def test_the_open_gap_total_drops_by_the_number_of_closures(session):
    ingest_directory(session, "sunfield", REAL_DATA)

    gaps = session.scalars(
        select(GoldenMember.open_gaps)
        .join(IdentityLink, IdentityLink.golden_member_id == GoldenMember.id)
        .join(Tenant, Tenant.id == IdentityLink.tenant_id)
        .where(Tenant.slug == "sunfield")
    ).all()
    # Gaps on accepted members in the export, before claims. The five dead-lettered
    # rows are not golden members, so their gaps are not counted.
    rows = json.loads((REAL_DATA / "members_page_1.json").read_text())["data"]
    rows += json.loads((REAL_DATA / "members_page_2.json").read_text())["data"]
    bad_phones = {"SYN-M-259723", "SYN-M-782304", "SYN-M-356340", "SYN-M-566905", "SYN-M-593721"}
    before = sum(len(r["open_gaps"]) for r in rows if r["member_id"] not in bad_phones)
    assert sum(len(g) for g in gaps) == before - 4


def test_a_claim_before_the_snapshot_does_not_close_a_gap(session, tmp_path):
    data = _with_extra_claims(
        tmp_path / "early",
        [
            {
                "member_id": "SYN-M-195410",
                "code": "CBP",
                "service_date": "2026-11-01",
                "received_date": "2026-11-03",
                "note": "closes_gap",
            }
        ],
    )

    ingest_directory(session, "sunfield", data)

    assert _gaps(session, "sunfield", "SYN-M-195410") == ["CBP"]


def test_a_closure_for_a_gap_the_member_does_not_have_is_ignored(session, tmp_path):
    data = _with_extra_claims(
        tmp_path / "wrong-gap",
        [
            {
                "member_id": "SYN-M-195410",
                "code": "GSD",
                "service_date": "2026-12-18",
                "received_date": "2026-12-20",
                "note": "closes_gap",
            }
        ],
    )

    result = ingest_directory(session, "sunfield", data)

    assert _gaps(session, "sunfield", "SYN-M-195410") == ["CBP"]
    assert result.run.dead_lettered == 5  # the same five bad phones, nothing new


def test_an_informational_claim_with_a_gap_code_still_changes_nothing(session, tmp_path):
    data = _with_extra_claims(
        tmp_path / "info-gap",
        [
            {
                "member_id": "SYN-M-195410",
                "code": "CBP",
                "service_date": "2026-12-18",
                "received_date": "2026-12-20",
                "note": "informational",
            }
        ],
    )

    ingest_directory(session, "sunfield", data)

    assert _gaps(session, "sunfield", "SYN-M-195410") == ["CBP"]


def test_reloading_keeps_the_same_closures(session):
    ingest_directory(session, "sunfield", REAL_DATA)
    second = ingest_directory(session, "sunfield", REAL_DATA)

    assert second.identity.gap_closures_changed == 0
    assert session.scalar(select(func.count()).select_from(GapClosure)) == 4
    assert _gaps(session, "sunfield", "SYN-M-763800") == ["CBP"]
