"""Load the Sunfield export files for one tenant. Re-running with the same input is a no-op.

Files are identified by the SHA-256 of their bytes, so a renamed copy of a file that was
already loaded is skipped. Rows are identified by a hash of their content, so a file that
repeats rows already stored (for example, reformatted) adds only what is new.

Accepted rows become observations or claim events. Rejected rows become dead letters with
a short reason code. A file that is not valid JSON, or has the wrong top-level shape, fails
the whole run with a sanitized code, and so does any unexpected error. Each run rolls back as
a unit, so a failed run never leaves partial rows behind. Nothing from the files is logged.
"""

import hashlib
import json
import logging
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from sunfield.db.models import (
    ClaimEvent,
    DeadLetter,
    IngestRun,
    MemberObservation,
    SourceFile,
    Tenant,
)
from sunfield.domain.identity import IdentityReport, resolve_identities
from sunfield.domain.validation import RowRejected, validate_claim, validate_member

MEMBER_PAGE_PATTERN = "members_page_*.json"
CLAIMS_FILE = "recent_claims.json"
logger = logging.getLogger("sunfield.ingest")


class FileStructureError(Exception):
    """The file cannot be read as an export. The message is a sanitized code."""


@dataclass
class FileReport:
    name: str
    kind: str
    skipped_unchanged: bool = False
    accepted: int = 0
    duplicates: int = 0
    rejected: int = 0
    reasons: dict[str, int] = field(default_factory=dict)


@dataclass
class IngestResult:
    run: IngestRun
    files: list[FileReport] = field(default_factory=list)
    identity: IdentityReport = field(default_factory=IdentityReport)


@dataclass
class _Seen:
    """Content already stored for this tenant. Loaded once per run."""

    observations: set[tuple[date, str]]
    claims: set[str]
    dead_letters: set[str]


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


def _load_seen(session: Session, tenant_id: int) -> _Seen:
    observations = set(
        session.execute(
            select(MemberObservation.snapshot_date, MemberObservation.content_hash).where(
                MemberObservation.tenant_id == tenant_id
            )
        ).all()
    )
    claims = set(
        session.scalars(select(ClaimEvent.content_hash).where(ClaimEvent.tenant_id == tenant_id))
    )
    dead = set(
        session.scalars(select(DeadLetter.content_hash).where(DeadLetter.tenant_id == tenant_id))
    )
    return _Seen(observations=observations, claims=claims, dead_letters=dead)


def _add_member(
    session, tenant, source, position, raw, snapshot, content_hash, seen, report
) -> None:
    row = validate_member(raw, snapshot)
    key = (snapshot, content_hash)
    if key in seen.observations:
        report.duplicates += 1
        return
    seen.observations.add(key)
    session.add(
        MemberObservation(
            tenant_id=tenant.id,
            source_file_id=source.id,
            position=position,
            source_key=row.member_id,
            snapshot_date=snapshot,
            content_hash=content_hash,
            payload=raw,
        )
    )
    report.accepted += 1


def _add_claim(session, tenant, source, position, raw, content_hash, seen, report) -> None:
    claim = validate_claim(raw)
    if content_hash in seen.claims:
        report.duplicates += 1
        return
    seen.claims.add(content_hash)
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


def _add_dead_letter(
    session, tenant, source, position, raw, content_hash, seen, report, rejected
) -> None:
    if content_hash in seen.dead_letters:
        report.duplicates += 1
        return
    seen.dead_letters.add(content_hash)
    report.rejected += 1
    report.reasons[rejected.reason] = report.reasons.get(rejected.reason, 0) + 1
    session.add(
        DeadLetter(
            tenant_id=tenant.id,
            source_file_id=source.id,
            position=position,
            reason=rejected.reason,
            content_hash=content_hash,
            payload=raw if isinstance(raw, dict) else {"value": raw},
        )
    )


def _load_file(
    session: Session,
    run: IngestRun,
    tenant: Tenant,
    path: Path,
    kind: str,
    seen: _Seen,
) -> FileReport:
    raw_bytes, document = _read_export(path, kind)
    digest = _sha256(raw_bytes)
    report = FileReport(name=path.name, kind=kind)

    already = session.scalar(
        select(SourceFile.id).where(SourceFile.tenant_id == tenant.id, SourceFile.sha256 == digest)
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
        content_hash = _sha256(_canonical(raw).encode())
        try:
            if kind == "members":
                _add_member(
                    session, tenant, source, position, raw, snapshot, content_hash, seen, report
                )
            else:
                _add_claim(session, tenant, source, position, raw, content_hash, seen, report)
        except RowRejected as rejected:
            _add_dead_letter(
                session, tenant, source, position, raw, content_hash, seen, report, rejected
            )
    session.flush()
    return report


def run_summary(run: IngestRun) -> dict[str, Any]:
    """The counts and status of one run. The only summary the CLI prints and the log records."""
    return {
        "run_id": run.id,
        "status": run.status,
        "error_code": run.error_code,
        "files_loaded": run.files_loaded,
        "files_skipped": run.files_skipped,
        "observations_added": run.observations_added,
        "claims_added": run.claims_added,
        "dead_lettered": run.dead_lettered,
        "duplicates_skipped": run.duplicates_skipped,
        "golden_created": run.golden_created,
        "golden_updated": run.golden_updated,
    }


def _failed_run(tenant_id: int, code: str) -> IngestRun:
    return IngestRun(
        tenant_id=tenant_id,
        status="failed",
        error_code=code,
        finished_at=datetime.now(UTC),
    )


def ingest_directory(session: Session, tenant_slug: str, data_dir: Path) -> IngestResult:
    """Load every export in data_dir for one tenant and record the run.

    Always commits a run record, whether the run succeeded or failed.
    """
    tenant = _tenant_for(session, tenant_slug)
    tenant_id = tenant.id
    session.commit()  # keep the tenant even if the run below is rolled back

    run = IngestRun(tenant_id=tenant_id, status="running")
    session.add(run)
    session.flush()

    reports: list[FileReport] = []
    try:
        seen = _load_seen(session, tenant_id)
        for path, kind in _discover(data_dir):
            reports.append(_load_file(session, run, tenant, path, kind, seen))
        identity = resolve_identities(session, tenant, tenant_slug)
    except FileStructureError as error:
        session.rollback()
        failed = _failed_run(tenant_id, str(error))
        session.add(failed)
        session.commit()
        logger.warning(
            "ingest_failed", extra={"run_id": failed.id, "error_code": failed.error_code}
        )
        return IngestResult(run=failed)
    except Exception as error:
        session.rollback()
        failed = _failed_run(tenant_id, "internal_error")
        session.add(failed)
        session.commit()
        # Log the exception type only. Its message can contain row values.
        logger.error(
            "ingest_crashed",
            extra={"run_id": failed.id, "error_type": type(error).__name__},
        )
        return IngestResult(run=failed)

    run.status = "succeeded"
    run.finished_at = datetime.now(UTC)
    run.files_loaded = sum(1 for r in reports if not r.skipped_unchanged)
    run.files_skipped = sum(1 for r in reports if r.skipped_unchanged)
    run.observations_added = sum(r.accepted for r in reports if r.kind == "members")
    run.claims_added = sum(r.accepted for r in reports if r.kind == "claims")
    run.dead_lettered = sum(r.rejected for r in reports)
    run.duplicates_skipped = sum(r.duplicates for r in reports)
    run.golden_created = identity.golden_created
    run.golden_updated = identity.golden_updated
    session.commit()
    logger.info("ingest_succeeded", extra=run_summary(run))
    return IngestResult(run=run, files=reports, identity=identity)
