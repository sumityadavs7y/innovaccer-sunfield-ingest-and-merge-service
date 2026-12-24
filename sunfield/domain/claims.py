"""Apply claims to open care gaps.

Only a claim with note `closes_gap` can close a gap, and only the gap with the same code.
A claim closes a gap only when its service date is after the snapshot the member record
comes from. That is when the open gap was still open. Informational claims (FLU, A1C-LAB,
AWV) never change a gap, and neither does a gap-closing claim for a gap the member does not
have open.

The earliest qualifying claim for each gap is the one recorded as the closure.
"""

from dataclasses import dataclass
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from sunfield.db.models import GapClosure, GoldenMember


@dataclass(frozen=True)
class ClaimFact:
    claim_id: int
    member_key: str
    code: str
    note: str
    service_date: date
    content_hash: str


def closing_claims(facts: list[ClaimFact], snapshot: date) -> dict[str, ClaimFact]:
    """For each gap code, the earliest closes_gap claim that falls after the snapshot."""
    closing: dict[str, ClaimFact] = {}
    for fact in sorted(facts, key=lambda f: (f.service_date, f.content_hash)):
        if fact.note != "closes_gap" or fact.service_date <= snapshot:
            continue
        closing.setdefault(fact.code, fact)
    return closing


def apply_closures(
    open_gaps: list[str], closing: dict[str, ClaimFact]
) -> tuple[list[str], dict[str, ClaimFact]]:
    """Return the gaps still open, and the claim that closed each gap that is not."""
    closed = {code: closing[code] for code in open_gaps if code in closing}
    remaining = [code for code in open_gaps if code not in closed]
    return remaining, closed


def sync_closures(
    session: Session,
    tenant_id: int,
    golden: GoldenMember,
    closed: dict[str, ClaimFact],
) -> int:
    """Make the stored closures for one member match `closed`. Return how many changed."""
    existing = {
        row.code: row
        for row in session.scalars(
            select(GapClosure).where(GapClosure.golden_member_id == golden.id)
        )
    }
    changed = 0
    for code, row in existing.items():
        if code not in closed:
            session.delete(row)
            changed += 1
    for code, fact in closed.items():
        row = existing.get(code)
        if row is None:
            session.add(
                GapClosure(
                    tenant_id=tenant_id,
                    golden_member_id=golden.id,
                    code=code,
                    claim_event_id=fact.claim_id,
                    service_date=fact.service_date,
                )
            )
            changed += 1
        elif row.claim_event_id != fact.claim_id:
            row.claim_event_id = fact.claim_id
            row.service_date = fact.service_date
            changed += 1
    session.flush()
    return changed
