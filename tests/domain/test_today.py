from datetime import UTC, date, datetime

from sqlalchemy import select

from sunfield.db.models import GoldenMember, Tenant
from sunfield.domain.today import (
    TodayRules,
    gap_weight,
    staleness_weeks,
    todays_score,
    todays_twenty,
)
from sunfield.ingest import ingest_directory
from tests.factories import REPO_ROOT

REAL_DATA = REPO_ROOT / "data"
TODAY = date(2026, 12, 26)
RULES = TodayRules(
    measure_year_end={"GSD": date(2026, 12, 31), "CBP": date(2026, 12, 31)},
    window_days=30,
    in_window_weight=1.5,
    never_contacted_weeks=52.0,
)


# Window


def test_a_gap_whose_measure_ends_in_under_30_days_counts_1_5():
    assert gap_weight("GSD", TODAY, RULES) == 1.5


def test_a_gap_ending_in_exactly_30_days_is_outside_the_window():
    assert gap_weight("CBP", date(2026, 12, 1), RULES) == 1.0  # 30 days left


def test_a_gap_ending_in_29_days_is_inside_the_window():
    assert gap_weight("CBP", date(2026, 12, 2), RULES) == 1.5  # 29 days left


def test_a_measure_year_that_has_already_ended_is_outside_the_window():
    assert gap_weight("GSD", date(2027, 1, 2), RULES) == 1.0


def test_a_measure_with_no_year_end_is_outside_the_window():
    assert gap_weight("XYZ", TODAY, RULES) == 1.0


def test_the_in_window_weight_is_configurable():
    rules = TodayRules(RULES.measure_year_end, 30, 2.0, 52.0)
    assert gap_weight("GSD", TODAY, rules) == 2.0


# Staleness


def test_a_member_never_contacted_gets_the_full_staleness_value():
    assert staleness_weeks(None, TODAY, RULES) == 52.0


def test_staleness_is_weeks_since_the_last_contact():
    contacted = datetime(2026, 12, 12, 9, 0, tzinfo=UTC)  # 14 days before TODAY
    assert staleness_weeks(contacted, TODAY, RULES) == 2.0


def test_a_contact_dated_after_today_gives_zero_staleness():
    contacted = datetime(2026, 12, 30, tzinfo=UTC)
    assert staleness_weeks(contacted, TODAY, RULES) == 0


# Score: a multiplier, not a jump


def test_score_is_risk_times_weighted_gaps_plus_staleness():
    # Tier 3, GSD and CBP both in the window (1.5 each): 3 * 3.0 = 9.0.
    # Contacted 14 days ago adds 2 weeks, for 11.0.
    score = todays_score(3, ["GSD", "CBP"], datetime(2026, 12, 12, tzinfo=UTC), TODAY, RULES)
    assert score == 11.0


def test_a_higher_tier_with_fewer_gaps_can_still_rank_below_more_gaps():
    # Tier 2 with two in-window gaps: 2 * 3.0 = 6.0, staleness 0.
    # Tier 1 never contacted: 1 * 1.0 + 52 = 53. Staleness keeps the never-contacted member high.
    more_gaps = todays_score(2, ["GSD", "CBP"], datetime(2026, 12, 26, tzinfo=UTC), TODAY, RULES)
    never_contacted = todays_score(1, ["GSD"], None, TODAY, RULES)
    assert more_gaps < never_contacted


def test_the_in_window_weight_changes_a_members_score():
    base = todays_score(3, ["GSD"], None, TODAY, RULES)
    heavier = todays_score(3, ["GSD"], None, TODAY, TodayRules(RULES.measure_year_end, 30, 2.0, 52))
    assert heavier - base == 1.5  # 3 * (2.0 - 1.5)


# Ranking from the database


def test_todays_twenty_is_capped_ranked_and_eligible_only(migrated_database, session):
    ingest_directory(session, "sunfield", REAL_DATA)
    tenant = session.scalar(select(Tenant).where(Tenant.slug == "sunfield"))

    entries = todays_twenty(session, tenant.id, "Chandra P.", TODAY, RULES, limit=20)

    assert len(entries) <= 20
    assert [e.rank for e in entries] == list(range(1, len(entries) + 1))
    never = [e.score for e in entries if e.member.last_contact_at is None]
    contacted = [e.score for e in entries if e.member.last_contact_at is not None]
    assert never == sorted(never, reverse=True) and contacted == sorted(contacted, reverse=True)
    assert [e.member.last_contact_at is None for e in entries] == sorted(
        [e.member.last_contact_at is None for e in entries], reverse=True
    )
    eligible = set(
        session.scalars(
            select(GoldenMember.golden_key).where(
                GoldenMember.tenant_id == tenant.id,
                GoldenMember.outreach_eligible.is_(True),
            )
        )
    )
    assert all(e.golden_key in eligible for e in entries)


def test_todays_twenty_respects_a_smaller_limit(migrated_database, session):
    ingest_directory(session, "sunfield", REAL_DATA)
    tenant = session.scalar(select(Tenant).where(Tenant.slug == "sunfield"))

    entries = todays_twenty(session, tenant.id, "Chandra P.", TODAY, RULES, limit=2)

    assert len(entries) <= 2
