"""Sync the plan to COROS: make Cadence's calendar entries match the planned runs.

For tomorrow plus 6 days (Melbourne), the `workouts` rows with status 'planned' (of an active
plan, or ad-hoc) are the desired calendar. Only entries named `Cadence · …` are listed or
removed, so Runna's and Jas's own entries are never touched. Removals go first, then adds,
and a second run right after writes nothing.

An entry's name is `Cadence · <title> · <N> min` (N = total step minutes), saved in
`workouts.coros_name` once synced and reused after that. Heart-rate-only changes with the
same title and minutes aren't spotted.

Run from the repo root:  python -m backend.calendar_sync [--dry-run] [--user-id ID]
"""

import argparse
import json
import sqlite3
import sys
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime

from backend.coros_client import (
    MELBOURNE,
    CorosWriteError,
    cadence_name,
    list_cadence_workouts,
    remove_scheduled_workout,
    schedule_run,
)
from backend.db import Database, TursoDatabase, TursoError, connect
from backend.secrets import get_secrets
from backend.week_suggestion import plan_dates

Pair = tuple[str, str]  # (ISO date, full COROS name)

_DESIRED_SQL = (
    "SELECT w.id, w.scheduled_date, w.title, w.steps_json, w.coros_name"
    " FROM workouts w LEFT JOIN plans p ON p.id = w.plan_id"
    " WHERE w.user_id = ? AND w.status = 'planned' AND w.scheduled_date BETWEEN ? AND ?"
    " AND (w.plan_id IS NULL OR p.status = 'active'"
    " OR (p.status = 'paused' AND p.paused_until IS NOT NULL AND w.scheduled_date > p.paused_until))"
    " ORDER BY w.scheduled_date"
)


@dataclass
class CalendarChanges:
    add: list[Pair] = field(default_factory=list)
    remove: list[Pair] = field(default_factory=list)
    keep: list[Pair] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)  # dates of planned runs with no usable steps


@dataclass
class _Desired:
    steps: dict[Pair, list[dict]] = field(default_factory=dict)  # runs to put on the calendar
    protected: set[Pair] = field(default_factory=set)  # skipped runs' names: keep, never add
    row_ids: dict[Pair, list[str]] = field(default_factory=dict)  # rows to store coros_name on
    skipped: list[str] = field(default_factory=list)


def _minutes(steps: list[dict]) -> float:
    """Total minutes of coros-mcp steps, counting a repeat group ({"repeat": n, "steps": [...]}) n times."""
    total = 0
    for step in steps:
        if "repeat" in step:
            if type(step["repeat"]) is not int or step["repeat"] < 0:
                raise ValueError("repeat must be a whole number")
            total += step["repeat"] * _minutes(step["steps"])
        else:
            total += step["duration_minutes"]
    return total


def _parse_steps(steps_json) -> tuple[list[dict], float] | None:
    """The coros-mcp step list and its total minutes, or None if it's missing, unparseable or zero minutes long."""
    try:
        steps = json.loads(steps_json)
        minutes = _minutes(steps)
    except (TypeError, ValueError, KeyError):
        return None
    return (steps, minutes) if isinstance(steps, list) and minutes > 0 else None


def _desired(database: Database, user_id: str, dates: list[str]) -> _Desired:
    desired = _Desired()
    for row in database.execute(_DESIRED_SQL, (user_id, dates[0], dates[-1])):
        day, parsed = row["scheduled_date"], _parse_steps(row["steps_json"])
        if parsed is None:
            desired.skipped.append(day)
            if row["coros_name"]:
                desired.protected.add((day, row["coros_name"]))
            continue
        steps, minutes = parsed
        pair = (day, row["coros_name"] or cadence_name(f"{row['title']} · {minutes:g} min"))
        desired.steps.setdefault(pair, steps)
        desired.row_ids.setdefault(pair, []).append(row["id"])
    return desired


def plan_calendar_changes(desired: set[Pair], actual: list[Pair], protected: set[Pair] = frozenset()) -> CalendarChanges:
    """The writes that make `actual` match `desired`. `protected` pairs are kept if present, never added.

    A desired pair present more than once is removed (that clears every copy) and added again.
    A protected pair's copies stay: without usable steps it couldn't be added back.
    """
    counts = Counter(actual)
    changes = CalendarChanges()
    for pair, count in sorted(counts.items()):
        if pair in desired and count > 1:
            changes.remove.append(pair)
            changes.add.append(pair)
        elif pair in desired or pair in protected:
            changes.keep.append(pair)
        else:
            changes.remove.append(pair)
    changes.add.extend(sorted(desired - counts.keys()))
    return changes


def sync_calendar(database: Database, creds: dict, user_id: str, today: date, dry_run: bool = False) -> CalendarChanges:
    """Make COROS's Cadence entries for tomorrow plus 6 days match the planned runs. Prints each change."""
    dates = plan_dates(today)
    desired = _desired(database, user_id, dates)
    actual = list_cadence_workouts(creds, date.fromisoformat(dates[0]), date.fromisoformat(dates[-1]))
    changes = plan_calendar_changes(
        set(desired.steps), [(entry["date"], entry["name"]) for entry in actual], desired.protected
    )
    changes.skipped = desired.skipped

    for day in changes.skipped:
        print(f"skipped {day}: no usable steps")
    if not (changes.add or changes.remove):
        print("nothing to change")
    if dry_run:
        for day, name in changes.remove:
            print(f"would remove {day} {name}")
        for day, name in changes.add:
            print(f"would add {day} {name}")
        return changes

    for day, name in changes.remove:
        remove_scheduled_workout(creds, date.fromisoformat(day), name)
        print(f"removed {day} {name}")
    for day, name in changes.add:
        schedule_run(creds, date.fromisoformat(day), name, desired.steps[(day, name)])
        print(f"added {day} {name}")

    updates = [
        ("UPDATE workouts SET coros_name = ? WHERE id = ? AND coros_name IS NULL", (pair[1], row_id))
        for pair in changes.add + changes.keep
        for row_id in desired.row_ids.get(pair, [])
    ]
    if updates:
        database.batch(updates)
    return changes


def _fail(message: str) -> None:
    print(f"error: {message}", file=sys.stderr)
    sys.exit(1)


def _only_user_id(database: Database) -> str:
    rows = database.execute("SELECT id FROM users")
    if len(rows) != 1:
        _fail("expected exactly one user; pass --user-id")
    return rows[0]["id"]


def main() -> None:
    parser = argparse.ArgumentParser(description="Sync the planned runs to the COROS calendar.")
    parser.add_argument("--dry-run", action="store_true", help="print the changes, write nothing")
    parser.add_argument("--user-id", help="whose plan (default: the only user)")
    args = parser.parse_args()

    secrets = get_secrets()
    stage = "database"
    try:
        database = connect(secrets)
        # If this says local while you expected Turso, stop: an empty database removes every Cadence entry.
        print(f"database: {'turso' if isinstance(database, TursoDatabase) else 'local'}")
        user_id = args.user_id or _only_user_id(database)
        stage = "COROS sync"
        sync_calendar(database, secrets, user_id, datetime.now(MELBOURNE).date(), dry_run=args.dry_run)
    except (TursoError, sqlite3.Error):
        _fail("database request failed")
    except CorosWriteError:
        _fail("COROS write failed")
    except Exception as error:  # coros-mcp and network errors: their text may hold credentials
        _fail(f"{stage} failed ({type(error).__name__})")


if __name__ == "__main__":
    main()
