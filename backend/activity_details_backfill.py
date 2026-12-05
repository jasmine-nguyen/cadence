"""Fill in the start time and per-km splits of finished runs saved before the nightly check saved them.

Goes over the user's `done` workouts that have a COROS activity id but no start time or no splits,
reads each run from COROS (one activity list per date, one lap read per run still missing splits) and
fills only the empty fields: saved values are never overwritten, so a rerun writes nothing new. A run
COROS doesn't list on its saved date, or without lap data, stays empty and is counted. COROS is only
read, through the web login. Prints counts only, never split data or COROS text.

Run from the repo root:  python -m backend.activity_details_backfill [--user-id ID] [--dry-run]
"""

import argparse
import json
from dataclasses import asdict, dataclass
from datetime import date
from itertools import groupby

from backend.account_logins import user_credentials
from backend.cli_errors import cli_failures, require_coros_credentials, resolve_user_id
from backend.coros_client import CorosSession
from backend.db import Database, backend_name, connect
from backend.nightly import read_run_splits
from backend.secrets import get_secrets

_INCOMPLETE_SQL = (
    "SELECT id, scheduled_date, coros_activity_id, actual_started_at, actual_splits_json FROM workouts"
    " WHERE user_id = ? AND status = 'done' AND coros_activity_id IS NOT NULL"
    " AND (actual_started_at IS NULL OR actual_splits_json IS NULL) ORDER BY scheduled_date, id"
)
_FILL_SQL = (
    "UPDATE workouts SET actual_started_at = COALESCE(actual_started_at, ?),"
    " actual_splits_json = COALESCE(actual_splits_json, ?)"
    " WHERE id = ? AND user_id = ? AND status = 'done' AND coros_activity_id = ?"
)


@dataclass
class BackfillCounts:
    runs_checked: int = 0
    start_times_filled: int = 0
    splits_filled: int = 0
    not_on_coros: int = 0
    no_lap_data: int = 0
    split_reads_failed: int = 0


def fill_activity_details(database: Database, user_id: str, coros: CorosSession,
                          dry_run: bool = False) -> BackfillCounts:
    """Fill empty start times and splits from COROS, saving each date in one batch (none when `dry_run`)."""
    counts = BackfillCounts()
    rows = database.execute(_INCOMPLETE_SQL, (user_id,))
    for day, day_rows in groupby(rows, key=lambda r: r["scheduled_date"]):
        activities = {str(a["activity_id"]): a for a in coros.list_activities(date.fromisoformat(day))}
        statements = []
        for row in day_rows:
            counts.runs_checked += 1
            activity_id = row["coros_activity_id"]
            activity = activities.get(str(activity_id))
            if activity is None:
                counts.not_on_coros += 1
                continue
            started_at = activity["started_at"] if row["actual_started_at"] is None else None
            splits_json = None
            if row["actual_splits_json"] is None:
                splits = read_run_splits(coros, activity)
                if splits is None:
                    counts.split_reads_failed += 1
                elif not splits:
                    counts.no_lap_data += 1
                else:
                    splits_json = json.dumps(splits)
            if started_at is None and splits_json is None:
                continue
            counts.start_times_filled += started_at is not None
            counts.splits_filled += splits_json is not None
            statements.append((_FILL_SQL, (started_at, splits_json, row["id"], user_id, activity_id)))
        if statements and not dry_run:
            database.batch(statements)
    return counts


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Fill in older runs' start times and splits from COROS.")
    parser.add_argument("--user-id", help="whose runs (default: the only user)")
    parser.add_argument("--dry-run", action="store_true", help="print the counts; save nothing")
    args = parser.parse_args(argv)
    with cli_failures(prefix="activity_details_backfill: ") as stage:
        secrets = get_secrets()
        database = connect(secrets)
        print(f"database: {backend_name(database)}")
        user_id = resolve_user_id(database, args.user_id)
        creds = user_credentials(database, secrets, user_id)
        require_coros_credentials(creds)
        stage.name = "COROS read"
        counts = fill_activity_details(database, user_id, CorosSession(creds), dry_run=args.dry_run)
    summary = ", ".join(f"{name.replace('_', ' ')} {value}" for name, value in asdict(counts).items())
    print(f"{'would fill: ' if args.dry_run else 'filled: '}{summary}")


if __name__ == "__main__":
    main()
