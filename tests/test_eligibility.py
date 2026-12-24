from pathlib import Path

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from sunfield.db.engine import get_engine
from sunfield.db.models import GoldenMember, IdentityLink, Tenant
from sunfield.domain.eligibility import (
    REASON_CONSENT_REVOKED,
    REASON_CONSENT_UNKNOWN,
    REASON_DECEASED,
    REASON_PHONE_INVALID,
    REASON_PHONE_SHARED,
    eligibility_reasons,
    normalized_phone,
    shared_phones,
)
from sunfield.ingest import ingest_directory

ROOT = Path(__file__).resolve().parent.parent
REAL_DATA = ROOT / "data"


def member(**overrides):
    fields = {
        "deceased_date": None,
        "outreach_consent": "granted",
        "phone": "(909) 555-0180",
    }
    fields.update(overrides)
    return fields


# Pure rules


def test_an_alive_granted_member_with_a_valid_unshared_phone_is_eligible():
    assert eligibility_reasons(member(), shared=set()) == []


def test_a_deceased_member_is_never_eligible_even_with_consent_granted():
    assert eligibility_reasons(member(deceased_date="2026-11-14"), set()) == [REASON_DECEASED]


def test_revoked_consent_blocks_outreach():
    assert eligibility_reasons(member(outreach_consent="revoked"), set()) == [
        REASON_CONSENT_REVOKED
    ]


def test_unknown_consent_blocks_outreach():
    assert eligibility_reasons(member(outreach_consent="unknown"), set()) == [
        REASON_CONSENT_UNKNOWN
    ]


def test_a_missing_or_malformed_phone_blocks_outreach():
    assert eligibility_reasons(member(phone=None), set()) == [REASON_PHONE_INVALID]
    assert eligibility_reasons(member(phone="000-000-0000"), set()) == [REASON_PHONE_INVALID]


def test_a_shared_phone_is_flagged_for_review_and_blocked():
    shared = {"9095550180"}
    assert eligibility_reasons(member(), shared) == [REASON_PHONE_SHARED]


def test_several_reasons_are_listed_in_a_fixed_order():
    reasons = eligibility_reasons(
        member(deceased_date="2026-11-14", outreach_consent="revoked", phone="N/A"),
        set(),
    )
    assert reasons == [REASON_DECEASED, REASON_CONSENT_REVOKED, REASON_PHONE_INVALID]


@pytest.mark.parametrize(
    "phone",
    ["(909) 555-0180", "909-555-0180", "9095550180", "+1 909 555 0180", "1.909.555.0180"],
)
def test_the_same_number_in_any_format_normalizes_the_same(phone):
    assert normalized_phone(phone) == "9095550180"


@pytest.mark.parametrize("phone", [None, "", "N/A", "5550100", "000-000-0000", "(909) 155-0180"])
def test_numbers_that_are_not_valid_do_not_normalize(phone):
    assert normalized_phone(phone) is None


def test_shared_phones_counts_only_valid_numbers_on_more_than_one_member():
    phones = ["(909) 555-0180", "909.555.0180", "N/A", "N/A", "(909) 555-0199"]
    assert shared_phones(phones) == {"9095550180"}


# Against the database


@pytest.fixture()
def session() -> Session:
    with Session(get_engine()) as db:
        yield db


def _member(session: Session, tenant_slug: str, source_key: str) -> GoldenMember:
    return session.scalar(
        select(GoldenMember)
        .join(IdentityLink, IdentityLink.golden_member_id == GoldenMember.id)
        .join(Tenant, Tenant.id == IdentityLink.tenant_id)
        .where(Tenant.slug == tenant_slug, IdentityLink.source_key == source_key)
    )


def test_the_real_exports_leave_23_members_eligible(session):
    ingest_directory(session, "sunfield", REAL_DATA)

    eligible = session.scalar(
        select(func.count())
        .select_from(GoldenMember)
        .join(Tenant, Tenant.id == GoldenMember.tenant_id)
        .where(Tenant.slug == "sunfield", GoldenMember.outreach_eligible.is_(True))
    )
    assert eligible == 23


def test_an_eligible_member_has_no_reasons(session):
    ingest_directory(session, "sunfield", REAL_DATA)

    member = _member(session, "sunfield", "SYN-M-645076")
    assert member.outreach_eligible is True
    assert member.eligibility_reasons == []


def test_a_revoked_member_on_a_shared_number_gets_both_reasons(session):
    ingest_directory(session, "sunfield", REAL_DATA)

    member = _member(session, "sunfield", "SYN-M-579712")
    assert member.outreach_eligible is False
    assert member.eligibility_reasons == [REASON_CONSENT_REVOKED, REASON_PHONE_SHARED]


def test_a_deceased_member_is_not_eligible(session):
    ingest_directory(session, "sunfield", REAL_DATA)

    member = _member(session, "sunfield", "SYN-M-456530")
    assert member.outreach_eligible is False
    assert REASON_DECEASED in member.eligibility_reasons


def test_a_shared_number_is_judged_within_one_tenant_only(session):
    ingest_directory(session, "sunfield", REAL_DATA)
    ingest_directory(session, "other-plan", REAL_DATA)

    # Each tenant has the same shared numbers. Counting across tenants would double them.
    for slug in ("sunfield", "other-plan"):
        eligible = session.scalar(
            select(func.count())
            .select_from(GoldenMember)
            .join(Tenant, Tenant.id == GoldenMember.tenant_id)
            .where(Tenant.slug == slug, GoldenMember.outreach_eligible.is_(True))
        )
        assert eligible == 23


def test_a_rerun_changes_no_eligibility(session):
    ingest_directory(session, "sunfield", REAL_DATA)
    second = ingest_directory(session, "sunfield", REAL_DATA)

    assert second.identity.eligibility_changed == 0
