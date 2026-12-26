"""Today's 20: the members a care manager should call today.

"Today" is the data's snapshot date, never the server clock. Days to each measure's year-end
are counted from that snapshot date.

score = risk_tier * weighted_gaps + staleness_weeks, highest first.
- weighted_gaps: each open gap counts 1, or in_window_weight when its measure year ends
  within window_days. A measure year that has already ended is outside the window.
- staleness_weeks: weeks since the last contact. A member never contacted counts as
  never_contacted_weeks.

The score is a multiplier, not a jump to the top: a higher risk tier or more in-window gaps
raise a member's score, but staleness still counts. Exclusions are the same as the worklist:
only eligible members with at least one open gap. Ties break on golden key.
"""

from dataclasses import dataclass
from datetime import UTC, date, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from sunfield.db.models import GoldenMember


@dataclass(frozen=True)
class TodayRules:
    measure_year_end: dict[str, date]
    window_days: int
    in_window_weight: float
    never_contacted_weeks: float


@dataclass(frozen=True)
class TodayEntry:
    rank: int
    score: float
    golden_key: str
    member: GoldenMember


def gap_weight(code: str, today: date, rules: TodayRules) -> float:
    year_end = rules.measure_year_end.get(code)
    if year_end is None:
        return 1.0
    days_left = (year_end - today).days
    return rules.in_window_weight if 0 <= days_left < rules.window_days else 1.0


def staleness_weeks(last_contact_at: datetime | None, today: date, rules: TodayRules) -> float:
    if last_contact_at is None:
        return rules.never_contacted_weeks
    contact_day = (
        last_contact_at.astimezone(UTC).date() if last_contact_at.tzinfo else last_contact_at.date()
    )
    return max(0, (today - contact_day).days) / 7


def todays_score(
    risk_tier: int,
    open_gaps: list[str],
    last_contact_at: datetime | None,
    today: date,
    rules: TodayRules,
) -> float:
    weighted = sum(gap_weight(code, today, rules) for code in open_gaps)
    return round(risk_tier * weighted + staleness_weeks(last_contact_at, today, rules), 2)


def todays_twenty(
    session: Session,
    tenant_id: int,
    care_manager: str,
    today: date,
    rules: TodayRules,
    limit: int = 20,
) -> list[TodayEntry]:
    """The top members for one care manager, within one tenant."""
    members = session.scalars(
        select(GoldenMember).where(
            GoldenMember.tenant_id == tenant_id,
            GoldenMember.care_manager == care_manager,
            GoldenMember.outreach_eligible.is_(True),
        )
    ).all()
    scored = [
        (
            todays_score(m.risk_tier, list(m.open_gaps), m.last_contact_at, today, rules),
            m.golden_key,
            m,
        )
        for m in members
        if m.open_gaps
    ]
    scored.sort(key=lambda row: (-row[0], row[1]))
    return [
        TodayEntry(rank=index, score=score, golden_key=key, member=m)
        for index, (score, key, m) in enumerate(scored[:limit], start=1)
    ]
