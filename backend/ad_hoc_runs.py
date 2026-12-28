"""Runs and walks she adds herself from the app (`POST /workouts`): one-off easy runs or walks outside the plan
(`plan_id` NULL).

They're one-offs: the planner never sees upcoming ones, a missed one changes nothing, and skip is how she takes
one back. Once done, a run counts like any run she did. The calendar sync puts a planned one on the watch like a
plan run, paused plan or not. COROS can't plan walks, so an added walk goes as a run workout with one walk step and
no target; the nightly check pairs it only with the activity COROS linked to its entry, and it stays a `walk` row,
never counted as running.

Imports only the database, plan and step helpers, so the app server's cold start stays free of COROS and Claude.
"""

import json
import uuid
from datetime import date, datetime, timedelta

from backend.db import Database
from backend.iso_dates import parse_iso_date
from backend.plan_overview import last_plan_day
from backend.plan_pause import earliest_change_day
from backend.planned_workouts import planned_minutes, read_current_plan
from backend.workout_steps import coros_steps, easy_distance_steps, heart_rate_bands, read_heart_rate, walk_steps

ADHOC_TITLE = "Added run"  # not "Easy run": a plan run's watch name could match it on the same day
ADHOC_WALK_TITLE = "Added walk"  # likewise: no plan session is called that, so its watch name is its own
ADHOC_SESSION_TYPE = "easy_run"
_KINDS = ("run", "walk")  # what `type` may be; none: a run
MIN_MINUTES, MAX_MINUTES, MINUTES_STEP = 10, 120, 5  # the Add-a-run sheet's choices
# The sheet's distances are half-unit steps in her units, sent as km, so miles arrive as e.g. 3.22: only the range
# is checked here.
MIN_KM, MAX_KM = 1.0, 30.0
LATEST_DAYS_AHEAD = 7  # the calendar sync's window ends at today + 7

_BAD_RUN = {"error": "bad run"}  # fixed texts: never echo the input
_CANT_ADD = {"error": "can't add a run that day"}
_ID_USED = {"error": "id already used for another run"}

# A day's live added session of one kind (so a run and a walk can share a day): planned, or done from its watch
# entry. Done one-offs the nightly check saved for stray runs and watch walks have no coros_name, and skipped or
# missed ones don't count.
_LIVE_ADDED_SQL = (
    "SELECT id FROM workouts WHERE user_id = ? AND scheduled_date = ? AND type = ? AND plan_id IS NULL AND id != ?"
    " AND (status = 'planned' OR (status = 'completed' AND coros_name IS NOT NULL))"
)


def _valid_minutes(value: object) -> bool:
    return type(value) is int and MIN_MINUTES <= value <= MAX_MINUTES and value % MINUTES_STEP == 0


def _valid_km(value: object) -> bool:
    return type(value) in (int, float) and MIN_KM <= value <= MAX_KM


def _length(body: dict) -> tuple[str, float] | None:
    """Exactly one of `minutes` / `distanceKm`, valid: ("minutes", n) or ("km", n rounded to 2 dp); else None."""
    if ("minutes" in body) == ("distanceKm" in body):
        return None
    if "minutes" in body:
        return ("minutes", body["minutes"]) if _valid_minutes(body["minutes"]) else None
    return ("km", round(body["distanceKm"], 2)) if _valid_km(body["distanceKm"]) else None


def _valid_uuid(value: object) -> bool:
    if not isinstance(value, str):
        return False
    try:
        uuid.UUID(value)
    except ValueError:
        return False
    return True


def _reply(row: dict) -> dict:
    minutes = planned_minutes(row)
    return {"id": row["id"], "date": row["scheduled_date"], "title": row["title"],
            "minutes": round(minutes) if minutes is not None else None, "distanceKm": row["planned_distance_km"],
            "type": row["type"]}


def _steps(kind: str, unit: str, amount: float, bands: dict | None) -> list[dict]:
    """Its watch steps: one easy walk step (no target), or one easy run step on her easy band."""
    if kind == "walk":
        return walk_steps(minutes=amount) if unit == "minutes" else walk_steps(km=amount)
    if unit == "minutes":
        return coros_steps([{"repeat": 1, "steps": [{"kind": "run", "effort": "easy", "duration_s": amount * 60}]}],
                           bands)
    return easy_distance_steps(amount, bands)


def _read_added(database: Database, user_id: str, run_id: str) -> list[dict]:
    """Her added run or walk with this id, if it's saved."""
    return database.execute(
        "SELECT id, scheduled_date, type, title, steps_json, planned_duration_seconds, planned_distance_km"
        " FROM workouts WHERE id = ? AND user_id = ? AND plan_id IS NULL AND type IN ('run', 'walk')",
        (run_id, user_id),
    )


def add_ad_hoc_run(database: Database, user_id: str, body: object, today: date, now_utc: datetime) -> tuple[int, dict]:
    """Save `{"id": uuid, "date": ISO, "minutes": n}` or `{..., "distanceKm": n}`, with an optional `"type"` (`run`,
    the default, or `walk`), as a planned easy run or walk: (status code, reply). A distance one is measured on
    `planned_distance_km`, with no minutes. With a plan, the day is within its weeks: from its start day to its last
    day (`last_plan_day`). One live added run and one live added walk a day.

    The app makes the id, so a retry with the same id is a safe repeat with the same reply; the same id with another
    day, length or kind (a changed retry after a lost reply) is 409, since the first one is already saved.
    """
    length = _length(body) if isinstance(body, dict) else None
    if length is None or not _valid_uuid(body.get("id")) or body.get("type", "run") not in _KINDS:
        return 400, _BAD_RUN
    kind = body.get("type", "run")
    day = parse_iso_date(body["date"]) if isinstance(body.get("date"), str) else None
    if day is None:
        return 400, _BAD_RUN
    run_id = body["id"]
    if not earliest_change_day(now_utc, today) <= day <= today + timedelta(days=LATEST_DAYS_AHEAD):
        return 409, _CANT_ADD
    # Outside the plan's weeks the Plan screen wouldn't show it, and past them it would hold a finished plan open.
    plan = read_current_plan(database, user_id)
    if plan and not date.fromisoformat(plan["first_day"]) <= day <= last_plan_day(database, plan):
        return 409, _CANT_ADD
    unit, amount = length
    seconds, km = (amount * 60, None) if unit == "minutes" else (None, amount)
    rows = _read_added(database, user_id, run_id)  # a retry: answered from what's saved, never checked again
    if not rows:
        # shortcut: check-then-insert, so two adds for one day at the same moment could both land; one user, one phone.
        if database.execute(_LIVE_ADDED_SQL, (user_id, day.isoformat(), kind, run_id)):
            return 409, _CANT_ADD
        steps = _steps(kind, unit, amount, heart_rate_bands(read_heart_rate(database, user_id)))
        title, session_type = (ADHOC_TITLE, ADHOC_SESSION_TYPE) if kind == "run" else (ADHOC_WALK_TITLE, None)
        database.execute(
            "INSERT INTO workouts (id, user_id, plan_id, adjustment_id, scheduled_date, type, title, steps_json,"
            " planned_duration_seconds, planned_distance_km, session_type, status, created_at)"
            " VALUES (?, ?, NULL, NULL, ?, ?, ?, ?, ?, ?, ?, 'planned', ?) ON CONFLICT(id) DO NOTHING",
            (run_id, user_id, day.isoformat(), kind, title, json.dumps(steps), seconds, km, session_type,
             now_utc.isoformat()),
        )
        rows = _read_added(database, user_id, run_id)
    if not rows:  # the id is another user's (or a plan session's)
        return 409, _CANT_ADD
    saved = rows[0]
    if (saved["scheduled_date"], saved["type"], saved["planned_duration_seconds"],
            saved["planned_distance_km"]) != (day.isoformat(), kind, seconds, km):
        return 409, _ID_USED
    return 200, _reply(saved)
