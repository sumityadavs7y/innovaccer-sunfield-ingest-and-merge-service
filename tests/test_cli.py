import json
from pathlib import Path

import pytest

from sunfield.__main__ import main
from sunfield.settings import get_sunfield_settings

ROOT = Path(__file__).resolve().parent.parent
REAL_DATA = ROOT / "data"


@pytest.fixture()
def data_dir(monkeypatch, migrated_database):
    monkeypatch.setenv("DATA_DIR", str(REAL_DATA))
    monkeypatch.setenv("TENANT_ID", "sunfield")
    get_sunfield_settings.cache_clear()
    yield
    get_sunfield_settings.cache_clear()


def test_ingest_prints_a_counts_only_summary_and_exits_zero(data_dir, capsys):
    code = main(["ingest"])

    summary = json.loads(capsys.readouterr().out)
    assert code == 0
    assert summary["status"] == "succeeded"
    assert summary["observations_added"] == 107
    assert summary["dead_lettered"] == 5
    assert set(summary) == {
        "run_id",
        "status",
        "error_code",
        "files_loaded",
        "files_skipped",
        "observations_added",
        "claims_added",
        "dead_lettered",
        "duplicates_skipped",
        "golden_created",
        "golden_updated",
    }


def test_a_second_ingest_reports_nothing_new(data_dir, capsys):
    main(["ingest"])
    capsys.readouterr()

    main(["ingest"])

    summary = json.loads(capsys.readouterr().out)
    assert summary["files_skipped"] == 3
    assert summary["observations_added"] == 0
    assert summary["golden_created"] == 0


def test_a_failed_ingest_exits_nonzero(monkeypatch, migrated_database, tmp_path, capsys):
    broken = tmp_path / "broken"
    broken.mkdir()
    (broken / "members_page_1.json").write_text("{not json")
    monkeypatch.setenv("DATA_DIR", str(broken))
    monkeypatch.setenv("TENANT_ID", "sunfield")
    get_sunfield_settings.cache_clear()
    try:
        code = main(["ingest"])
    finally:
        get_sunfield_settings.cache_clear()

    assert code == 1
    assert json.loads(capsys.readouterr().out)["error_code"] == "file_not_json"


def test_an_unknown_command_is_refused(capsys):
    with pytest.raises(SystemExit):
        main(["explode"])
