"""Decide who may be contacted for outreach, and why not when they may not.

A member is eligible only when all of these hold:
- alive (no deceased_date)
- outreach consent is granted (revoked and unknown both block)
- the phone is a valid North American number
- the phone is not shared with another golden member in the same tenant. A shared number
  means the call could reach the wrong person, so it is flagged for review and blocked
  until someone clears it.

Reasons are stored in a fixed order, so the same input always gives the same output.
"""

import re
from collections.abc import Iterable
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from sunfield.db.models import GoldenMember
from sunfield.domain.validation import NANP_NUMBER

REASON_DECEASED = "deceased"
REASON_CONSENT_REVOKED = "consent_revoked"
REASON_CONSENT_UNKNOWN = "consent_unknown"
REASON_PHONE_INVALID = "phone_invalid"
REASON_PHONE_SHARED = "phone_shared_needs_review"


def normalized_phone(phone: str | None) -> str | None:
    """Return the 10-digit North American number, or None if it is not one."""
    if not phone:
        return None
    digits = re.sub(r"\D", "", phone)
    if len(digits) == 11 and digits.startswith("1"):
        digits = digits[1:]
    return digits if NANP_NUMBER.match(digits) else None


def shared_phones(phones: Iterable[str | None]) -> set[str]:
    """Normalized numbers that appear on more than one member."""
    counts: dict[str, int] = {}
    for phone in phones:
        number = normalized_phone(phone)
        if number is not None:
            counts[number] = counts.get(number, 0) + 1
    return {number for number, count in counts.items() if count > 1}


def eligibility_reasons(fields: dict[str, Any], shared: set[str]) -> list[str]:
    """Every reason this member cannot be contacted. An empty list means eligible."""
    reasons: list[str] = []
    if fields.get("deceased_date") is not None:
        reasons.append(REASON_DECEASED)
    consent = fields.get("outreach_consent")
    if consent == "revoked":
        reasons.append(REASON_CONSENT_REVOKED)
    elif consent != "granted":
        reasons.append(REASON_CONSENT_UNKNOWN)
    number = normalized_phone(fields.get("phone"))
    if number is None:
        reasons.append(REASON_PHONE_INVALID)
    elif number in shared:
        reasons.append(REASON_PHONE_SHARED)
    return reasons


def refresh_eligibility(session: Session, tenant_id: int) -> int:
    """Recompute eligibility for every golden member in one tenant. Return how many changed."""
    members = list(session.scalars(select(GoldenMember).where(GoldenMember.tenant_id == tenant_id)))
    shared = shared_phones(member.phone for member in members)

    changed = 0
    for member in members:
        fields = {
            "deceased_date": member.deceased_date,
            "outreach_consent": member.outreach_consent,
            "phone": member.phone,
        }
        reasons = eligibility_reasons(fields, shared)
        eligible = not reasons
        if member.outreach_eligible != eligible or member.eligibility_reasons != reasons:
            member.outreach_eligible = eligible
            member.eligibility_reasons = reasons
            changed += 1
    session.flush()
    return changed
