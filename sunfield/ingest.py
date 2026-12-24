"""Load the Sunfield export files for one tenant: validate every row and store the result.

Accepted rows become observations or claim events. Rejected rows become dead letters with
a short reason code. A file that is not valid JSON, or has the wrong top-level shape, fails
the whole run and is recorded with a sanitized error code. Nothing from the file is logged.
"""

import hashlib
import json
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from sunfield.identity import IdentityReport, resolve_identities
from sunfield.models import (
    ClaimEvent,
    DeadLetter,
    IngestRun,
    MemberObservation,
    SourceFile,
    Tenant,
)
from sunfield.validation import RowRejected, validate_claim, validate_member

MEMBER_PAGE_PATTERN = "members_page_*.json"
CLAIMS_FILE = "recent_claims.json"


class FileStructureError(Exception):
    """The file cannot be read as an export. The message is a sanitized code."""


@dataclass
class FileReport:
    name: str
    kind: str
    skipped_unchanged: bool = False
    accepted: int = 0
    rejected: int = 0
    reasons: dict[str, int] = field(default_factory=dict)


@dataclass
class IngestResult:
    run: IngestRun
    files: list[FileReport] = field(default_factory=list)
    identity: IdentityReport = field(default_factory=IdentityReport)


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _read_export(path: Path, kind: str) -> tuple[bytes, dict[str, Any]]:
    try:
        raw = path.read_bytes()
    except OSError as error:
        raise FileStructureError("file_unreadable") from error
    try:
        document = json.loads(raw)
    except ValueError as error:
        raise FileStructureError("file_not_json") from error
    if not isinstance(document, dict) or not isinstance(document.get("data"), list):
        raise FileStructureError("file_structure_invalid")
    if kind == "members":
        try:
            date.fromisoformat(str(document.get("snapshot_date")))
        except ValueError as error:
            raise FileStructureError("snapshot_date_invalid") from error
    return raw, document


def _tenant_for(session: Session, slug: str) -> Tenant:
    tenant = session.scalar(select(Tenant).where(Tenant.slug == slug))
    if tenant is None:
        tenant = Tenant(slug=slug)
        session.add(tenant)
        session.flush()
    return tenant


def _discover(data_dir: Path) -> list[tuple[Path, str]]:
    members = [(path, "members") for path in sorted(data_dir.glob(MEMBER_PAGE_PATTERN))]
    claims = [(data_dir / CLAIMS_FILE, "claims")] if (data_dir / CLAIMS_FILE).exists() else []
    return members + claims


def _load_file(
    session: Session,
    run: IngestRun,
    tenant: Tenant,
    path: Path,
    kind: str,
    existing_claim_hashes: set[str],
) -> FileReport:
    raw_bytes, document = _read_export(path, kind)
    digest = _sha256(raw_bytes)
    report = FileReport(name=path.name, kind=kind)

    already = session.scalar(
        select(SourceFile).where(
            SourceFile.tenant_id == tenant.id,
            SourceFile.name == path.name,
            SourceFile.sha256 == digest,
        )
    )
    if already is not None:
        report.skipped_unchanged = True
        return report

    snapshot = date.fromisoformat(document["snapshot_date"]) if kind == "members" else None
    source = SourceFile(
        tenant_id=tenant.id,
        name=path.name,
        kind=kind,
        sha256=digest,
        snapshot_date=snapshot,
        record_count=len(document["data"]),
        first_run_id=run.id,
    )
    session.add(source)
    session.flush()

    for position, raw in enumerate(document["data"], start=1):
        try:
            if kind == "members":
                row = validate_member(raw, snapshot)
                session.add(
                    MemberObservation(
                        tenant_id=tenant.id,
                        source_file_id=source.id,
                        position=position,
                        source_key=row.member_id,
                        snapshot_date=snapshot,
                        content_hash=_sha256(_canonical(raw).encode()),
                        payload=raw,
                    )
                )
            else:
                claim = validate_claim(raw)
                content_hash = _sha256(_canonical(raw).encode())
                if content_hash in existing_claim_hashes:
                    raise RowRejected("duplicate_claim")
                existing_claim_hashes.add(content_hash)
                session.add(
                    ClaimEvent(
                        tenant_id=tenant.id,
                        source_file_id=source.id,
                        position=position,
                        member_key=claim.member_id,
                        code=claim.code,
                        note=claim.note,
                        service_date=claim.service_date,
                        received_date=claim.received_date,
                        content_hash=content_hash,
                    )
                )
            report.accepted += 1
        except RowRejected as rejected:
            report.rejected += 1
            report.reasons[rejected.reason] = report.reasons.get(rejected.reason, 0) + 1
            session.add(
                DeadLetter(
                    tenant_id=tenant.id,
                    source_file_id=source.id,
                    position=position,
                    reason=rejected.reason,
                    payload=raw if isinstance(raw, dict) else {"value": raw},
                )
            )
    session.flush()
    return report


def ingest_directory(session: Session, tenant_slug: str, data_dir: Path) -> IngestResult:
    """Load every export in data_dir for one tenant and record the run.

    Commits on success or failure, so the run history is always kept.
    """
    tenant = _tenant_for(session, tenant_slug)
    tenant_id = tenant.id
    session.commit()  # keep the tenant even if the run below is rolled back

    run = IngestRun(tenant_id=tenant_id, status="running")
    session.add(run)
    session.flush()

    reports: list[FileReport] = []
    try:
        existing_claim_hashes = set(
            session.scalars(
                select(ClaimEvent.content_hash).where(ClaimEvent.tenant_id == tenant_id)
            )
        )
        for path, kind in _discover(data_dir):
            reports.append(_load_file(session, run, tenant, path, kind, existing_claim_hashes))
        identity = resolve_identities(session, tenant, tenant_slug)
    except FileStructureError as error:
        session.rollback()
        failed = IngestRun(
            tenant_id=tenant_id,
            status="failed",
            error_code=str(error),
            finished_at=datetime.now(UTC),
        )
        session.add(failed)
        session.commit()
        return IngestResult(run=failed, files=[])

    run.status = "succeeded"
    run.finished_at = datetime.now(UTC)
    run.members_seen = sum(r.accepted for r in reports if r.kind == "members")
    run.claims_seen = sum(r.accepted for r in reports if r.kind == "claims")
    run.rejected = sum(r.rejected for r in reports)
    session.commit()
    return IngestResult(run=run, files=reports, identity=identity)
