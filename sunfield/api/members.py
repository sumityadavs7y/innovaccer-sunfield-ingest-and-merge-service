"""The Sunfield member API. Every route is scoped to the tenant that the bearer token maps to.

Member IDs never appear in a URL. Lookup takes the ID in a JSON body. Search and the worklist
take only a care manager name and a gap code in the query string.
"""

import secrets
from datetime import date, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import String, cast, func, select
from sqlalchemy.orm import Session

from sunfield.db.engine import get_session
from sunfield.db.models import GoldenMember, IdentityLink, Tenant
from sunfield.domain.priority import worklist as ranked_worklist
from sunfield.domain.today import TodayRules, todays_twenty
from sunfield.domain.validation import MEMBER_ID_PATTERN

router = APIRouter(prefix="/v1")
SessionDep = Annotated[Session, Depends(get_session)]
GapCode = Literal["GSD", "CBP"]


class MemberOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    golden_key: str
    member_id: str
    first_name: str
    last_name: str
    sex: str
    birth_year: int
    preferred_language: str
    care_manager: str
    risk_tier: int
    open_gaps: list[str]
    last_contact_at: datetime | None
    last_contact_outcome: str | None
    outreach_consent: str
    deceased_date: date | None
    outreach_eligible: bool
    eligibility_reasons: list[str]
    phone: str | None = Field(
        default=None, description="Shown only when the member is eligible for outreach."
    )


class LookupIn(BaseModel):
    member_id: str = Field(pattern=MEMBER_ID_PATTERN)


class SearchOut(BaseModel):
    items: list[MemberOut]
    limit: int
    offset: int


class WorklistEntryOut(BaseModel):
    rank: int
    member: MemberOut


class WorklistOut(BaseModel):
    care_manager: str
    items: list[WorklistEntryOut]


class TodayEntryOut(BaseModel):
    rank: int
    score: float
    member: MemberOut


class TodayOut(BaseModel):
    care_manager: str
    as_of: date | None = Field(
        description="Snapshot date the list is built from. Not the server clock."
    )
    items: list[TodayEntryOut]


def _bearer(authorization: str | None) -> str | None:
    if not authorization or not authorization.startswith("Bearer "):
        return None
    token = authorization.removeprefix("Bearer ").strip()
    return token or None


def _token_is_valid(token: str, allowed: list[str]) -> bool:
    """Compare against every configured token in constant time, so timing does not reveal one."""
    valid = False
    for known in allowed:
        if secrets.compare_digest(token.encode(), known.encode()):
            valid = True
    return valid


def current_tenant(
    request: Request,
    session: SessionDep,
    authorization: Annotated[str | None, Header()] = None,
) -> Tenant:
    """A valid token reads the default tenant. The caller never chooses the tenant."""
    settings = request.app.state.sunfield_settings
    token = _bearer(authorization)
    if token is None or not _token_is_valid(token, settings.api_tokens):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="missing or invalid token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    tenant = session.scalar(select(Tenant).where(Tenant.slug == settings.tenant_id))
    if tenant is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="tenant has no data")
    return tenant


TenantDep = Annotated[Tenant, Depends(current_tenant)]


def _source_keys(session: Session, tenant_id: int, golden_ids: list[int]) -> dict[int, str]:
    if not golden_ids:
        return {}
    rows = session.execute(
        select(IdentityLink.golden_member_id, IdentityLink.source_key).where(
            IdentityLink.tenant_id == tenant_id, IdentityLink.golden_member_id.in_(golden_ids)
        )
    ).all()
    return {golden_id: source_key for golden_id, source_key in rows}


def _member_out(member: GoldenMember, source_key: str) -> MemberOut:
    return MemberOut(
        golden_key=member.golden_key,
        member_id=source_key,
        first_name=member.first_name,
        last_name=member.last_name,
        sex=member.sex,
        birth_year=member.birth_year,
        preferred_language=member.preferred_language,
        care_manager=member.care_manager,
        risk_tier=member.risk_tier,
        open_gaps=list(member.open_gaps),
        last_contact_at=member.last_contact_at,
        last_contact_outcome=member.last_contact_outcome,
        outreach_consent=member.outreach_consent,
        deceased_date=member.deceased_date,
        outreach_eligible=member.outreach_eligible,
        eligibility_reasons=list(member.eligibility_reasons),
        phone=member.phone if member.outreach_eligible else None,
    )


@router.post("/members/lookup", response_model=MemberOut)
def lookup_member(payload: LookupIn, tenant: TenantDep, session: SessionDep) -> MemberOut:
    link = session.scalar(
        select(IdentityLink).where(
            IdentityLink.tenant_id == tenant.id, IdentityLink.source_key == payload.member_id
        )
    )
    if link is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="member not found")
    member = session.get(GoldenMember, link.golden_member_id)
    return _member_out(member, payload.member_id)


@router.get("/members", response_model=SearchOut)
def search_members(
    tenant: TenantDep,
    session: SessionDep,
    care_manager: Annotated[str | None, Query(min_length=1, max_length=100)] = None,
    open_gap: GapCode | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> SearchOut:
    # Filter, order and page in the database, so a search reads only one page of rows.
    query = select(GoldenMember).where(GoldenMember.tenant_id == tenant.id)
    if care_manager is not None:
        query = query.where(GoldenMember.care_manager == care_manager.strip())
    if open_gap is not None:
        # open_gaps is a JSON list stored as text. The gap code is a fixed GSD or CBP literal,
        # so matching its quoted form is exact on both SQLite and PostgreSQL.
        query = query.where(cast(GoldenMember.open_gaps, String).like(f'%"{open_gap}"%'))
    page = list(
        session.scalars(query.order_by(GoldenMember.golden_key).offset(offset).limit(limit)).all()
    )
    keys = _source_keys(session, tenant.id, [m.id for m in page])
    return SearchOut(
        items=[_member_out(m, keys[m.id]) for m in page],
        limit=limit,
        offset=offset,
    )


@router.get("/worklist", response_model=WorklistOut)
def worklist(
    tenant: TenantDep,
    session: SessionDep,
    care_manager: Annotated[str, Query(min_length=1, max_length=100)],
) -> WorklistOut:
    name = care_manager.strip()
    ranked = ranked_worklist(session, tenant.id, name)
    keys = _source_keys(session, tenant.id, [entry.member.id for entry in ranked])
    return WorklistOut(
        care_manager=name,
        items=[
            WorklistEntryOut(
                rank=entry.rank,
                member=_member_out(entry.member, keys[entry.member.id]),
            )
            for entry in ranked
        ],
    )


@router.get("/worklist/today", response_model=TodayOut)
def todays_list(
    request: Request,
    tenant: TenantDep,
    session: SessionDep,
    care_manager: Annotated[str, Query(min_length=1, max_length=100)],
) -> TodayOut:
    """Today's 20 for one care manager: the members to call today, most urgent first."""
    settings = request.app.state.sunfield_settings
    rules = TodayRules(
        measure_year_end=settings.measure_year_end,
        window_days=settings.window_days,
        in_window_weight=settings.in_window_weight if settings.today_weighting else 1.0,
        never_contacted_weeks=settings.never_contacted_weeks,
    )
    # "Today" is the data's snapshot date, so the list is reproducible and says what it is based on.
    today = session.scalar(
        select(func.max(GoldenMember.source_snapshot_date)).where(
            GoldenMember.tenant_id == tenant.id
        )
    )
    name = care_manager.strip()
    if today is None:
        return TodayOut(care_manager=name, as_of=None, items=[])
    entries = todays_twenty(session, tenant.id, name, today, rules)
    keys = _source_keys(session, tenant.id, [e.member.id for e in entries])
    return TodayOut(
        care_manager=name,
        as_of=today,
        items=[
            TodayEntryOut(
                rank=e.rank,
                score=e.score,
                member=_member_out(e.member, keys[e.member.id]),
            )
            for e in entries
        ],
    )
