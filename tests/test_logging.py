import json
import logging
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from sunfield.app import create_app
from sunfield.db import get_engine
from sunfield.ingest import ingest_directory
from sunfield.logging_setup import JsonFormatter, configure_logging
from sunfield.settings import SunfieldSettings

ROOT = Path(__file__).resolve().parent.parent
REAL_DATA = ROOT / "data"
TOKEN = "test-token-logs-0123456789abcdef"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


def _record(message: str, **extra) -> logging.LogRecord:
    record = logging.LogRecord("sunfield.test", logging.INFO, __file__, 1, message, None, None)
    for name, value in extra.items():
        setattr(record, name, value)
    return record


def _line(record: logging.LogRecord) -> dict:
    return json.loads(JsonFormatter().format(record))


@pytest.fixture()
def client(migrated_database: None) -> TestClient:
    settings = SunfieldSettings(_env_file=None, api_tokens=[TOKEN])
    return TestClient(create_app(settings))


def _sunfield_records(caplog) -> list[logging.LogRecord]:
    return [r for r in caplog.records if r.name.startswith("sunfield")]


# The formatter


def test_each_line_is_json_with_time_level_logger_and_event():
    line = _line(_record("request", method="GET", route="/v1/members", status_code=200))
    assert line["event"] == "request"
    assert line["level"] == "info"
    assert line["logger"] == "sunfield.test"
    assert line["ts"].endswith("+00:00")
    assert line["route"] == "/v1/members"
    assert line["status_code"] == 200


def test_fields_outside_the_allowlist_are_dropped():
    line = _line(_record("event", member_name="Thanh Ellsworth", token="secret", run_id=7))
    assert "member_name" not in line
    assert "token" not in line
    assert line["run_id"] == 7


@pytest.mark.parametrize(
    "value",
    ["SYN-M-579712", "(909) 555-0180", "909.555.0180", "9095550180"],
)
def test_text_that_looks_like_phi_is_never_written(value):
    line = _line(_record("event", route=value, error_code="ok"))
    assert "route" not in line
    assert line["error_code"] == "ok"


def test_configuring_twice_adds_one_handler():
    configure_logging()
    configure_logging()
    logger = logging.getLogger("sunfield")
    marked = [h for h in logger.handlers if getattr(h, "_sunfield_json_handler", False)]
    assert len(marked) == 1


# Requests


def test_a_request_is_logged_by_route_template_only(client, caplog):
    caplog.set_level(logging.INFO, logger="sunfield")
    lookup = client.post("/v1/members/lookup", json={"member_id": "SYN-M-645076"}, headers=AUTH)
    worklist = client.get("/v1/worklist", params={"care_manager": "Chandra P."}, headers=AUTH)

    access = [r for r in caplog.records if r.name == "sunfield.access"]
    assert [(r.method, r.route, r.status_code) for r in access] == [
        ("POST", "/v1/members/lookup", lookup.status_code),
        ("GET", "/v1/worklist", worklist.status_code),
    ]
    for record in access:
        text = JsonFormatter().format(record)
        assert "SYN-M-" not in text
        assert "Chandra" not in text
        assert TOKEN not in text
        assert "?" not in json.loads(text)["route"]


def test_an_unmatched_route_is_logged_as_unmatched(client, caplog):
    caplog.set_level(logging.INFO, logger="sunfield")
    client.get("/v1/members/SYN-M-645076", headers=AUTH)

    access = [r for r in caplog.records if r.name == "sunfield.access"]
    assert access[-1].route == "unmatched"
    assert access[-1].status_code == 404
    assert "SYN-M-" not in JsonFormatter().format(access[-1])


def test_a_refused_request_is_still_logged_with_its_status(client, caplog):
    caplog.set_level(logging.INFO, logger="sunfield")
    client.get("/v1/worklist", params={"care_manager": "Chandra P."})

    access = [r for r in caplog.records if r.name == "sunfield.access"]
    assert access[-1].status_code == 401
    assert access[-1].route == "/v1/worklist"


# Ingest and the whole log


def test_ingest_events_are_structured_and_carry_only_counts(migrated_database, caplog):
    caplog.set_level(logging.INFO, logger="sunfield")
    with Session(get_engine()) as session:
        ingest_directory(session, "sunfield", REAL_DATA)

    events = [r for r in _sunfield_records(caplog) if r.getMessage() == "ingest_succeeded"]
    assert len(events) == 1
    line = _line(events[0])
    assert isinstance(line["run_id"], int)
    assert line["observations_added"] == 107
    assert line["dead_lettered"] == 5


def test_nothing_written_to_the_log_contains_a_member_id_or_phone(client, caplog):
    caplog.set_level(logging.INFO, logger="sunfield")
    with Session(get_engine()) as session:
        ingest_directory(session, "sunfield", REAL_DATA)
    client.post("/v1/members/lookup", json={"member_id": "SYN-M-645076"}, headers=AUTH)
    client.get("/v1/members", params={"care_manager": "Chandra P."}, headers=AUTH)
    client.get("/v1/worklist", params={"care_manager": "Chandra P."}, headers=AUTH)

    written = "\n".join(JsonFormatter().format(r) for r in _sunfield_records(caplog))
    assert written
    assert "SYN-M-" not in written
    assert "555-0180" not in written
    assert "Chandra" not in written
    assert "Ellsworth" not in written
    assert TOKEN not in written
