from pathlib import Path

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from sunfield.db.engine import get_engine
from sunfield.db.models import DeadLetter, GoldenMember, IdentityLink, MemberObservation, Tenant
from sunfield.domain.identity import RULE_SOURCE_MEMBER_ID, golden_key_for, resolve_identities
from sunfield.ingest import ingest_directory

ROOT = Path(__file__).resolve().parent.parent
REAL_DATA = ROOT / "data"

# Same surname and birth year, different member IDs. The brief says do not merge them.
SAME_NAME_PAIR_ONE = ("SYN-M-786384", "SYN-M-664595")
SAME_NAME_PAIR_TWO = ("SYN-M-259723", "SYN-M-774828")


@pytest.fixture()
def session() -> Session:
    with Session(get_engine()) as db:
        yield db


def _golden_for(session: Session, tenant_slug: str, source_key: str) -> GoldenMember | None:
    query = (
        select(GoldenMember)
        .join(IdentityLink, IdentityLink.golden_member_id == GoldenMember.id)
        .join(Tenant, Tenant.id == IdentityLink.tenant_id)
        .where(Tenant.slug == tenant_slug, IdentityLink.source_key == source_key)
    )
    return session.scalar(query)


def test_every_accepted_source_key_gets_one_golden_member_and_one_link(session):
    ingest_directory(session, "sunfield", REAL_DATA)

    distinct_keys = session.scalar(select(func.count(func.distinct(MemberObservation.source_key))))
    assert distinct_keys == 107
    assert session.scalar(select(func.count()).select_from(GoldenMember)) == 107
    assert session.scalar(select(func.count()).select_from(IdentityLink)) == 107


def test_links_record_the_rule_that_created_them(session):
    ingest_directory(session, "sunfield", REAL_DATA)

    rules = set(session.scalars(select(IdentityLink.rule)))
    assert rules == {RULE_SOURCE_MEMBER_ID}


def test_same_name_pair_one_stays_as_two_golden_members(session):
    ingest_directory(session, "sunfield", REAL_DATA)

    first = _golden_for(session, "sunfield", SAME_NAME_PAIR_ONE[0])
    second = _golden_for(session, "sunfield", SAME_NAME_PAIR_ONE[1])
    assert first is not None and second is not None
    assert first.id != second.id
    assert first.golden_key != second.golden_key
    assert (first.last_name, first.birth_year) == (second.last_name, second.birth_year)


def test_a_same_name_row_that_was_dead_lettered_gets_no_golden_member(session):
    ingest_directory(session, "sunfield", REAL_DATA)

    assert _golden_for(session, "sunfield", SAME_NAME_PAIR_TWO[0]) is None
    assert _golden_for(session, "sunfield", SAME_NAME_PAIR_TWO[1]) is not None
    dead = session.scalar(
        select(DeadLetter).where(
            DeadLetter.payload["member_id"].as_string() == SAME_NAME_PAIR_TWO[0]
        )
    )
    assert dead is not None and dead.reason == "invalid_phone"


def test_golden_fields_come_from_the_source_row(session):
    ingest_directory(session, "sunfield", REAL_DATA)

    member = _golden_for(session, "sunfield", "SYN-M-579712")
    assert member.first_name == "Thanh"
    assert member.last_name == "Ellsworth"
    assert member.outreach_consent == "revoked"
    assert member.open_gaps == ["CBP", "GSD"]


def test_golden_key_is_stable_for_a_tenant_and_source_key():
    first = golden_key_for("sunfield", "SYN-M-579712")
    assert first == golden_key_for("sunfield", "SYN-M-579712")
    assert first != golden_key_for("other-plan", "SYN-M-579712")
    assert first != golden_key_for("sunfield", "SYN-M-664595")


def test_resolving_again_creates_no_new_members_or_links(session):
    ingest_directory(session, "sunfield", REAL_DATA)
    tenant = session.scalar(select(Tenant).where(Tenant.slug == "sunfield"))

    report = resolve_identities(session, tenant, "sunfield")
    session.commit()

    assert report.golden_created == 0
    assert report.links_created == 0
    assert session.scalar(select(func.count()).select_from(GoldenMember)) == 107


def test_the_same_source_key_in_two_tenants_gives_two_golden_members(session):
    ingest_directory(session, "sunfield", REAL_DATA)
    ingest_directory(session, "other-plan", REAL_DATA)

    sunfield_member = _golden_for(session, "sunfield", "SYN-M-579712")
    other_member = _golden_for(session, "other-plan", "SYN-M-579712")
    assert sunfield_member.id != other_member.id
    assert sunfield_member.tenant_id != other_member.tenant_id
    assert sunfield_member.golden_key != other_member.golden_key
