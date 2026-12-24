"""Shared test data builders: one export row, and one export page written to disk."""

import json
from pathlib import Path
from typing import Any

# The repository root. Built from this file, so the depth of the test folders does not matter.
REPO_ROOT = Path(__file__).resolve().parent.parent
SOURCE_MEMBER = "SYN-M-579712"


def member_row(**overrides: Any) -> dict[str, Any]:
    """A valid member export row: alive, consent granted, never contacted."""
    row: dict[str, Any] = {
        "member_id": SOURCE_MEMBER,
        "first_name": "Thanh",
        "last_name": "Ellsworth",
        "sex": "M",
        "birth_year": 1972,
        "preferred_language": "en",
        "phone": "(909) 555-0180",
        "care_manager": "Chandra P.",
        "risk_tier": 1,
        "open_gaps": ["CBP", "GSD"],
        "last_contact_at": None,
        "last_contact_outcome": None,
        "outreach_consent": "granted",
        "deceased_date": None,
    }
    row.update(overrides)
    return row


def write_member_page(folder: Path, snapshot: str, **overrides: Any) -> Path:
    """Write one export page holding one member row as members_page_1.json. Returns the folder."""
    folder.mkdir(parents=True, exist_ok=True)
    page = {"snapshot_date": snapshot, "page": 1, "data": [member_row(**overrides)]}
    (folder / "members_page_1.json").write_text(json.dumps(page))
    return folder
