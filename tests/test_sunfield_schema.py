from collections.abc import Iterator
from datetime import UTC, date, datetime

import pytest
from sqlalchemy import inspect
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from app.db import Base, get_engine
from sunfield.models import (
    ClaimEvent,
    DeadLetter,
    GoldenMember,
    IdentityLink,
    IngestRun,
    MemberObservation,
    Outcome,
    SourceFile,
    Tenant,
)

SUNFIELD_TABLES = {
    "tenants",
    "ingest_runs",
    "source_files",
    "member_observations",
    "golden_members",
    "identity_links",
    "claim_events",
    "outcomes",
    "dead_letters",
}
NOW = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def clean_sunfield_tables(migrated_database: None) -> Iterator[None]:
    yield
    with Session(get_engine()) as session:
        for model in (
            DeadLetter,
            ClaimEvent,
            Outcome,
            IdentityLink,
            GoldenMember,
            MemberObservation,
            SourceFile,
            IngestRun,
            Tenant,
        ):
            session.query(model).delete()
        session.commit()


def _tenant(session: Session, slug: str) -> Tenant:
    tenant = Tenant(slug=slug, created_at=NOW)
    session.add(tenant)
    session.flush()
    return tenant


def _run_and_file(session: Session, tenant: Tenant) -> SourceFile:
    run = IngestRun(tenant_id=tenant.id, status="succeeded", started_at=NOW)
    session.add(run)
    session.flush()
    source = SourceFile(
        tenant_id=tenant.id,
        name="members_page_1.json",
        kind="members",
        sha256="a" * 64,
        snapshot_date=date(2026, 12, 14),
        first_run_id=run.id,
        created_at=NOW,
    )
    session.add(source)
    session.flush()
    return source


def _golden(session: Session, tenant: Tenant, golden_key: str) -> GoldenMember:
    member = GoldenMember(
        tenant_id=tenant.id,
        golden_key=golden_key,
        first_name="Thanh",
        last_name="Ellsworth",
        sex="M",
        birth_year=1972,
        preferred_language="en",
        phone="(909) 555-0180",
        care_manager="Chandra P.",
        risk_tier=1,
        open_gaps=["CBP", "GSD"],
        outreach_consent="granted",
        source_snapshot_date=date(2026, 12, 14),
        updated_at=NOW,
    )
    session.add(member)
    session.flush()
    return member


def test_all_sunfield_tables_exist_after_migration():
    names = set(inspect(get_engine()).get_table_names())
    assert SUNFIELD_TABLES <= names


def test_migrations_match_the_models():
    with get_engine().connect() as conn:
        context = MigrationContext.configure(conn)
        differences = compare_metadata(context, Base.metadata)
    assert differences == []


def test_tenant_slug_is_unique():
    with Session(get_engine()) as session:
        _tenant(session, "sunfield")
        session.commit()
        session.add(Tenant(slug="sunfield", created_at=NOW))
        with pytest.raises(IntegrityError):
            session.commit()


def test_golden_key_is_unique_within_a_tenant():
    with Session(get_engine()) as session:
        tenant = _tenant(session, "sunfield")
        _golden(session, tenant, "same-key")
        session.commit()
        with pytest.raises(IntegrityError):
            _golden(session, tenant, "same-key")
            session.commit()


def test_same_golden_key_is_allowed_in_two_tenants():
    with Session(get_engine()) as session:
        first = _tenant(session, "sunfield")
        second = _tenant(session, "other-plan")
        _golden(session, first, "shared-key")
        _golden(session, second, "shared-key")
        session.commit()


def test_source_key_links_once_per_tenant():
    with Session(get_engine()) as session:
        tenant = _tenant(session, "sunfield")
        member = _golden(session, tenant, "golden-1")
        session.add(
            IdentityLink(
                tenant_id=tenant.id,
                source_key="SYN-M-579712",
                golden_member_id=member.id,
                linked_at=NOW,
            )
        )
        session.commit()
        session.add(
            IdentityLink(
                tenant_id=tenant.id,
                source_key="SYN-M-579712",
                golden_member_id=member.id,
                linked_at=NOW,
            )
        )
        with pytest.raises(IntegrityError):
            session.commit()


def test_member_observation_position_is_unique_per_file():
    with Session(get_engine()) as session:
        tenant = _tenant(session, "sunfield")
        source = _run_and_file(session, tenant)
        row = {
            "tenant_id": tenant.id,
            "source_file_id": source.id,
            "position": 1,
            "source_key": "SYN-M-579712",
            "snapshot_date": date(2026, 12, 14),
            "content_hash": "b" * 64,
            "payload": {"member_id": "SYN-M-579712"},
        }
        session.add(MemberObservation(**row))
        session.commit()
        session.add(MemberObservation(**row))
        with pytest.raises(IntegrityError):
            session.commit()


def test_identical_claim_is_stored_once_per_tenant():
    with Session(get_engine()) as session:
        tenant = _tenant(session, "sunfield")
        source = _run_and_file(session, tenant)
        claim = {
            "tenant_id": tenant.id,
            "source_file_id": source.id,
            "position": 1,
            "member_key": "SYN-M-763800",
            "code": "GSD",
            "note": "closes_gap",
            "service_date": date(2026, 12, 18),
            "received_date": date(2026, 12, 20),
            "content_hash": "c" * 64,
        }
        session.add(ClaimEvent(**claim))
        session.commit()
        session.add(ClaimEvent(**{**claim, "position": 2}))
        with pytest.raises(IntegrityError):
            session.commit()


def test_outcome_event_id_is_unique_per_tenant():
    with Session(get_engine()) as session:
        tenant = _tenant(session, "sunfield")
        member = _golden(session, tenant, "golden-1")
        event = {
            "tenant_id": tenant.id,
            "golden_member_id": member.id,
            "event_id": "11111111-1111-1111-1111-111111111111",
            "contacted_at": NOW,
            "outcome": "reached",
            "created_at": NOW,
        }
        session.add(Outcome(**event))
        session.commit()
        session.add(Outcome(**event))
        with pytest.raises(IntegrityError):
            session.commit()


def test_dead_letter_position_is_unique_per_file():
    with Session(get_engine()) as session:
        tenant = _tenant(session, "sunfield")
        source = _run_and_file(session, tenant)
        dead = {
            "tenant_id": tenant.id,
            "source_file_id": source.id,
            "position": 7,
            "reason": "invalid_phone",
            "payload": None,
            "created_at": NOW,
        }
        session.add(DeadLetter(**dead))
        session.commit()
        session.add(DeadLetter(**dead))
        with pytest.raises(IntegrityError):
            session.commit()
