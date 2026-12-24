"""Merge every observation for one member into one golden record.

The result depends only on the set of observations, never on the order they were loaded
or the order of files. That is what makes a replay safe.

Rules, in order of precedence:
1. Overrides. Any revoked consent keeps the member revoked, and a later grant does not
   undo it. Any reported death keeps the earliest reported date.
2. Contact fields (last_contact_at, last_contact_outcome) come from the row with the
   latest contact time, even if that row is from an older snapshot.
3. Everything else comes from the newest snapshot. Ties are broken by the content hash.
"""

from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any

from sunfield.domain.validation import MemberRow

# The earliest possible time. Sorts a missing contact time before any real one.
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


@dataclass(frozen=True)
class Candidate:
    """One observation, ready for merging."""

    snapshot_date: date
    content_hash: str
    row: MemberRow


def _base_key(candidate: Candidate) -> tuple[date, str]:
    return (candidate.snapshot_date, candidate.content_hash)


def _contact_key(candidate: Candidate) -> tuple[datetime, str]:
    contact = candidate.row.last_contact_at or EPOCH
    return (contact, candidate.content_hash)


def merge_candidates(candidates: list[Candidate]) -> dict[str, Any]:
    """Return the golden field values for one member. Raises on an empty list."""
    if not candidates:
        raise ValueError("cannot merge zero observations")

    base = max(candidates, key=_base_key).row
    contact_source = max(candidates, key=_contact_key).row
    has_contact = contact_source.last_contact_at is not None

    revoked = any(c.row.outreach_consent == "revoked" for c in candidates)
    deceased_dates = [c.row.deceased_date for c in candidates if c.row.deceased_date]

    return {
        "first_name": base.first_name,
        "last_name": base.last_name,
        "sex": base.sex,
        "birth_year": base.birth_year,
        "preferred_language": base.preferred_language,
        "phone": base.phone,
        "care_manager": base.care_manager,
        "risk_tier": base.risk_tier,
        "open_gaps": list(base.open_gaps),
        "last_contact_at": contact_source.last_contact_at if has_contact else None,
        "last_contact_outcome": (contact_source.last_contact_outcome if has_contact else None),
        "outreach_consent": "revoked" if revoked else base.outreach_consent,
        "deceased_date": min(deceased_dates) if deceased_dates else None,
        "source_snapshot_date": max(c.snapshot_date for c in candidates),
    }
