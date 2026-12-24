from datetime import date

import pytest

from sunfield.domain.validation import RowRejected, validate_claim, validate_member

SNAPSHOT = date(2026, 12, 14)


def member(**overrides):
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
        "last_contact_at": "2026-11-21T18:27:00Z",
        "last_contact_outcome": "voicemail",
        "outreach_consent": "revoked",
        "deceased_date": None,
    }
    row.update(overrides)
    return row


def claim(**overrides):
    row = {
        "member_id": "SYN-M-763800",
        "code": "GSD",
        "service_date": "2026-12-18",
        "received_date": "2026-12-20",
        "note": "closes_gap",
    }
    row.update(overrides)
    return row


def test_a_complete_member_row_is_accepted():
    assert validate_member(member(), SNAPSHOT).member_id == "SYN-M-579712"


@pytest.mark.parametrize(
    "phone",
    ["000-000-0000", "(909) 555-01", "N/A", "5550100", ""],
)
def test_the_five_bad_phone_shapes_are_rejected(phone):
    with pytest.raises(RowRejected) as error:
        validate_member(member(phone=phone), SNAPSHOT)
    assert error.value.reason == "invalid_phone"


def test_a_phone_with_leading_one_in_exchange_is_rejected():
    with pytest.raises(RowRejected) as error:
        validate_member(member(phone="(909) 155-0180"), SNAPSHOT)
    assert error.value.reason == "invalid_phone"


@pytest.mark.parametrize(
    ("overrides", "reason"),
    [
        ({"member_id": "SYN-M-1234"}, "invalid_member_id"),
        ({"sex": "X"}, "invalid_sex"),
        ({"risk_tier": 5}, "invalid_risk_tier"),
        ({"open_gaps": ["HBA1C"]}, "invalid_open_gaps"),
        ({"outreach_consent": "maybe"}, "invalid_outreach_consent"),
        ({"preferred_language": "fr"}, "invalid_preferred_language"),
        ({"first_name": "   "}, "invalid_first_name"),
        ({"unexpected": 1}, "invalid_unexpected"),
    ],
)
def test_bad_fields_give_a_code_naming_the_field(overrides, reason):
    with pytest.raises(RowRejected) as error:
        validate_member(member(**overrides), SNAPSHOT)
    assert error.value.reason == reason


def test_contact_time_without_outcome_is_rejected():
    with pytest.raises(RowRejected) as error:
        validate_member(member(last_contact_outcome=None), SNAPSHOT)
    assert error.value.reason == "contact_time_and_outcome_disagree"


def test_contact_time_without_timezone_is_rejected():
    with pytest.raises(RowRejected) as error:
        validate_member(member(last_contact_at="2026-11-21T18:27:00"), SNAPSHOT)
    assert error.value.reason == "invalid_last_contact_at"


def test_death_after_the_snapshot_is_rejected():
    with pytest.raises(RowRejected) as error:
        validate_member(member(deceased_date="2026-12-20"), SNAPSHOT)
    assert error.value.reason == "deceased_after_snapshot"


def test_contact_after_the_snapshot_is_rejected():
    with pytest.raises(RowRejected) as error:
        validate_member(member(last_contact_at="2026-12-20T09:00:00Z"), SNAPSHOT)
    assert error.value.reason == "contact_after_snapshot"


def test_a_row_that_is_not_an_object_is_rejected():
    with pytest.raises(RowRejected) as error:
        validate_member(["SYN-M-579712"], SNAPSHOT)
    assert error.value.reason == "not_an_object"


def test_a_gap_claim_is_accepted():
    assert validate_claim(claim()).code == "GSD"


def test_an_informational_claim_is_accepted():
    row = claim(code="FLU", note="informational")
    assert validate_claim(row).note == "informational"


def test_a_gap_closing_claim_on_a_non_gap_code_is_rejected():
    with pytest.raises(RowRejected) as error:
        validate_claim(claim(code="FLU", note="closes_gap"))
    assert error.value.reason == "closes_gap_on_unknown_code"


def test_a_claim_received_before_service_is_rejected():
    with pytest.raises(RowRejected) as error:
        validate_claim(claim(service_date="2026-12-20", received_date="2026-12-18"))
    assert error.value.reason == "received_before_service"
