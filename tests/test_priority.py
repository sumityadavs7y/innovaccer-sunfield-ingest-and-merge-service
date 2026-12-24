from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from sunfield.db.engine import get_engine
from sunfield.db.models import GoldenMember, Tenant
from sunfield.domain.priority import priority_key, worklist
from sunfield.ingest import ingest_directory

ROOT = Path(__file__).resolve().parent.parent
REAL_DATA = ROOT / "data"


def at(day: int) -> datetime:
    return datetime(2026, 12, day, tzinfo=UTC)


def ordered(entries):
    """Sort (label, key) pairs by key and return the labels in worklist order."""
    return [label for label, _ in sorted(entries, key=lambda pair: pair[1])]


# Pure ordering


def test_a_higher_risk_tier_ranks_first():
    entries = [
        ("tier 2", priority_key(2, 1, at(1), "b")),
        ("tier 4", priority_key(4, 1, at(10), "a")),
    ]
    assert ordered(entries) == ["tier 4", "tier 2"]


def test_at_the_same_tier_more_open_gaps_rank_first():
    entries = [
        ("one gap", priority_key(3, 1, None, "a")),
        ("two gaps", priority_key(3, 2, at(10), "b")),
    ]
    assert ordered(entries) == ["two gaps", "one gap"]


def test_at_the_same_tier_and_gaps_a_member_never_contacted_ranks_first():
    entries = [
        ("contacted", priority_key(3, 2, at(1), "a")),
        ("never", priority_key(3, 2, None, "b")),
    ]
    assert ordered(entries) == ["never", "contacted"]


def test_among_contacted_members_the_oldest_contact_ranks_first():
    entries = [
        ("recent", priority_key(3, 2, at(12), "a")),
        ("old", priority_key(3, 2, at(2), "b")),
    ]
    assert ordered(entries) == ["old", "recent"]


def test_equal_everything_else_is_broken_by_golden_key():
    entries = [
        ("second", priority_key(3, 2, at(5), "b")),
        ("first", priority_key(3, 2, at(5), "a")),
    ]
    assert ordered(entries) == ["first", "second"]


def test_naive_and_aware_contact_times_compare_as_utc():
    naive = datetime(2026, 12, 2)
    aware = datetime(2026, 12, 3, tzinfo=UTC)
    entries = [
        ("later", priority_key(3, 2, aware, "a")),
        ("earlier", priority_key(3, 2, naive, "b")),
    ]
    assert ordered(entries) == ["earlier", "later"]


# Against the database


@pytest.fixture()
def session() -> Session:
    with Session(get_engine()) as db:
        yield db


def _tenant_id(session: Session, slug: str) -> int:
    return session.scalar(select(Tenant.id).where(Tenant.slug == slug))


def test_only_eligible_members_with_open_gaps_are_on_the_worklist(session):
    ingest_directory(session, "sunfield", REAL_DATA)
    tenant_id = _tenant_id(session, "sunfield")

    for manager in session.scalars(select(GoldenMember.care_manager).distinct()):
        for entry in worklist(session, tenant_id, manager):
            assert entry.member.outreach_eligible is True
            assert entry.member.open_gaps
            assert entry.member.care_manager == manager


def test_gap_closed_members_are_not_on_the_worklist(session):
    ingest_directory(session, "sunfield", REAL_DATA)
    tenant_id = _tenant_id(session, "sunfield")

    manager = "Chandra P."
    keys = {e.member.golden_key for e in worklist(session, tenant_id, manager)}
    closed_to_empty = [
        m.golden_key
        for m in session.scalars(select(GoldenMember).where(GoldenMember.tenant_id == tenant_id))
        if not m.open_gaps
    ]
    assert keys.isdisjoint(closed_to_empty)


def test_the_worklist_is_in_priority_order_with_ranks_from_one(session):
    ingest_directory(session, "sunfield", REAL_DATA)
    tenant_id = _tenant_id(session, "sunfield")

    for manager in session.scalars(select(GoldenMember.care_manager).distinct()):
        entries = worklist(session, tenant_id, manager)
        keys = [
            priority_key(
                e.member.risk_tier,
                len(e.member.open_gaps),
                e.member.last_contact_at,
                e.member.golden_key,
            )
            for e in entries
        ]
        assert keys == sorted(keys)
        assert [e.rank for e in entries] == list(range(1, len(entries) + 1))


def test_the_worklists_cover_every_eligible_member_with_a_gap(session):
    ingest_directory(session, "sunfield", REAL_DATA)
    tenant_id = _tenant_id(session, "sunfield")

    expected = sum(
        1
        for m in session.scalars(
            select(GoldenMember).where(
                GoldenMember.tenant_id == tenant_id, GoldenMember.outreach_eligible.is_(True)
            )
        )
        if m.open_gaps
    )
    managers = session.scalars(select(GoldenMember.care_manager).distinct()).all()
    total = sum(len(worklist(session, tenant_id, manager)) for manager in managers)
    assert total == expected


def test_a_worklist_never_includes_another_tenants_members(session):
    ingest_directory(session, "sunfield", REAL_DATA)
    ingest_directory(session, "other-plan", REAL_DATA)
    sunfield_id = _tenant_id(session, "sunfield")
    other_id = _tenant_id(session, "other-plan")

    ours = {e.golden_key for e in worklist(session, sunfield_id, "Chandra P.")}
    theirs = {e.golden_key for e in worklist(session, other_id, "Chandra P.")}
    assert ours
    assert ours.isdisjoint(theirs)
    assert session.scalar(select(func.count()).select_from(GoldenMember)) == 214
