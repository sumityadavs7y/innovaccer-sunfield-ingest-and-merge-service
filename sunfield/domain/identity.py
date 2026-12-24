"""Resolve each source member_id to one golden member per tenant, and keep it merged.

The only linking rule is an exact match on the source member_id. Names, birth year and
phone never link two source keys, so two rows with different member_ids stay separate
even when they look alike.

Every link stores the rule that created it, so the decision can be audited later.
Golden values come from sunfield.domain.merge, so they depend only on the observations.
"""

import hashlib
import json
import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from sunfield.db.models import (
    ClaimEvent,
    GoldenMember,
    IdentityLink,
    MemberObservation,
    MergeAudit,
    Tenant,
)
from sunfield.domain.claims import ClaimFact, apply_closures, closing_claims, sync_closures
from sunfield.domain.eligibility import refresh_eligibility
from sunfield.domain.merge import Candidate, merge_candidates
from sunfield.domain.validation import validate_member

RULE_SOURCE_MEMBER_ID = "source_member_id"
# Fixed namespace so the same tenant and source key always give the same golden key.
_GOLDEN_NAMESPACE = uuid.UUID("6f1c2a9e-3b7d-4e5a-9c8b-2d4f6a8e0b13")


@dataclass
class IdentityReport:
    golden_created: int = 0
    golden_updated: int = 0
    links_created: int = 0
    gap_closures_changed: int = 0
    eligibility_changed: int = 0


def golden_key_for(tenant_slug: str, source_key: str) -> str:
    return str(uuid.uuid5(_GOLDEN_NAMESPACE, f"{tenant_slug}:{source_key}"))


def _same_value(stored: Any, merged: Any) -> bool:
    # SQLite returns naive datetimes for timezone-aware columns. Treat them as UTC.
    if isinstance(stored, datetime) and stored.tzinfo is None:
        stored = stored.replace(tzinfo=UTC)
    return stored == merged


def _fingerprint(value: Any) -> str:
    """A stable hash of a merged value, so the audit trail never holds the value itself."""
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=UTC)
        value = value.isoformat()
    elif isinstance(value, date):
        value = value.isoformat()
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()


def _candidates(observations: list[MemberObservation]) -> list[Candidate]:
    result = []
    for observation in observations:
        row = validate_member(observation.payload, observation.snapshot_date)
        result.append(Candidate(observation.snapshot_date, observation.content_hash, row))
    return result


def resolve_identities(session: Session, tenant: Tenant, tenant_slug: str) -> IdentityReport:
    """Create missing golden members and links, and refresh merged values that changed.

    Running this again on unchanged data changes nothing.
    """
    report = IdentityReport()
    links = {
        link.source_key: link
        for link in session.scalars(select(IdentityLink).where(IdentityLink.tenant_id == tenant.id))
    }

    observations = session.scalars(
        select(MemberObservation).where(MemberObservation.tenant_id == tenant.id)
    ).all()
    by_key: dict[str, list[MemberObservation]] = {}
    for observation in observations:
        by_key.setdefault(observation.source_key, []).append(observation)

    claim_facts: dict[str, list[ClaimFact]] = {}
    for claim in session.scalars(select(ClaimEvent).where(ClaimEvent.tenant_id == tenant.id)):
        claim_facts.setdefault(claim.member_key, []).append(
            ClaimFact(
                claim_id=claim.id,
                member_key=claim.member_key,
                code=claim.code,
                note=claim.note,
                service_date=claim.service_date,
                content_hash=claim.content_hash,
            )
        )

    for source_key in sorted(by_key):
        merged = merge_candidates(_candidates(by_key[source_key]))
        closing = closing_claims(claim_facts.get(source_key, []), merged["source_snapshot_date"])
        merged["open_gaps"], closed = apply_closures(merged["open_gaps"], closing)
        link = links.get(source_key)

        if link is None:
            golden = GoldenMember(
                tenant_id=tenant.id,
                golden_key=golden_key_for(tenant_slug, source_key),
                updated_at=datetime.now(UTC),
                **merged,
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
            session.add(
                MergeAudit(
                    tenant_id=tenant.id,
                    golden_member_id=golden.id,
                    change="created",
                    snapshot_date=merged["source_snapshot_date"],
                    changed_at=datetime.now(UTC),
                )
            )
            report.golden_created += 1
            report.links_created += 1
            report.gap_closures_changed += sync_closures(session, tenant.id, golden, closed)
            continue

        golden = session.get(GoldenMember, link.golden_member_id)
        report.gap_closures_changed += sync_closures(session, tenant.id, golden, closed)
        changed = {
            name: value
            for name, value in merged.items()
            if not _same_value(getattr(golden, name), value)
        }
        if changed:
            now = datetime.now(UTC)
            for name, value in changed.items():
                session.add(
                    MergeAudit(
                        tenant_id=tenant.id,
                        golden_member_id=golden.id,
                        change="updated",
                        field=name,
                        before_hash=_fingerprint(getattr(golden, name)),
                        after_hash=_fingerprint(value),
                        snapshot_date=merged["source_snapshot_date"],
                        changed_at=now,
                    )
                )
                setattr(golden, name, value)
            golden.updated_at = datetime.now(UTC)
            report.golden_updated += 1

    session.flush()
    report.eligibility_changed = refresh_eligibility(session, tenant.id)
    return report
