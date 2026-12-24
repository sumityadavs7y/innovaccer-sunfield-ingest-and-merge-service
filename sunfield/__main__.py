"""Command line for Sunfield: `python -m sunfield ingest`.

Loads the export files in DATA_DIR for TENANT_ID and prints the run summary as one JSON line.
The summary holds counts and status only, never member data.
"""

import argparse
import json
import sys

from sqlalchemy.orm import Session

from sunfield.db.engine import get_engine
from sunfield.ingest import ingest_directory, run_summary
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
        summary = run_summary(run)
        print(json.dumps(summary))
        return 0 if run.status == "succeeded" else 1
    return 2


if __name__ == "__main__":
    sys.exit(main())
