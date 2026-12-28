"""Sync the plan to COROS: make Cadence's calendar entries match the planned runs.

For tomorrow plus 6 days (Melbourne), the `workouts` rows with status 'planned' (of an active
plan, or ad-hoc, her added walks included) are the desired calendar. COROS can't plan walks, so an added walk
goes as a run workout with one walk step and no target (`Cadence · Added walk · …`). Only entries named
`Cadence · …` are listed or removed, so Runna's and her own entries are never touched. Removals go first, then adds,
and a second run right after writes nothing.

An entry's name is `Cadence · <title> · <N> min` (N = total step minutes, rounded as the app shows them), or
`· <N> km` (or `mi`, her
Units setting, 2 dp) for a distance-only run (`planned_distance_km`), saved in
`workouts.coros_name` once synced and reused after that. A name can stay the same while the steps change (new
heart-rate targets, a step swapped for one of the same length), so each entry the sync adds records the fingerprint
of its steps in `watch_entries`; an entry whose planned steps hash differently, or that has no record, is removed and
added again.

One sync runs at a time per user (`calendar_sync_locks`): a second one waits for the first to finish, then reads the
calendar it left.

Run from the repo root:  python -m backend.calendar_sync [--dry-run] [--user-id ID]
"""

import argparse
import time
import uuid
from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone

from backend.cli_errors import cli_failures, resolve_user_id, stored_coros_credentials
from backend.coros_client import MELBOURNE, CorosSession, cadence_name
from backend.db import Database, backend_name, connect
from backend.distance_units import in_units, read_units
from backend.fingerprints import content_hash
from backend.planned_workouts import parse_steps, read_planned_added_walks, read_planned_workouts
from backend.secrets import get_secrets
from backend.user_time_zone import utc_stamp

Pair = tuple[str, str]  # (ISO date, full COROS name)


def plan_dates(today: date) -> list[str]:
    return [(today + timedelta(days=offset)).isoformat() for offset in range(1, 8)]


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
    hashes: dict[Pair, str] = field(default_factory=dict)  # each run's steps fingerprint
    changed: set[Pair] = field(default_factory=set)  # runs whose fingerprint isn't the one recorded on the watch


def _desired(database: Database, user_id: str, dates: list[str]) -> _Desired:
    desired = _Desired()
    units = read_units(database, user_id)
    rows = (read_planned_workouts(database, user_id, dates[0], dates[-1])
            + read_planned_added_walks(database, user_id, dates[0], dates[-1]))
    for row in rows:
        day, parsed = row["scheduled_date"], parse_steps(row["steps_json"])
        if parsed is None:
            desired.skipped.append(day)
            if row["coros_name"]:
                desired.protected.add((day, row["coros_name"]))
            continue
        steps, minutes = parsed
        if minutes > 0:
            length = f"{round(minutes)} min"  # whole minutes, as the app shows them
        else:  # a distance-only run: in her units, e.g. 3.22 km reads "2 mi"
            length = f"{round(in_units(row['planned_distance_km'], units), 2):g} {units}"
        pair = (day, row["coros_name"] or cadence_name(f"{row['title']} · {length}"))
        desired.steps.setdefault(pair, steps)
        desired.row_ids.setdefault(pair, []).append(row["id"])
    recorded = {
        (row["scheduled_date"], row["coros_name"]): row["steps_hash"]
        for row in database.execute(
            "SELECT scheduled_date, coros_name, steps_hash FROM watch_entries"
            " WHERE user_id = ? AND scheduled_date BETWEEN ? AND ?", (user_id, dates[0], dates[-1]))
    }
    desired.hashes = {pair: content_hash(steps) for pair, steps in desired.steps.items()}
    desired.changed = {pair for pair, steps_hash in desired.hashes.items() if recorded.get(pair) != steps_hash}
    return desired


def plan_calendar_changes(desired: set[Pair], actual: list[Pair], protected: set[Pair] = frozenset(),
                          changed: set[Pair] = frozenset()) -> CalendarChanges:
    """The writes that make `actual` match `desired`. `protected` pairs are kept if present, never added.

    A desired pair present more than once, or in `changed` (its steps differ from the entry's), is removed (that
    clears every copy) and added again.
    A protected pair's copies stay: without usable steps it couldn't be added back.
    """
    counts = Counter(actual)
    changes = CalendarChanges()
    for pair, count in sorted(counts.items()):
        if pair in desired and (count > 1 or pair in changed):
            changes.remove.append(pair)
            changes.add.append(pair)
        elif pair in desired or pair in protected:
            changes.keep.append(pair)
        else:
            changes.remove.append(pair)
    changes.add.extend(sorted(desired - counts.keys()))
    return changes


# A sync renews its lock before each COROS write (`keep_lock`), so a lock this old has stopped however many writes
# a slow sync makes: one write is a few COROS requests, each capped at 30 s by coros-mcp.
LOCK_STALE_AFTER = timedelta(minutes=3)
_LOCK_WAIT = timedelta(minutes=4)  # past LOCK_STALE_AFTER, so a stopped sync's lock is always taken over
_LOCK_POLL_S = 2


@contextmanager
def _sync_lock(database: Database, user_id: str):
    """Hold the user's watch-update lock, waiting while another sync holds it. Yields `keep_lock`, which renews it
    and raises when another sync took it over meanwhile, so this one stops writing."""
    token, deadline = str(uuid.uuid4()), datetime.now(timezone.utc) + _LOCK_WAIT
    while True:
        now = datetime.now(timezone.utc)
        database.execute("DELETE FROM calendar_sync_locks WHERE user_id = ? AND locked_at < ?",
                         (user_id, utc_stamp(now - LOCK_STALE_AFTER)))
        database.execute("INSERT INTO calendar_sync_locks (user_id, token, locked_at) VALUES (?, ?, ?)"
                         " ON CONFLICT DO NOTHING", (user_id, token, utc_stamp(now)))
        if database.execute("SELECT token FROM calendar_sync_locks WHERE user_id = ? AND token = ?", (user_id, token)):
            break
        if now > deadline:
            raise RuntimeError("another watch update is still running")
        time.sleep(_LOCK_POLL_S)

    def keep_lock() -> None:
        renewed = database.execute(
            "UPDATE calendar_sync_locks SET locked_at = ? WHERE user_id = ? AND token = ? RETURNING token",
            (utc_stamp(datetime.now(timezone.utc)), user_id, token))
        if not renewed:
            raise RuntimeError("another watch update took over this one's lock")

    try:
        yield keep_lock
    finally:
        database.execute("DELETE FROM calendar_sync_locks WHERE user_id = ? AND token = ?", (user_id, token))


def sync_calendar(
    database: Database,
    creds: dict,
    user_id: str,
    today: date,
    dry_run: bool = False,
    *,
    coros: CorosSession | None = None,
    now: datetime | None = None,
) -> CalendarChanges:
    """Make COROS's Cadence entries for tomorrow plus 6 days match the planned runs. Prints each change.

    A passed `coros` session's sign-in is reused; otherwise one sign-in covers the read and every write.
    A finished real sync saves `now` (default: the current UTC time) as her last watch sync. A real sync waits for
    any other of hers to finish first (`_sync_lock`).
    """
    if dry_run:
        return _sync(database, creds, user_id, today, True, coros, now)
    with _sync_lock(database, user_id) as keep_lock:
        return _sync(database, creds, user_id, today, False, coros, now, keep_lock)


def _sync(database: Database, creds: dict, user_id: str, today: date, dry_run: bool, coros: CorosSession | None,
          now: datetime | None, keep_lock=lambda: None) -> CalendarChanges:
    dates = plan_dates(today)
    desired = _desired(database, user_id, dates)
    coros = coros or CorosSession(creds)
    actual = coros.list_cadence_workouts(date.fromisoformat(dates[0]), date.fromisoformat(dates[-1]))
    changes = plan_calendar_changes(
        set(desired.steps), [(entry["date"], entry["name"]) for entry in actual], desired.protected, desired.changed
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

    def name_updates(pairs: list[Pair]) -> list[tuple[str, tuple]]:
        # Saved as each entry is known on the watch: a later failed write mustn't leave the next night unable to
        # match her run to it (saved missed).
        return [
            ("UPDATE workouts SET coros_name = ? WHERE id = ? AND coros_name IS NULL", (pair[1], row_id))
            for pair in pairs
            for row_id in desired.row_ids.get(pair, [])
        ]

    if kept := name_updates(changes.keep):
        database.batch(kept)
    for day, name in changes.remove:
        keep_lock()
        coros.remove_scheduled_workout(date.fromisoformat(day), name)
        print(f"removed {day} {name}")
    for day, name in changes.add:
        keep_lock()
        coros.schedule_run(date.fromisoformat(day), name, desired.steps[(day, name)])
        # The name and the steps' fingerprint together: a record lost after the add only means one more replace.
        database.batch(name_updates([(day, name)]) + [(
            "INSERT INTO watch_entries (user_id, scheduled_date, coros_name, steps_hash) VALUES (?, ?, ?, ?)"
            " ON CONFLICT (user_id, scheduled_date, coros_name) DO UPDATE SET steps_hash = excluded.steps_hash",
            (user_id, day, name, desired.hashes[(day, name)]),
        )])
        print(f"added {day} {name}")

    database.batch([
        ("UPDATE users SET coros_synced_at = ? WHERE id = ?", ((now or datetime.now(timezone.utc)).isoformat(), user_id)),
        # Records before the sync's first day are never read again.
        ("DELETE FROM watch_entries WHERE user_id = ? AND scheduled_date < ?", (user_id, dates[0])),
    ])
    return changes


def main() -> None:
    parser = argparse.ArgumentParser(description="Sync the planned runs to the COROS calendar.")
    parser.add_argument("--dry-run", action="store_true", help="print the changes, write nothing")
    parser.add_argument("--user-id", help="whose plan (default: the only user)")
    args = parser.parse_args()

    with cli_failures() as stage:
        secrets = get_secrets()
        database = connect(secrets)
        # If this says local while you expected Turso, stop: a local database's runs aren't the real plan.
        print(f"database: {backend_name(database)}")
        user_id = resolve_user_id(database, args.user_id)
        stage.name = "COROS sync"
        creds = stored_coros_credentials(database, secrets, user_id)  # her stored logins, never the secret's
        sync_calendar(database, creds, user_id, datetime.now(MELBOURNE).date(), dry_run=args.dry_run)


if __name__ == "__main__":
    main()
