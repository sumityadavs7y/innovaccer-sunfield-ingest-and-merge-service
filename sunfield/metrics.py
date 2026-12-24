"""Prometheus text metrics. Counts only: no member IDs, names, phones or payloads.

Request counters live in this process, so run one uvicorn worker per container. Gauges are read
from the database at scrape time.
"""

import threading
from collections import Counter

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from sunfield.models import DeadLetter, GoldenMember, IngestRun, Tenant

_lock = threading.Lock()
_requests: Counter[tuple[str, str, int]] = Counter()


def record_request(method: str, route: str, status: int) -> None:
    with _lock:
        _requests[(method, route, status)] += 1


def reset_requests() -> None:
    with _lock:
        _requests.clear()


def _escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def render(session: Session, tenant_slug: str) -> str:
    lines = [
        "# HELP sunfield_http_requests_total HTTP requests by method, route template and status.",
        "# TYPE sunfield_http_requests_total counter",
    ]
    with _lock:
        snapshot = sorted(_requests.items())
    for (method, route, status), total in snapshot:
        lines.append(
            f'sunfield_http_requests_total{{method="{_escape(method)}",'
            f'route="{_escape(route)}",status="{status}"}} {total}'
        )

    tenant_id = session.scalar(select(Tenant.id).where(Tenant.slug == tenant_slug))
    golden = eligible = dead = 0
    last_failed = 0
    if tenant_id is not None:
        golden = (
            session.scalar(
                select(func.count())
                .select_from(GoldenMember)
                .where(GoldenMember.tenant_id == tenant_id)
            )
            or 0
        )
        eligible = (
            session.scalar(
                select(func.count())
                .select_from(GoldenMember)
                .where(
                    GoldenMember.tenant_id == tenant_id, GoldenMember.outreach_eligible.is_(True)
                )
            )
            or 0
        )
        dead = (
            session.scalar(
                select(func.count())
                .select_from(DeadLetter)
                .where(DeadLetter.tenant_id == tenant_id)
            )
            or 0
        )
        latest = session.scalar(
            select(IngestRun.status)
            .where(IngestRun.tenant_id == tenant_id)
            .order_by(IngestRun.id.desc())
            .limit(1)
        )
        last_failed = 1 if latest == "failed" else 0

    for name, help_text, value in (
        ("sunfield_golden_members", "Golden member records for the tenant.", golden),
        ("sunfield_outreach_eligible", "Members eligible for outreach.", eligible),
        ("sunfield_dead_letters", "Rows rejected at ingest.", dead),
        ("sunfield_last_ingest_failed", "1 if the latest ingest run failed.", last_failed),
    ):
        lines += [f"# HELP {name} {help_text}", f"# TYPE {name} gauge", f"{name} {value}"]
    return "\n".join(lines) + "\n"
