"""Command line for Sunfield: `python -m sunfield ingest`.

Loads the export files in DATA_DIR for TENANT_ID and prints the run summary as one JSON line.
The summary holds counts and status only, never member data.
"""

import argparse
import json
import sys

from sqlalchemy.orm import Session

from sunfield.db import get_engine
from sunfield.ingest import ingest_directory
from sunfield.settings import get_sunfield_settings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m sunfield")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("ingest", help="load the export files in DATA_DIR for TENANT_ID")
    args = parser.parse_args(argv)

    if args.command == "ingest":
        settings = get_sunfield_settings()
        with Session(get_engine()) as session:
            result = ingest_directory(session, settings.tenant_id, settings.data_dir)
        run = result.run
        summary = {
            "run_id": run.id,
            "status": run.status,
            "error_code": run.error_code,
            "files_loaded": run.files_loaded,
            "files_skipped": run.files_skipped,
            "observations_added": run.observations_added,
            "claims_added": run.claims_added,
            "dead_lettered": run.dead_lettered,
            "duplicates_skipped": run.duplicates_skipped,
            "golden_created": run.golden_created,
            "golden_updated": run.golden_updated,
        }
        print(json.dumps(summary))
        return 0 if run.status == "succeeded" else 1
    return 2


if __name__ == "__main__":
    sys.exit(main())
