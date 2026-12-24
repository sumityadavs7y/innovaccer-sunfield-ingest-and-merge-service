from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from sunfield.api.app import create_app
from sunfield.db.engine import get_engine
from sunfield.db.models import GoldenMember, Tenant
from sunfield.ingest import ingest_directory
from sunfield.settings import SunfieldSettings

ROOT = Path(__file__).resolve().parent.parent
REAL_DATA = ROOT / "data"
TOKEN = "test-token-sunfield-0123456789abcdef"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture()
def settings() -> SunfieldSettings:
    return SunfieldSettings(_env_file=None, api_tokens=[TOKEN])


@pytest.fixture()
def client(settings: SunfieldSettings, migrated_database: None) -> Iterator[TestClient]:
    with TestClient(create_app(settings)) as test_client:
        yield test_client


@pytest.fixture()
def loaded(migrated_database: None) -> None:
    with Session(get_engine()) as session:
        ingest_directory(session, "sunfield", REAL_DATA)


def _db_members(manager: str, gap: str | None = None) -> int:
    """How many members this manager has, optionally with an open gap. Read from the DB."""
    with Session(get_engine()) as session:
        tenant = session.scalar(select(Tenant).where(Tenant.slug == "sunfield"))
        members = session.scalars(
            select(GoldenMember).where(
                GoldenMember.tenant_id == tenant.id, GoldenMember.care_manager == manager
            )
        ).all()
        return sum(1 for m in members if gap is None or gap in m.open_gaps)


def _db_worklist_size(manager: str) -> int:
    """Eligible members with at least one open gap for this manager. Read from the DB."""
    with Session(get_engine()) as session:
        tenant = session.scalar(select(Tenant).where(Tenant.slug == "sunfield"))
        members = session.scalars(
            select(GoldenMember).where(
                GoldenMember.tenant_id == tenant.id,
                GoldenMember.care_manager == manager,
                GoldenMember.outreach_eligible.is_(True),
            )
        ).all()
        return sum(1 for m in members if m.open_gaps)


# Authentication and tenancy


def test_health_and_readiness_need_no_token(client):
    assert client.get("/health").status_code == 200
    assert client.get("/ready").status_code == 200


def test_a_request_without_a_token_is_refused(client, loaded):
    response = client.post("/v1/members/lookup", json={"member_id": "SYN-M-645076"})
    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"] == "Bearer"


@pytest.mark.parametrize(
    "header",
    [
        "Bearer wrong-token-value-that-is-not-configured",
        "Basic dGVzdDp0ZXN0",
        "Bearer ",
        TOKEN,
    ],
)
def test_a_wrong_or_malformed_token_is_refused(client, loaded, header):
    response = client.post(
        "/v1/members/lookup",
        json={"member_id": "SYN-M-645076"},
        headers={"Authorization": header},
    )
    assert response.status_code == 401


def test_with_no_tokens_configured_nobody_gets_in(migrated_database, loaded):
    closed = SunfieldSettings(_env_file=None, api_tokens=[])
    with TestClient(create_app(closed)) as client:
        response = client.post(
            "/v1/members/lookup", json={"member_id": "SYN-M-645076"}, headers=AUTH
        )
    assert response.status_code == 401


def test_the_caller_cannot_choose_the_tenant(migrated_database, loaded):
    """Another tenant's data is loaded, but the token only ever reads the default tenant."""
    with Session(get_engine()) as session:
        ingest_directory(session, "other-plan", REAL_DATA)
        default_key = session.scalar(
            select(GoldenMember.golden_key)
            .join(Tenant, Tenant.id == GoldenMember.tenant_id)
            .where(Tenant.slug == "sunfield", GoldenMember.golden_key != "")
            .order_by(GoldenMember.golden_key)
        )
    settings = SunfieldSettings(_env_file=None, api_tokens=[TOKEN])
    with TestClient(create_app(settings)) as client:
        response = client.get("/v1/members", params={"limit": 200}, headers=AUTH)
    keys = {item["golden_key"] for item in response.json()["items"]}
    assert default_key in keys
    other_keys = set(
        Session(get_engine()).scalars(
            select(GoldenMember.golden_key)
            .join(Tenant, Tenant.id == GoldenMember.tenant_id)
            .where(Tenant.slug == "other-plan")
        )
    )
    assert keys.isdisjoint(other_keys)


# Member lookup


def test_lookup_returns_an_eligible_member_with_a_phone(client, loaded):
    response = client.post("/v1/members/lookup", json={"member_id": "SYN-M-645076"}, headers=AUTH)

    assert response.status_code == 200
    body = response.json()
    assert body["member_id"] == "SYN-M-645076"
    assert body["outreach_eligible"] is True
    assert body["phone"] is not None
    assert body["eligibility_reasons"] == []


def test_lookup_hides_the_phone_and_explains_when_not_eligible(client, loaded):
    response = client.post("/v1/members/lookup", json={"member_id": "SYN-M-579712"}, headers=AUTH)

    body = response.json()
    assert response.status_code == 200
    assert body["outreach_eligible"] is False
    assert body["phone"] is None
    assert body["eligibility_reasons"] == ["consent_revoked", "phone_shared_needs_review"]


def test_lookup_of_an_unknown_member_is_404(client, loaded):
    response = client.post("/v1/members/lookup", json={"member_id": "SYN-M-000001"}, headers=AUTH)
    assert response.status_code == 404


def test_lookup_rejects_a_malformed_id(client, loaded):
    response = client.post("/v1/members/lookup", json={"member_id": "not-an-id"}, headers=AUTH)
    assert response.status_code == 422


def test_a_member_id_in_the_path_is_not_routed(client, loaded):
    response = client.get("/v1/members/SYN-M-645076", headers=AUTH)
    assert response.status_code == 404


# Search


def test_search_by_care_manager_returns_only_that_managers_members(client, loaded):
    response = client.get("/v1/members", params={"care_manager": "Chandra P."}, headers=AUTH)

    body = response.json()
    assert response.status_code == 200
    assert body["items"]
    assert all(item["care_manager"] == "Chandra P." for item in body["items"])
    assert len(body["items"]) == _db_members("Chandra P.")


def test_search_by_open_gap_returns_only_members_with_that_gap(client, loaded):
    response = client.get(
        "/v1/members", params={"care_manager": "Chandra P.", "open_gap": "GSD"}, headers=AUTH
    )

    items = response.json()["items"]
    assert items
    assert all("GSD" in item["open_gaps"] for item in items)
    assert len(items) == _db_members("Chandra P.", "GSD")


def test_search_pages_do_not_overlap_and_keep_their_order(client, loaded):
    first = client.get("/v1/members", params={"limit": 3, "offset": 0}, headers=AUTH).json()
    second = client.get("/v1/members", params={"limit": 3, "offset": 3}, headers=AUTH).json()

    first_keys = [i["golden_key"] for i in first["items"]]
    second_keys = [i["golden_key"] for i in second["items"]]
    assert len(first_keys) == 3 and len(second_keys) == 3
    assert set(first_keys).isdisjoint(second_keys)
    assert first_keys == sorted(first_keys)


def test_search_hides_phones_of_members_who_are_not_eligible(client, loaded):
    items = client.get("/v1/members", params={"limit": 200}, headers=AUTH).json()["items"]
    assert items
    for item in items:
        if not item["outreach_eligible"]:
            assert item["phone"] is None


@pytest.mark.parametrize(
    "params",
    [
        {"limit": 0},
        {"limit": 201},
        {"offset": -1},
        {"open_gap": "HBA1C"},
        {"care_manager": ""},
    ],
)
def test_search_rejects_out_of_range_input(client, loaded, params):
    assert client.get("/v1/members", params=params, headers=AUTH).status_code == 422


# Worklist


def test_the_worklist_is_ranked_from_one_and_only_holds_eligible_members(client, loaded):
    response = client.get("/v1/worklist", params={"care_manager": "Chandra P."}, headers=AUTH)

    body = response.json()
    assert response.status_code == 200
    assert body["care_manager"] == "Chandra P."
    ranks = [entry["rank"] for entry in body["items"]]
    assert ranks == list(range(1, len(ranks) + 1))
    assert ranks
    assert len(ranks) == _db_worklist_size("Chandra P.")
    for entry in body["items"]:
        assert entry["member"]["outreach_eligible"] is True
        assert entry["member"]["phone"] is not None
        assert entry["member"]["open_gaps"]


def test_an_unknown_care_manager_gets_an_empty_worklist(client, loaded):
    response = client.get("/v1/worklist", params={"care_manager": "Nobody X."}, headers=AUTH)
    assert response.status_code == 200
    assert response.json()["items"] == []


def test_the_worklist_needs_a_care_manager(client, loaded):
    assert client.get("/v1/worklist", headers=AUTH).status_code == 422
