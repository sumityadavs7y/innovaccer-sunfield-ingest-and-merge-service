"""Resolve each source member_id to one golden member, per tenant.

The only rule today is an exact match on the source member_id. Names, birth year, phone
and other fields never link two source keys. Two rows with different member_ids stay as
separate golden members even when they look alike, since they may be different people.

Every link stores the rule that created it, so the decision can be audited later.
"""

import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from sunfield.models import GoldenMember, IdentityLink, MemberObservation, Tenant
from sunfield.validation import MemberRow, validate_member

RULE_SOURCE_MEMBER_ID = "source_member_id"
# Fixed namespace so the same tenant and source key always give the same golden key.
_GOLDEN_NAMESPACE = uuid.UUID("6f1c2a9e-3b7d-4e5a-9c8b-2d4f6a8e0b13")


@dataclass
class IdentityReport:
    golden_created: int = 0
    links_created: int = 0


def golden_key_for(tenant_slug: str, source_key: str) -> str:
    return str(uuid.uuid5(_GOLDEN_NAMESPACE, f"{tenant_slug}:{source_key}"))


def _latest_row(observations: list[MemberObservation]) -> tuple[MemberObservation, MemberRow]:
    """Pick the newest observation for one key. Stage 5 replaces this with the full merge."""
    newest = max(observations, key=lambda o: (o.snapshot_date, o.source_file_id, o.position))
    return newest, validate_member(newest.payload, newest.snapshot_date)


def _golden_fields(row: MemberRow, snapshot: date) -> dict[str, Any]:
    return {
        "first_name": row.first_name,
        "last_name": row.last_name,
        "sex": row.sex,
        "birth_year": row.birth_year,
        "preferred_language": row.preferred_language,
        "phone": row.phone,
        "care_manager": row.care_manager,
        "risk_tier": row.risk_tier,
        "open_gaps": list(row.open_gaps),
        "last_contact_at": row.last_contact_at,
        "last_contact_outcome": row.last_contact_outcome,
        "outreach_consent": row.outreach_consent,
        "deceased_date": row.deceased_date,
        "source_snapshot_date": snapshot,
    }


def resolve_identities(session: Session, tenant: Tenant, tenant_slug: str) -> IdentityReport:
    """Create a golden member and a link for every source key that has no link yet.

    Existing links are never changed here, so running this again adds nothing.
    """
    report = IdentityReport()
    linked = set(
        session.scalars(select(IdentityLink.source_key).where(IdentityLink.tenant_id == tenant.id))
    )

    observations = session.scalars(
        select(MemberObservation).where(MemberObservation.tenant_id == tenant.id)
    ).all()
    by_key: dict[str, list[MemberObservation]] = {}
    for observation in observations:
        by_key.setdefault(observation.source_key, []).append(observation)

    for source_key in sorted(by_key):
        if source_key in linked:
            continue
        observation, row = _latest_row(by_key[source_key])
        golden = GoldenMember(
            tenant_id=tenant.id,
            golden_key=golden_key_for(tenant_slug, source_key),
            updated_at=datetime.now(UTC),
            **_golden_fields(row, observation.snapshot_date),
        )
        session.add(golden)
        session.flush()
        session.add(
            IdentityLink(
                tenant_id=tenant.id,
                source_key=source_key,
                golden_member_id=golden.id,
                rule=RULE_SOURCE_MEMBER_ID,
            )
        )
        report.golden_created += 1
        report.links_created += 1

    session.flush()
    return report
