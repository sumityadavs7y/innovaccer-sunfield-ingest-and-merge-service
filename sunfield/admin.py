"""Admin status: ingest runs, counts and dead-letter totals for the default tenant.

Only counts, run history, and dead-letter reason codes are shown. No member names, IDs,
phone numbers or dead-letter payloads. The page is public because browsers cannot send the
API token. It exposes totals only, so it should still sit behind the network boundary.
"""

import html
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from sunfield.db import get_session
from sunfield.models import (
    ClaimEvent,
    DeadLetter,
    GapClosure,
    GoldenMember,
    IdentityLink,
    IngestRun,
    MemberObservation,
    MergeAudit,
    SourceFile,
    Tenant,
)

router = APIRouter(prefix="/admin")
SessionDep = Annotated[Session, Depends(get_session)]
RECENT_RUNS = 20


class RunOut(BaseModel):
    run_id: int
    status: str
    started_at: datetime
    finished_at: datetime | None
    error_code: str | None
    files_loaded: int
    files_skipped: int
    observations_added: int
    claims_added: int
    dead_lettered: int
    duplicates_skipped: int
    golden_created: int
    golden_updated: int


class CountsOut(BaseModel):
    source_files: int
    member_observations: int
    claim_events: int
    golden_members: int
    outreach_eligible: int
    identity_links: int
    gap_closures: int
    dead_letters: int
    dead_letters_by_reason: dict[str, int]


class StatusOut(BaseModel):
    tenant: str | None
    counts: CountsOut
    runs: list[RunOut]


def _count(session: Session, model: Any, *where: Any) -> int:
    query = select(func.count()).select_from(model)
    for condition in where:
        query = query.where(condition)
    return session.scalar(query) or 0


def build_status(session: Session, tenant_slug: str) -> StatusOut:
    tenant = session.scalar(select(Tenant).where(Tenant.slug == tenant_slug))
    if tenant is None:
        empty = CountsOut(
            source_files=0,
            member_observations=0,
            claim_events=0,
            golden_members=0,
            outreach_eligible=0,
            identity_links=0,
            gap_closures=0,
            dead_letters=0,
            dead_letters_by_reason={},
        )
        return StatusOut(tenant=None, counts=empty, runs=[])

    tid = tenant.id
    reasons = session.execute(
        select(DeadLetter.reason, func.count())
        .where(DeadLetter.tenant_id == tid)
        .group_by(DeadLetter.reason)
        .order_by(DeadLetter.reason)
    ).all()
    counts = CountsOut(
        source_files=_count(session, SourceFile, SourceFile.tenant_id == tid),
        member_observations=_count(session, MemberObservation, MemberObservation.tenant_id == tid),
        claim_events=_count(session, ClaimEvent, ClaimEvent.tenant_id == tid),
        golden_members=_count(session, GoldenMember, GoldenMember.tenant_id == tid),
        outreach_eligible=_count(
            session,
            GoldenMember,
            GoldenMember.tenant_id == tid,
            GoldenMember.outreach_eligible.is_(True),
        ),
        identity_links=_count(session, IdentityLink, IdentityLink.tenant_id == tid),
        gap_closures=_count(session, GapClosure, GapClosure.tenant_id == tid),
        dead_letters=_count(session, DeadLetter, DeadLetter.tenant_id == tid),
        dead_letters_by_reason={reason: total for reason, total in reasons},
    )
    runs = session.scalars(
        select(IngestRun)
        .where(IngestRun.tenant_id == tid)
        .order_by(IngestRun.id.desc())
        .limit(RECENT_RUNS)
    ).all()
    return StatusOut(
        tenant=tenant.slug,
        counts=counts,
        runs=[
            RunOut(
                run_id=r.id,
                status=r.status,
                started_at=r.started_at,
                finished_at=r.finished_at,
                error_code=r.error_code,
                files_loaded=r.files_loaded,
                files_skipped=r.files_skipped,
                observations_added=r.observations_added,
                claims_added=r.claims_added,
                dead_lettered=r.dead_lettered,
                duplicates_skipped=r.duplicates_skipped,
                golden_created=r.golden_created,
                golden_updated=r.golden_updated,
            )
            for r in runs
        ],
    )


def _cell(value: object) -> str:
    return html.escape("" if value is None else str(value))


def render_html(status: StatusOut) -> str:
    counts = status.counts
    count_rows = "".join(
        f"<tr><th>{_cell(label)}</th><td>{_cell(value)}</td></tr>"
        for label, value in (
            ("Source files", counts.source_files),
            ("Member observations", counts.member_observations),
            ("Golden members", counts.golden_members),
            ("Outreach eligible", counts.outreach_eligible),
            ("Identity links", counts.identity_links),
            ("Claim events", counts.claim_events),
            ("Gap closures", counts.gap_closures),
            ("Dead letters", counts.dead_letters),
        )
    )
    reason_rows = (
        "".join(
            f"<tr><td>{_cell(reason)}</td><td>{_cell(total)}</td></tr>"
            for reason, total in counts.dead_letters_by_reason.items()
        )
        or "<tr><td colspan='2'>none</td></tr>"
    )
    run_rows = (
        "".join(
            "<tr>"
            + "".join(
                f"<td>{_cell(value)}</td>"
                for value in (
                    r.run_id,
                    r.status,
                    r.started_at.isoformat(timespec="seconds"),
                    r.error_code,
                    r.files_loaded,
                    r.files_skipped,
                    r.observations_added,
                    r.claims_added,
                    r.dead_lettered,
                    r.duplicates_skipped,
                    r.golden_created,
                    r.golden_updated,
                )
            )
            + "</tr>"
            for r in status.runs
        )
        or "<tr><td colspan='12'>no ingest runs yet</td></tr>"
    )
    tenant = _cell(status.tenant or "not loaded yet")
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<title>Sunfield admin</title>
<style>
body {{ font-family: system-ui, sans-serif; margin: 2rem; color: #1b1b1b; }}
table {{ border-collapse: collapse; margin-bottom: 2rem; }}
th, td {{ border: 1px solid #ccc; padding: 0.35rem 0.6rem; text-align: left; }}
th {{ background: #f4f4f4; }}
</style></head>
<body>
<h1>Sunfield ingest status</h1>
<p>Tenant: <strong>{tenant}</strong>. Counts only. No member data is shown.</p>
<h2>Counts</h2>
<table>{count_rows}</table>
<h2>Dead letters by reason</h2>
<table><tr><th>Reason</th><th>Rows</th></tr>{reason_rows}</table>
<h2>Recent ingest runs</h2>
<table>
<tr><th>Run</th><th>Status</th><th>Started (UTC)</th><th>Error</th><th>Files loaded</th>
<th>Files skipped</th><th>Observations added</th><th>Claims added</th><th>Dead lettered</th>
<th>Duplicates skipped</th><th>Golden created</th><th>Golden updated</th></tr>
{run_rows}
</table>
</body></html>"""


@router.get("/status", response_model=StatusOut)
def admin_status(request: Request, session: SessionDep) -> StatusOut:
    return build_status(session, request.app.state.sunfield_settings.tenant_id)


@router.get("", response_class=HTMLResponse)
def admin_page(request: Request, session: SessionDep) -> HTMLResponse:
    status_out = build_status(session, request.app.state.sunfield_settings.tenant_id)
    return HTMLResponse(render_html(status_out))


class AuditOut(BaseModel):
    id: int
    golden_member_id: int
    change: str
    field: str | None
    before_hash: str | None
    after_hash: str | None
    snapshot_date: Any
    changed_at: datetime


class DeadLetterOut(BaseModel):
    id: int
    reason: str
    position: int
    source_file: str
    created_at: datetime


@router.get("/audit", response_model=list[AuditOut])
def merge_audit(
    request: Request,
    session: SessionDep,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> list[AuditOut]:
    """Recent changes to golden members. Fingerprints only, never the values."""
    tenant_id = session.scalar(
        select(Tenant.id).where(Tenant.slug == request.app.state.sunfield_settings.tenant_id)
    )
    if tenant_id is None:
        return []
    rows = session.scalars(
        select(MergeAudit)
        .where(MergeAudit.tenant_id == tenant_id)
        .order_by(MergeAudit.id.desc())
        .limit(limit)
    )
    return [AuditOut.model_validate(r, from_attributes=True) for r in rows]


@router.get("/dead-letters", response_model=list[DeadLetterOut])
def dead_letter_review(
    request: Request,
    session: SessionDep,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> list[DeadLetterOut]:
    """Recent rejected rows for review: reason, position and source file. No payloads."""
    tenant_id = session.scalar(
        select(Tenant.id).where(Tenant.slug == request.app.state.sunfield_settings.tenant_id)
    )
    if tenant_id is None:
        return []
    rows = session.execute(
        select(DeadLetter, SourceFile.name)
        .join(SourceFile, SourceFile.id == DeadLetter.source_file_id)
        .where(DeadLetter.tenant_id == tenant_id)
        .order_by(DeadLetter.id.desc())
        .limit(limit)
    ).all()
    return [
        DeadLetterOut(
            id=dl.id,
            reason=dl.reason,
            position=dl.position,
            source_file=name,
            created_at=dl.created_at,
        )
        for dl, name in rows
    ]
