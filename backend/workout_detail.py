"""The Workout Detail reply: one of her plan's runs or a run she added, with its watch steps as display blocks.
Read-only. A stray run the nightly check saved as a done one-off isn't a planned run, so it doesn't open here.

Imports only the database, the workout readers and the watch-day rule, so the app server's cold start stays free of
COROS and Claude.
"""

from datetime import date, datetime

from backend.db import Database
from backend.plan_pause import still_on_watch
from backend.plan_overview import plan_week_and_count
from backend.planned_workouts import EASY_SESSION_TYPES, NO_ONE_OFFS_SQL, display_blocks, parse_steps, planned_minutes
from backend.strength_days import mark_strength_done, skip_strength_day

_WORKOUT_SQL = (
    "SELECT w.id, w.plan_id, w.title, w.scheduled_date, w.session_type, w.status, w.skip_reason, w.steps_json,"
    " w.planned_duration_s, w.planned_distance_km, w.coros_name, p.start_date, p.weeks_total, p.status AS plan_status"
    " FROM workouts w LEFT JOIN plans p ON p.id = w.plan_id"
    " WHERE w.id = ? AND w.user_id = ? AND w.status IN ('planned', 'done', 'missed', 'skipped')"
) + NO_ONE_OFFS_SQL


def _can_skip(row: dict, today: date) -> bool:
    """Only a planned run, today or later, of an active plan or added by her, can be skipped."""
    return (row["status"] == "planned" and row["scheduled_date"] >= today.isoformat()
            and (row["plan_id"] is None or row["plan_status"] == "active"))


def _stays_on_watch(row: dict, today: date, now: datetime) -> bool:
    """A planned run the sync already put on the watch that a skip now can't take off: today's, or tomorrow's from
    22:00 Melbourne (the app server has no COROS login)."""
    return row["status"] == "planned" and still_on_watch(
        date.fromisoformat(row["scheduled_date"]), row["coros_name"], now, today)


def build_workout(database: Database, user_id: str, workout_id: str, today: date, now: datetime) -> dict | None:
    """The run's reply, its blocks rebuilt from the steps sent to COROS; `week` is None for a run she added. None for
    a replaced, unplanned (a stray run's one-off), unknown or other user's run. `today` is her local date and `now`
    the aware time. `onWatchToday` keeps its name but means `_stays_on_watch` (today's run, or tomorrow's late)."""
    rows = database.execute(_WORKOUT_SQL, (workout_id, user_id))
    if not rows:
        return None
    row = rows[0]
    steps = parse_steps(row["steps_json"])
    minutes = planned_minutes(row, steps)
    week = None
    if row["plan_id"] is not None:
        number, total = plan_week_and_count(database, row["plan_id"], row["start_date"], row["weeks_total"],
                                            date.fromisoformat(row["scheduled_date"]))
        week = {"number": number, "total": total}
    return {
        "id": row["id"],
        "title": row["title"],
        "date": row["scheduled_date"],
        "sessionType": row["session_type"],
        "status": row["status"],
        "skipReason": row["skip_reason"],
        "minutes": round(minutes) if minutes is not None else None,
        "distanceKm": row["planned_distance_km"],
        "week": week,
        "canSkip": _can_skip(row, today),
        "onWatchToday": _stays_on_watch(row, today, now),
        "blocks": display_blocks(steps),
        "easySession": row["session_type"] in EASY_SESSION_TYPES,
    }


TOO_BUSY_SKIP_REASON = "too-busy"  # the one skip the nightly check makes up like a miss (`missed_run_moves`)
SKIP_REASONS = ("not-up-to-it", TOO_BUSY_SKIP_REASON, "injury")  # the workouts.skip_reason CHECK
_CANT_SKIP = {"error": "can't skip this run"}


def skip_workout(
    database: Database, user_id: str, workout_id: str, reason: object, today: date, now: datetime
) -> tuple[int, dict | None]:
    """Skip her run, or her strength day, with a reason: (status code, reply: the refreshed run, or strength day).
    A retry with the same reason is a safe 200."""
    if reason not in SKIP_REASONS:
        return 400, {"error": "unknown reason"}
    rows = database.execute(_WORKOUT_SQL, (workout_id, user_id))
    if not rows:
        return skip_strength_day(database, user_id, workout_id, today) or (404, {"error": "not found"})
    row = rows[0]
    if not (row["status"] == "skipped" and row["skip_reason"] == reason):
        if not _can_skip(row, today):
            return 409, _CANT_SKIP
        # The status guard keeps a run the nightly job saved at the same moment.
        database.execute(
            "UPDATE workouts SET status = 'skipped', skip_reason = ? WHERE id = ? AND user_id = ? AND status = 'planned'",
            (reason, workout_id, user_id),
        )
    workout = build_workout(database, user_id, workout_id, today, now)
    if workout is None or workout["status"] != "skipped" or workout["skipReason"] != reason:
        return 409, _CANT_SKIP
    return 200, workout


def mark_workout_done(database: Database, user_id: str, workout_id: str, today: date) -> tuple[int, dict]:
    """Mark her strength day done from the app: (status code, the refreshed strength day). A run is 404: the nightly
    check saves runs from COROS."""
    return mark_strength_done(database, user_id, workout_id, today) or (404, {"error": "not found"})
