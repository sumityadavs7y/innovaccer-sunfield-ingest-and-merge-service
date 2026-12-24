"""Sunfield tables. Every row that belongs to a member or a claim carries tenant_id.

Queries must always filter on tenant_id. The unique constraints below include
tenant_id, so the same source key can exist in two tenants without colliding.
"""

from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import JSON, Boolean, Date, DateTime, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from sunfield.db.engine import Base


def _utcnow() -> datetime:
    return datetime.now(UTC)


class Tenant(Base):
    __tablename__ = "tenants"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    slug: Mapped[str] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class IngestRun(Base):
    __tablename__ = "ingest_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id"), index=True)
    status: Mapped[str] = mapped_column(String(16))  # running | succeeded | failed
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)  # sanitized, no PHI
    # What this run changed. A replay of unchanged input leaves every count at zero.
    files_loaded: Mapped[int] = mapped_column(Integer, default=0)
    files_skipped: Mapped[int] = mapped_column(Integer, default=0)
    observations_added: Mapped[int] = mapped_column(Integer, default=0)
    claims_added: Mapped[int] = mapped_column(Integer, default=0)
    dead_lettered: Mapped[int] = mapped_column(Integer, default=0)
    duplicates_skipped: Mapped[int] = mapped_column(Integer, default=0)
    golden_created: Mapped[int] = mapped_column(Integer, default=0)
    golden_updated: Mapped[int] = mapped_column(Integer, default=0)


class SourceFile(Base):
    __tablename__ = "source_files"
    __table_args__ = (UniqueConstraint("tenant_id", "name", "sha256", name="uq_source_file"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id"), index=True)
    name: Mapped[str] = mapped_column(String(255))
    kind: Mapped[str] = mapped_column(String(32))  # members | claims
    sha256: Mapped[str] = mapped_column(String(64))
    snapshot_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    record_count: Mapped[int] = mapped_column(Integer, default=0)
    first_run_id: Mapped[int] = mapped_column(ForeignKey("ingest_runs.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class MemberObservation(Base):
    """One row exactly as it appeared in one member export. Kept so merges can replay."""

    __tablename__ = "member_observations"
    __table_args__ = (
        UniqueConstraint("source_file_id", "position", name="uq_member_observation_position"),
        UniqueConstraint(
            "tenant_id", "snapshot_date", "content_hash", name="uq_member_observation_content"
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id"), index=True)
    source_file_id: Mapped[int] = mapped_column(ForeignKey("source_files.id"))
    position: Mapped[int] = mapped_column(Integer)  # one-based position in the file
    source_key: Mapped[str] = mapped_column(String(32))  # the source member_id
    snapshot_date: Mapped[date] = mapped_column(Date)
    content_hash: Mapped[str] = mapped_column(String(64))
    payload: Mapped[dict[str, Any]] = mapped_column(JSON)


class GoldenMember(Base):
    __tablename__ = "golden_members"
    __table_args__ = (UniqueConstraint("tenant_id", "golden_key", name="uq_golden_member_key"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id"), index=True)
    golden_key: Mapped[str] = mapped_column(String(36))  # stable id derived per tenant
    first_name: Mapped[str] = mapped_column(String(100))
    last_name: Mapped[str] = mapped_column(String(100))
    sex: Mapped[str] = mapped_column(String(1))
    birth_year: Mapped[int] = mapped_column(Integer)
    preferred_language: Mapped[str] = mapped_column(String(8))
    phone: Mapped[str | None] = mapped_column(String(32), nullable=True)
    care_manager: Mapped[str] = mapped_column(String(100), index=True)
    risk_tier: Mapped[int] = mapped_column(Integer)
    open_gaps: Mapped[list[str]] = mapped_column(JSON)
    last_contact_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_contact_outcome: Mapped[str | None] = mapped_column(String(20), nullable=True)
    outreach_consent: Mapped[str] = mapped_column(String(16))  # granted | revoked | unknown
    deceased_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    source_snapshot_date: Mapped[date] = mapped_column(Date)
    outreach_eligible: Mapped[bool] = mapped_column(Boolean, default=False)
    eligibility_reasons: Mapped[list[str]] = mapped_column(JSON, default=list)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class IdentityLink(Base):
    """Maps each source key to the golden member it resolves to, per tenant."""

    __tablename__ = "identity_links"
    __table_args__ = (UniqueConstraint("tenant_id", "source_key", name="uq_identity_source_key"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id"), index=True)
    source_key: Mapped[str] = mapped_column(String(32))
    golden_member_id: Mapped[int] = mapped_column(ForeignKey("golden_members.id"), index=True)
    rule: Mapped[str] = mapped_column(String(32), server_default="source_member_id")
    linked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class ClaimEvent(Base):
    __tablename__ = "claim_events"
    __table_args__ = (
        UniqueConstraint("source_file_id", "position", name="uq_claim_event_position"),
        UniqueConstraint("tenant_id", "content_hash", name="uq_claim_event_content"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id"), index=True)
    source_file_id: Mapped[int] = mapped_column(ForeignKey("source_files.id"))
    position: Mapped[int] = mapped_column(Integer)
    member_key: Mapped[str] = mapped_column(String(32))
    code: Mapped[str] = mapped_column(String(32))
    note: Mapped[str] = mapped_column(String(32))  # closes_gap | informational
    service_date: Mapped[date] = mapped_column(Date)
    received_date: Mapped[date] = mapped_column(Date)
    content_hash: Mapped[str] = mapped_column(String(64))


class GapClosure(Base):
    """Evidence that a claim closed an open gap on a golden member. One row per gap."""

    __tablename__ = "gap_closures"
    __table_args__ = (UniqueConstraint("golden_member_id", "code", name="uq_gap_closure_gap"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id"), index=True)
    golden_member_id: Mapped[int] = mapped_column(ForeignKey("golden_members.id"), index=True)
    code: Mapped[str] = mapped_column(String(32))
    claim_event_id: Mapped[int] = mapped_column(ForeignKey("claim_events.id"))
    service_date: Mapped[date] = mapped_column(Date)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class Outcome(Base):
    """A logged contact result. Written by the service, never by the export."""

    __tablename__ = "outcomes"
    __table_args__ = (UniqueConstraint("tenant_id", "event_id", name="uq_outcome_event"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id"), index=True)
    golden_member_id: Mapped[int] = mapped_column(ForeignKey("golden_members.id"), index=True)
    event_id: Mapped[str] = mapped_column(String(36))
    contacted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    outcome: Mapped[str] = mapped_column(String(20))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class DeadLetter(Base):
    __tablename__ = "dead_letters"
    __table_args__ = (
        UniqueConstraint("source_file_id", "position", name="uq_dead_letter_position"),
        UniqueConstraint("tenant_id", "content_hash", name="uq_dead_letter_content"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id"), index=True)
    source_file_id: Mapped[int] = mapped_column(ForeignKey("source_files.id"))
    position: Mapped[int] = mapped_column(Integer)
    reason: Mapped[str] = mapped_column(String(64))
    content_hash: Mapped[str] = mapped_column(String(64))
    payload: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class MergeAudit(Base):
    """One row per change to a golden member. Values are stored as fingerprints, not as
    text, so the audit trail holds no member data. It shows which field changed, from
    which snapshot, and when."""

    __tablename__ = "merge_audit"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id"), index=True)
    golden_member_id: Mapped[int] = mapped_column(ForeignKey("golden_members.id"), index=True)
    change: Mapped[str] = mapped_column(String(16))
    field: Mapped[str | None] = mapped_column(String(64), nullable=True)
    before_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    after_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    snapshot_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
