import itertools
from datetime import date

import pytest

from sunfield.domain.merge import Candidate, merge_candidates
from sunfield.domain.validation import validate_member


def payload(**overrides):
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
    row.update(overrides)
    return row


def candidate(snapshot: str, content_hash: str, **overrides) -> Candidate:
    snapshot_date = date.fromisoformat(snapshot)
    row = validate_member(payload(**overrides), snapshot_date)
    return Candidate(snapshot_date=snapshot_date, content_hash=content_hash, row=row)


def merged_in_every_order(candidates):
    results = [merge_candidates(list(order)) for order in itertools.permutations(candidates)]
    assert all(result == results[0] for result in results)
    return results[0]


def test_the_newest_snapshot_wins_for_ordinary_fields_whatever_the_order():
    old = candidate("2026-12-01", "a" * 64, care_manager="Farouk S.")
    new = candidate("2026-12-14", "b" * 64, care_manager="Chandra P.")

    assert merged_in_every_order([old, new])["care_manager"] == "Chandra P."


def test_contact_fields_come_from_the_latest_contact_even_in_an_older_snapshot():
    older_contact = candidate(
        "2026-12-01",
        "a" * 64,
        last_contact_at="2026-11-25T10:00:00Z",
        last_contact_outcome="reached",
    )
    newer_no_contact = candidate("2026-12-14", "b" * 64)

    merged = merged_in_every_order([older_contact, newer_no_contact])
    assert merged["last_contact_outcome"] == "reached"
    assert merged["last_contact_at"].isoformat() == "2026-11-25T10:00:00+00:00"


def test_a_later_contact_in_a_newer_snapshot_wins():
    earlier = candidate(
        "2026-12-01",
        "a" * 64,
        last_contact_at="2026-11-01T10:00:00Z",
        last_contact_outcome="no_answer",
    )
    later = candidate(
        "2026-12-14",
        "b" * 64,
        last_contact_at="2026-12-10T09:00:00Z",
        last_contact_outcome="voicemail",
    )

    assert merged_in_every_order([earlier, later])["last_contact_outcome"] == "voicemail"


def test_no_contact_anywhere_gives_no_contact_fields():
    merged = merged_in_every_order(
        [candidate("2026-12-01", "a" * 64), candidate("2026-12-14", "b" * 64)]
    )
    assert merged["last_contact_at"] is None
    assert merged["last_contact_outcome"] is None


def test_revoked_consent_overrides_a_later_grant():
    old_revoked = candidate("2026-12-01", "a" * 64, outreach_consent="revoked")
    new_granted = candidate("2026-12-14", "b" * 64, outreach_consent="granted")

    assert merged_in_every_order([old_revoked, new_granted])["outreach_consent"] == "revoked"


def test_granted_wins_over_unknown_when_nothing_is_revoked():
    old_unknown = candidate("2026-12-01", "a" * 64, outreach_consent="unknown")
    new_granted = candidate("2026-12-14", "b" * 64, outreach_consent="granted")

    assert merged_in_every_order([old_unknown, new_granted])["outreach_consent"] == "granted"


def test_a_reported_death_overrides_a_later_row_without_one():
    reported = candidate("2026-12-01", "a" * 64, deceased_date="2026-11-14")
    later_silent = candidate("2026-12-14", "b" * 64)

    assert merged_in_every_order([reported, later_silent])["deceased_date"] == date(2026, 11, 14)


def test_two_different_death_dates_keep_the_earliest():
    first = candidate("2026-12-01", "a" * 64, deceased_date="2026-11-20")
    second = candidate("2026-12-14", "b" * 64, deceased_date="2026-11-14")

    assert merged_in_every_order([first, second])["deceased_date"] == date(2026, 11, 14)


def test_the_same_snapshot_is_broken_by_content_hash_not_order():
    lower = candidate("2026-12-14", "a" * 64, phone="(909) 555-0111")
    higher = candidate("2026-12-14", "f" * 64, phone="(909) 555-0222")

    merged = merged_in_every_order([lower, higher])
    assert merged["phone"] == "(909) 555-0222"


def test_open_gaps_come_from_the_newest_snapshot():
    old = candidate("2026-12-01", "a" * 64, open_gaps=["CBP", "GSD"])
    new = candidate("2026-12-14", "b" * 64, open_gaps=["GSD"])

    assert merged_in_every_order([old, new])["open_gaps"] == ["GSD"]


def test_source_snapshot_date_is_the_newest_snapshot():
    old = candidate("2026-12-01", "a" * 64)
    new = candidate("2026-12-14", "b" * 64)

    assert merged_in_every_order([old, new])["source_snapshot_date"] == date(2026, 12, 14)


def test_merging_nothing_is_an_error():
    with pytest.raises(ValueError):
        merge_candidates([])
