"""Small query helpers shared by the API, admin and metrics code."""

from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from sunfield.db.models import Tenant


def tenant_id_for(session: Session, slug: str) -> int | None:
    """The id of the tenant with this slug, or None if it has no data yet."""
    return session.scalar(select(Tenant.id).where(Tenant.slug == slug))


def count_rows(session: Session, model: Any, *where: Any) -> int:
    """Count the rows of one model that match every condition."""
    query = select(func.count()).select_from(model)
    for condition in where:
        query = query.where(condition)
    return session.scalar(query) or 0
