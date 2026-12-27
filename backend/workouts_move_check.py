"""Rehearse and check the move of every session into one `workouts` table (migration 0038), counts only.

    python -m backend.workouts_move_check rehearse --database <copy.db> [--counts-only]
    python -m backend.workouts_move_check check [--counts-only]

`rehearse` copies an old-layout SQLite file (an export of the real data) to a temp folder, counts its sessions, moves
the copy with the real migrations, counts again and compares: the file itself is never changed. `check` compares the
live database's safety copy (`legacy_workouts`, `legacy_strength_workouts`) with the moved rows (same ids) after the
release, read-only; run it straight after, as later changes to a session (a run saved done) show as differences.
Like `python -m backend.db`, Turso keys missing from `.env` are taken from the environment (a rehearsal on a Turso
copy).

Counted per session type, kind and status after the move (`run walk_run completed`; kind `other` when none is saved,
as for walks; `completed` for `done`), plus running totals (km and seconds for each; `--counts-only` leaves them out)
and, when rehearsing, the feedback and GM2 push rows. Prints counts and totals only: never an id, title, note, date
or health value. Exits 1 on any difference.
"""

import argparse
import shutil
import sys
import tempfile
from pathlib import Path

from backend import db
from backend.db import Database, backend_name, connect
from backend.secrets import fill_from_env, get_secrets

_NEW_STATUS = "CASE status WHEN 'done' THEN 'completed' ELSE status END"


def _old_sessions_sql(runs_table: str, strength_table: str) -> str:
    """The old layout's sessions as (type, kind, status, km, seconds), in the move's words."""
    return ("SELECT CASE WHEN watch_walk = 1 THEN 'walk' ELSE 'run' END AS type,"
            " CASE WHEN watch_walk = 1 OR session_type IS NOT NULL THEN session_type WHEN type = 'walk' THEN 'walk_run'"
            f" WHEN type = 'long' THEN 'long_easy_run' END AS kind, {_NEW_STATUS} AS status,"
            f" actual_distance_km AS km, actual_duration_s AS seconds FROM {runs_table}"
            f" UNION ALL SELECT 'strength', focus, {_NEW_STATUS}, NULL, NULL FROM {strength_table}")


# The moved rows of the safety copy's sessions only: rows saved after the move aren't part of it.
_MOVED_SESSIONS_SQL = (
    "SELECT type, session_type AS kind, status, actual_distance_km AS km, actual_duration_seconds AS seconds"
    " FROM workouts"
    " WHERE id IN (SELECT id FROM legacy_workouts UNION ALL SELECT id FROM legacy_strength_workouts)")


def _session_counts(database: Database, sessions_sql: str, counts_only: bool) -> dict[str, float]:
    """Rows per `type kind status`, and (unless `counts_only`) their km (1 dp) and seconds."""
    rows = database.execute(
        "SELECT type, COALESCE(kind, 'other') AS kind, status, COUNT(*) AS n, ROUND(COALESCE(SUM(km), 0), 1) AS km,"
        f" COALESCE(SUM(seconds), 0) AS seconds FROM ({sessions_sql}) GROUP BY 1, 2, 3 ORDER BY 1, 2, 3")
    counts = {}
    for row in rows:
        key = f"{row['type']} {row['kind']} {row['status']}"
        counts[key] = row["n"]
        if not counts_only and row["type"] != "strength":
            counts[f"{key} km"], counts[f"{key} seconds"] = row["km"], row["seconds"]
    return counts


def _link_counts(database: Database) -> dict[str, int]:
    [row] = database.execute("SELECT (SELECT COUNT(*) FROM feedback) AS feedback,"
                             " (SELECT COUNT(*) FROM strength_pushes) AS pushes")
    return {"feedback rows": row["feedback"], "GM2 push rows": row["pushes"]}


def _compare(before: dict, after: dict) -> int:
    """Print each count before and after; 1 when any differs."""
    differences = 0
    for key in sorted(before.keys() | after.keys()):
        old, new = before.get(key, 0), after.get(key, 0)
        mark = "" if old == new else "  DIFFERENT"
        differences += bool(mark)
        print(f"{key}: {old} -> {new}{mark}")
    print(f"{differences} differences" if differences else "all counts match")
    return 1 if differences else 0


def _tables(database: Database) -> set[str]:
    return {row["name"] for row in database.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}


def rehearse(path: Path, counts_only: bool) -> int:
    """Move a temp copy of the old-layout file at `path` and compare its counts before and after."""
    if not path.is_file():
        print("error: no such database file", file=sys.stderr)
        return 1
    with tempfile.TemporaryDirectory() as folder:
        copy = Path(folder) / "rehearsal.db"
        shutil.copyfile(path, copy)
        database = connect({}, local_path=copy)
        if "strength_workouts" not in _tables(database):
            print("error: this copy is already moved (use check)", file=sys.stderr)
            return 1
        before = {**_session_counts(database, _old_sessions_sql("workouts", "strength_workouts"), counts_only),
                  **_link_counts(database)}
        applied = db.apply_migrations(database)
        print(f"applied: {', '.join(applied) or 'nothing'}")
        after = {**_session_counts(database, _MOVED_SESSIONS_SQL, counts_only), **_link_counts(database)}
        return _compare(before, after)


def check(counts_only: bool) -> int:
    """Compare the live database's safety copy with the moved rows, read-only."""
    database = connect(fill_from_env(get_secrets(), ("TURSO_DATABASE_URL", "TURSO_AUTH_TOKEN")))
    print(f"database: {backend_name(database)}")
    if "legacy_workouts" not in _tables(database):
        print("error: not moved yet (no safety copy)", file=sys.stderr)
        return 1
    before = _session_counts(database, _old_sessions_sql("legacy_workouts", "legacy_strength_workouts"), counts_only)
    return _compare(before, _session_counts(database, _MOVED_SESSIONS_SQL, counts_only))


def main(argv: list[str] | None = None) -> int:
    from backend.cli_errors import cli_failures  # here, as the other commands: it loads COROS

    parser = argparse.ArgumentParser(prog="python -m backend.workouts_move_check",
                                     description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    rehearsal = commands.add_parser("rehearse", help="move a copy of an old-layout file and compare counts")
    rehearsal.add_argument("--database", required=True, type=Path, help="the old-layout SQLite file (only copied)")
    checking = commands.add_parser("check", help="compare the live safety copy with the moved rows (read-only)")
    for command in (rehearsal, checking):
        command.add_argument("--counts-only", action="store_true", help="leave out the km and seconds totals")
    args = parser.parse_args(argv)
    with cli_failures():
        if args.command == "rehearse":
            return rehearse(args.database, args.counts_only)
        return check(args.counts_only)


if __name__ == "__main__":
    raise SystemExit(main())
