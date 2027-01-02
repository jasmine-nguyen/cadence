"""The COROS watch's effort rating, saved on her done runs so the app doesn't ask "How did it feel?" again.

After a run the watch asks for an effort rating; COROS keeps it as a number (`sportFeelInfo.feelType`) in the
activity's detail reply. The nightly and hourly checks (`backend/nightly.py`) call `save_watch_ratings`: for her done
runs of the last `RATING_LOOKBACK_DAYS` days (today included, so a late watch sync is caught) whose
`workouts.effort_rating` is still empty, it reads the number and saves its rating. It fills an empty rating only:
one she gave in the app is never overwritten, and the note and "Something hurts" (`feedback`) are never touched.
Walks and strength get no rating. A number not in `WATCH_FEEL_RATINGS` (0, not rated, included), a missing one or a
failed read saves nothing, and a rerun writes nothing new. A failure never fails the night.

Ratings are health data: the lines hold counts only, never a number, a rating or an id.

By hand, on the Mac only (never the nightly or hourly checks or a Lambda), to match the watch's numbers:
    python -m backend.watch_effort_ratings --check --date YYYY-MM-DD [--days N] [--user-id ID]
prints each done run's date, name, minutes and raw `feelType` (never a rating word). It's the one place the raw
number is shown (agreed with Jas), and it reads COROS only.
"""

import argparse
from datetime import date, timedelta
from itertools import groupby

from backend.cli_errors import cli_failures, resolve_user_id, stored_coros_credentials
from backend.coros_client import CorosSession
from backend.db import Database, backend_name, connect
from backend.planned_workouts import RUNS_TABLE
from backend.secrets import get_secrets
from backend.workout_feedback import EFFORT_RATINGS

# The watch's five-step scale, lightest first. 2 and 3 confirmed on her runs; 1, 4 and 5 follow from the order and
# haven't been seen on a real run yet (docs/pending-manual-checks.md). 0 is not rated (seen on an unrated walk):
# left out, so it saves nothing.
WATCH_FEEL_RATINGS: dict[int, str] = {1: "very_light", 2: "light", 3: "moderate", 4: "hard", 5: "max_effort"}
assert set(WATCH_FEEL_RATINGS.values()) <= set(EFFORT_RATINGS)

RATING_LOOKBACK_DAYS = 3  # today and the 2 days before

_DONE_RUNS_SQL = (
    f"SELECT id, scheduled_date, title, actual_duration_seconds, coros_activity_id FROM {RUNS_TABLE}"
    " WHERE user_id = ? AND status = 'completed' AND coros_activity_id IS NOT NULL"
    " AND scheduled_date BETWEEN ? AND ?"
)
_UNRATED_SQL = _DONE_RUNS_SQL + " AND effort_rating IS NULL ORDER BY scheduled_date, id"
_SAVE_SQL = (
    "UPDATE workouts SET effort_rating = ? WHERE id = ? AND user_id = ? AND status = 'completed'"
    " AND effort_rating IS NULL"
)


def _activities_by_date(coros: CorosSession, rows: list[dict], known: dict) -> dict[str, dict]:
    """Activity id → activity for `rows`: `known` first, then one COROS list per date still missing one."""
    found = {str(key): value for key, value in known.items()}
    for day, day_rows in groupby(rows, key=lambda r: r["scheduled_date"]):
        if any(str(row["coros_activity_id"]) not in found for row in day_rows):
            found.update({str(a["activity_id"]): a for a in coros.list_activities(date.fromisoformat(day))})
    return found


def save_watch_ratings(database: Database, coros: CorosSession, user_id: str, today: date, *, dry_run: bool = False,
                       activities: dict | None = None, workout_ids: set[str] | None = None) -> list[str]:
    """Fill empty ratings of her recent done runs from the watch, in one batch (none when `dry_run`).

    `activities`: activity id → activity from a comparison already made (saves a COROS list). `workout_ids`: only
    these runs (the hourly check's just-saved ones). Returns count lines only; never raises."""
    try:
        first_day = (today - timedelta(days=RATING_LOOKBACK_DAYS - 1)).isoformat()
        rows = database.execute(_UNRATED_SQL, (user_id, first_day, today.isoformat()))
        if workout_ids is not None:
            rows = [row for row in rows if row["id"] in workout_ids]
        found = _activities_by_date(coros, rows, activities or {})
        statements, no_rating, unknown, not_read = [], 0, 0, 0
        for row in rows:
            activity = found.get(str(row["coros_activity_id"]))
            if activity is None:
                not_read += 1
                continue
            try:  # health data: the number and COROS text never reach the output
                feel_type = coros.read_activity_feel_type(str(activity["activity_id"]), activity.get("sport_type"))
            except Exception:
                not_read += 1
                continue
            rating = WATCH_FEEL_RATINGS.get(feel_type)
            if feel_type is None or feel_type == 0:
                no_rating += 1
            elif rating is None:
                unknown += 1
            else:
                statements.append((_SAVE_SQL, (rating, row["id"], user_id)))
        if statements and not dry_run:
            database.batch(statements)
    except Exception as error:  # never fails the night; COROS text and ratings stay out of the logs
        return [f"watch ratings: not available ({type(error).__name__})"]
    saved = "would save" if dry_run else "saved"
    return [f"watch ratings: {saved} {len(statements)}, no rating {no_rating}, unknown {unknown}, not read {not_read}"]


def print_watch_numbers(database: Database, coros: CorosSession, user_id: str, last_day: date, days: int) -> None:
    """By hand only: each done run's date, name, whole minutes and raw watch number (`none` when missing)."""
    first_day = (last_day - timedelta(days=days - 1)).isoformat()
    rows = database.execute(_DONE_RUNS_SQL + " ORDER BY scheduled_date, id", (user_id, first_day, last_day.isoformat()))
    found = _activities_by_date(coros, rows, {})
    for row in rows:
        activity = found.get(str(row["coros_activity_id"]))
        feel_type = (coros.read_activity_feel_type(str(activity["activity_id"]), activity.get("sport_type"))
                     if activity else None)
        seconds = row["actual_duration_seconds"]
        minutes = round(seconds / 60) if seconds is not None else "?"
        print(f"{row['scheduled_date']} {row['title']} {minutes} min: feelType "
              f"{'none' if feel_type is None else feel_type}")
    if not rows:
        print("no done runs with a COROS activity in those days")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="By hand: show done runs' raw watch effort numbers (COROS read only).")
    parser.add_argument("--check", action="store_true", required=True, help="print the raw numbers; save nothing")
    parser.add_argument("--date", required=True, type=date.fromisoformat, help="the last day, YYYY-MM-DD")
    parser.add_argument("--days", type=int, default=1, help="how many days up to --date (default 1)")
    parser.add_argument("--user-id", help="whose runs (default: the only user)")
    args = parser.parse_args(argv)
    if args.days < 1:
        parser.error("--days must be 1 or more")
    with cli_failures(prefix="watch_effort_ratings: ") as stage:
        secrets = get_secrets()
        database = connect(secrets)
        print(f"database: {backend_name(database)}")
        user_id = resolve_user_id(database, args.user_id)
        creds = stored_coros_credentials(database, secrets, user_id)
        stage.name = "COROS read"
        print_watch_numbers(database, CorosSession(creds), user_id, args.date, args.days)


if __name__ == "__main__":
    main()
