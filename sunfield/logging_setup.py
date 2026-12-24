"""JSON logs for the Sunfield service. Only allowlisted fields are written, and nothing that
looks like a member ID or a phone number.

Log calls name an event and pass fields with `extra=`. Any field not on the allowlist is
dropped. Any text value that looks like PHI is dropped as well, as a second line of defence.
"""

import json
import logging
import re
import sys
from datetime import UTC, datetime

ALLOWED_FIELDS = (
    "run_id",
    "tenant_id",
    "method",
    "route",
    "status_code",
    "duration_ms",
    "error_code",
    "error_type",
    "files_loaded",
    "files_skipped",
    "observations_added",
    "claims_added",
    "dead_lettered",
    "duplicates_skipped",
    "golden_created",
    "golden_updated",
)

# Synthetic member IDs and North American phone numbers. Matching text is never written.
_PHI_PATTERN = re.compile(r"SYN-M-\d{6}|\(?\d{3}\)?[\s.-]?\d{3}[\s.-]?\d{4}")
_HANDLER_MARK = "_sunfield_json_handler"


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        line: dict[str, object] = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname.lower(),
            "logger": record.name,
            "event": record.getMessage(),
        }
        for name in ALLOWED_FIELDS:
            if not hasattr(record, name):
                continue
            value = getattr(record, name)
            if isinstance(value, str) and _PHI_PATTERN.search(value):
                continue
            line[name] = value
        return json.dumps(line, separators=(",", ":"), default=str)


def configure_logging(level: int = logging.INFO) -> None:
    """Attach the JSON handler to the sunfield loggers. Safe to call more than once."""
    logger = logging.getLogger("sunfield")
    if any(getattr(handler, _HANDLER_MARK, False) for handler in logger.handlers):
        return
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    setattr(handler, _HANDLER_MARK, True)
    logger.addHandler(handler)
    logger.setLevel(level)
