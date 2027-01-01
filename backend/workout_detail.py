"""The Workout Detail reply: one of her plan's runs or a run or walk she added, with its watch steps as display blocks, or one
of her strength days with its exercises (`build_strength_detail`).
Read-only. A stray run the nightly check saved as a done one-off isn't a planned run, so it doesn't open here.

Imports only the database, the workout readers and the watch-day rule, so the app server's cold start stays free of
COROS and Claude.
"""

from datetime import date, datetime

from backend.db import Database
from backend.ease_explanations import run_why
from backend.plan_pause import still_on_watch
from backend.plan_overview import pause_day, plan_week_and_count, strength_status
from backend.planned_workouts import (
    ADDED_WALK_WHERE,
    EASY_SESSION_TYPES,
    NO_ONE_OFFS_SQL,
    SKIPPED_STATUS,
    SKIP_REASONS,
    can_skip,
    display_blocks,
    parse_steps,
    planned_minutes,
    reply_status,
)
from backend.strength_days import (
    can_mark_strength_done,
    mark_strength_done,
    read_her_strength_day,
    skip_strength_day,
    strength_reply,
)
from backend.strength_progression import progress_lines
from backend.strength_results import read_strength_results

_WORKOUT_SQL = (
    "SELECT w.id, w.plan_id, w.type, w.title, w.scheduled_date, w.session_type, w.status, w.skip_reason,"
    " w.steps_json, w.planned_duration_seconds, w.planned_distance_km, w.coros_name, w.why_today, w.ease_reasons,"
    " p.start_date, p.weeks_total,"
    " p.status AS plan_status FROM workouts w LEFT JOIN plans p ON p.id = w.plan_id"
    " WHERE w.id = ? AND w.user_id = ? AND w.status IN ('planned', 'completed', 'missed', 'skipped')"
    f" AND (w.type = 'run' OR ({ADDED_WALK_WHERE}))"  # her runs and the walks she added
) + NO_ONE_OFFS_SQL  # a watch walk, like a stray run, is a done one-off


def _stays_on_watch(row: dict, today: date, now: datetime) -> bool:
    """A planned run the sync already put on the watch that a skip now can't take off: today's, or tomorrow's from
    22:00 Melbourne (the app server has no COROS login)."""
    return row["status"] == "planned" and still_on_watch(
        date.fromisoformat(row["scheduled_date"]), row["coros_name"], now, today)


def _week(database: Database, row: dict) -> dict:
    """The plan week a run or strength day falls in, numbered as Plan does."""
    number, total = plan_week_and_count(database, row["plan_id"], row["start_date"], row["weeks_total"],
                                        date.fromisoformat(row["scheduled_date"]))
    return {"number": number, "total": total}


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
    return {
        "id": row["id"],
        "type": row["type"],
        "title": row["title"],
        "date": row["scheduled_date"],
        "sessionType": row["session_type"],
        "status": reply_status(row["status"]),
        "skipReason": row["skip_reason"],
        "minutes": round(minutes) if minutes is not None else None,
        "distanceKm": row["planned_distance_km"],
        "week": _week(database, row) if row["plan_id"] is not None else None,
        "canSkip": can_skip(row, today),
        "onWatchToday": _stays_on_watch(row, today, now),
        "blocks": display_blocks(steps),
        "easySession": row["session_type"] in EASY_SESSION_TYPES,
        "why": run_why(row),
    }


def build_strength_detail(database: Database, user_id: str, strength_id: str, today: date) -> dict | None:
    """Her strength day's reply: the day as Plan shows it (`strength_reply`) plus its date, week, session length,
    WHY TODAY line, what she can still do and, before any results, why each exercise's weight or reps changed
    (`progress`, left out when there's nothing to say). None for a replaced, unknown or other user's day."""
    row = read_her_strength_day(database, user_id, strength_id)
    if row is None:
        return None
    paused_on = pause_day(row["plan_status"], row["paused_on"])
    results = read_strength_results(database, strength_id)  # what she lifted, once the GM2 has it
    progress = {} if results else progress_lines(row["strength_progress_json"])
    return {
        **strength_reply(row, strength_status(row, date.fromisoformat(row["scheduled_date"]), today, paused_on)),
        "date": row["scheduled_date"],
        "week": _week(database, row),
        "minutes": round(row["planned_duration_seconds"] / 60),
        "why": row["why_today"],
        "canSkip": can_skip(row, today),
        "canMarkDone": can_mark_strength_done(row, row["plan_status"], today),
        "results": results,
        **({"progress": progress} if progress else {}),  # why each exercise's weight or reps changed, until done
    }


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
        return skip_strength_day(database, user_id, workout_id, today, reason) or (404, {"error": "not found"})
    row = rows[0]
    if not (row["status"] == SKIPPED_STATUS and row["skip_reason"] == reason):
        if not can_skip(row, today):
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
