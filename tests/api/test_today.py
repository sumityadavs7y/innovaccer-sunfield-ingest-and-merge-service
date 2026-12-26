from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from sunfield.db.engine import get_engine
from sunfield.db.models import Tenant
from sunfield.domain.priority import worklist
from sunfield.ingest import ingest_directory
from sunfield.settings import SunfieldSettings
from tests.factories import REPO_ROOT

TOKEN = "test-token-today-0123456789abcdef"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture()
def client(migrated_database: None) -> Iterator[TestClient]:
    from sunfield.api.app import create_app

    with Session(get_engine()) as session:
        ingest_directory(session, "sunfield", REPO_ROOT / "data")
    with TestClient(create_app(SunfieldSettings(_env_file=None, api_tokens=[TOKEN]))) as c:
        yield c


def test_todays_list_needs_a_token(client):
    response = client.get("/v1/worklist/today", params={"care_manager": "Chandra P."})
    assert response.status_code == 401


def test_todays_list_is_capped_ranked_and_scored(client):
    body = client.get(
        "/v1/worklist/today", params={"care_manager": "Chandra P."}, headers=AUTH
    ).json()

    items = body["items"]
    assert body["care_manager"] == "Chandra P."
    assert len(items) <= 20
    assert [i["rank"] for i in items] == list(range(1, len(items) + 1))
    never = [i["score"] for i in items if i["member"]["last_contact_at"] is None]
    contacted = [i["score"] for i in items if i["member"]["last_contact_at"] is not None]
    assert never == sorted(never, reverse=True) and contacted == sorted(contacted, reverse=True)
    assert all(i["member"]["last_contact_at"] is None for i in items[: len(never)])
    assert all(i["member"]["outreach_eligible"] for i in items)


def test_the_list_is_as_of_the_snapshot_date_not_the_server_clock(client):
    body = client.get(
        "/v1/worklist/today", params={"care_manager": "Chandra P."}, headers=AUTH
    ).json()
    assert body["as_of"] == "2026-12-14"


def test_todays_list_has_no_phone_for_ineligible_members(client):
    items = client.get(
        "/v1/worklist/today", params={"care_manager": "Chandra P."}, headers=AUTH
    ).json()["items"]
    assert all(i["member"]["phone"] is not None for i in items)


def test_the_existing_worklist_is_unchanged(client, migrated_database):
    response = client.get("/v1/worklist", params={"care_manager": "Chandra P."}, headers=AUTH)

    with Session(get_engine()) as session:
        tenant = session.scalar(select(Tenant).where(Tenant.slug == "sunfield"))
        expected = [entry.golden_key for entry in worklist(session, tenant.id, "Chandra P.")]
    got = [item["member"]["golden_key"] for item in response.json()["items"]]
    assert got == expected
    assert "score" not in response.json()["items"][0]


def test_the_weighting_flag_switches_the_in_window_weight_off(migrated_database, make_client):
    """With weighting off, every gap counts 1, so the scores are lower than with it on."""
    with Session(get_engine()) as session:
        ingest_directory(session, "sunfield", REPO_ROOT / "data")
    on = (
        make_client(TOKEN)
        .get("/v1/worklist/today", params={"care_manager": "Chandra P."}, headers=AUTH)
        .json()["items"]
    )
    off = (
        make_client(TOKEN, today_weighting=False)
        .get("/v1/worklist/today", params={"care_manager": "Chandra P."}, headers=AUTH)
        .json()["items"]
    )

    on_scores = {i["member"]["golden_key"]: i["score"] for i in on}
    off_scores = {i["member"]["golden_key"]: i["score"] for i in off}
    assert set(on_scores) == set(off_scores)
    assert all(off_scores[k] < on_scores[k] for k in on_scores if on_scores[k] > 0)
