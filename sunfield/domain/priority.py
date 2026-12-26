"""Rank the outreach worklist for each care manager.

Only eligible members with at least one open gap are on the worklist. They are ranked by:
1. Higher risk tier first. 4 is the highest risk, confirmed by Andre Nakamura. The export's
   field dictionary (metadata.json) does not state the direction, so that gap is flagged in
   the change note.
2. More open gaps first.
3. Never contacted first, then the oldest last contact first.
4. Golden key, ascending, so the order is always the same.

The ranking uses the golden record as it is now, so claim closures are already applied.
"""

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from sunfield.db.models import GoldenMember
from sunfield.domain.merge import EPOCH


@dataclass(frozen=True)
class RankedMember:
    rank: int
    golden_key: str
    member: GoldenMember


def _as_utc(value: datetime) -> datetime:
    # SQLite returns naive datetimes for timezone-aware columns. They are UTC.
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def priority_key(
    risk_tier: int,
    open_gap_count: int,
    last_contact_at: datetime | None,
    golden_key: str,
) -> tuple[Any, ...]:
    """Sort ascending by this key to get the worklist order."""
    if last_contact_at is None:
        contact_rank, contact_time = 0, EPOCH  # never contacted sorts first
    else:
        contact_rank, contact_time = 1, _as_utc(last_contact_at)
    return (-risk_tier, -open_gap_count, contact_rank, contact_time, golden_key)


def worklist(session: Session, tenant_id: int, care_manager: str) -> list[RankedMember]:
    """The ranked outreach worklist for one care manager, within one tenant."""
    members = session.scalars(
        select(GoldenMember).where(
            GoldenMember.tenant_id == tenant_id,
            GoldenMember.care_manager == care_manager,
            GoldenMember.outreach_eligible.is_(True),
        )
    ).all()
    eligible = [m for m in members if m.open_gaps]
    ordered = sorted(
        eligible,
        key=lambda m: priority_key(m.risk_tier, len(m.open_gaps), m.last_contact_at, m.golden_key),
    )
    return [
        RankedMember(rank=index, golden_key=m.golden_key, member=m)
        for index, m in enumerate(ordered, start=1)
    ]
