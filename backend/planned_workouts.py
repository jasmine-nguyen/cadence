"""Cadence's live workouts and their planned minutes.

Live means either ad-hoc (`plan_id` NULL) or of an active plan: a paused plan's runs are live
again only once it's resumed. The calendar sync reads live 'planned' rows; the nightly check reads today's live
'planned', 'done' and 'missed' rows, so a rerun sees the results it saved before. Neither reads the done one-offs the nightly
check saves for unplanned runs.
"""

import json
from datetime import date

from backend.db import Database

_LIVE_SELECT_SQL = (
    "SELECT w.id, w.scheduled_date, w.type, w.title, w.steps_json, w.coros_name,"
    " w.planned_duration_s, w.planned_distance_km{extra_columns}"
    " FROM workouts w LEFT JOIN plans p ON p.id = w.plan_id"
    " WHERE w.user_id = ? AND w.status IN ({statuses}) AND w.scheduled_date BETWEEN ? AND ?"
    " AND (w.plan_id IS NULL OR p.status = 'active')"
    # One-off runs the nightly check saved: a rerun sees their activities as extras again, so its
    # decision doesn't change.
    " AND NOT (w.plan_id IS NULL AND w.coros_name IS NULL AND w.status = 'done')"
    " ORDER BY {order}"
)
_LIVE_PLANNED_SQL = _LIVE_SELECT_SQL.format(extra_columns="", statuses="'planned'", order="w.scheduled_date")
_LIVE_DAY_SQL = _LIVE_SELECT_SQL.format(
    extra_columns=", w.status, w.coros_activity_id",
    statuses="'planned', 'done', 'missed'",
    order="w.created_at, w.id",
)


def read_planned_workouts(database: Database, user_id: str, first_day: str, last_day: str) -> list[dict]:
    """The user's live planned workouts from first_day to last_day (ISO dates), by date."""
    return database.execute(_LIVE_PLANNED_SQL, (user_id, first_day, last_day))


def read_day_workouts(database: Database, user_id: str, day: str) -> list[dict]:
    """The user's live workouts on `day` (ISO date) still planned or already saved done/missed, oldest first."""
    return database.execute(_LIVE_DAY_SQL, (user_id, day, day))


def plan_week_number(start_date: str, weeks_total: int, day: date) -> int:
    """The plan week `day` falls in, counted from `start_date` (ISO) and clamped to 1..weeks_total."""
    elapsed = (day - date.fromisoformat(start_date)).days
    return min(max(elapsed // 7 + 1, 1), weeks_total)


def read_plan_workouts(database: Database, user_id: str, plan_id: str, first_day: str, last_day: str) -> list[dict]:
    """The plan's runs from first_day to last_day (ISO dates) that aren't replaced, with their WHY TODAY
    (`why_today`, else the linked adjustment's `reason`) and actuals; by date, oldest row first."""
    return database.execute(
        "SELECT w.id, w.scheduled_date, w.type, w.title, w.steps_json, w.planned_duration_s, w.status,"
        " w.session_type, w.why_today, a.reason AS adjustment_reason, w.actual_duration_s, w.actual_distance_km"
        " FROM workouts w LEFT JOIN adjustments a ON a.id = w.adjustment_id"
        " WHERE w.user_id = ? AND w.plan_id = ? AND w.scheduled_date BETWEEN ? AND ?"
        " AND w.status IN ('planned', 'done', 'missed', 'skipped')"
        " ORDER BY w.scheduled_date, w.created_at, w.id",
        (user_id, plan_id, first_day, last_day),
    )


DAY_PREFERENCE = ("done", "planned", "missed")


def pick_day_workout(rows: list[dict], preference: tuple[str, ...] = DAY_PREFERENCE) -> dict | None:
    """The day's one run from its rows: the first status in `preference` wins (a done run over a planned
    one, then missed); None when no row has one of those statuses."""
    for status in preference:
        for row in rows:
            if row["status"] == status:
                return row
    return None


def _step_minutes(steps: list[dict]) -> float:
    """Total minutes of coros-mcp steps, counting a repeat group ({"repeat": n, "steps": [...]}) n times."""
    total = 0
    for step in steps:
        if "repeat" in step:
            if type(step["repeat"]) is not int or step["repeat"] < 0:
                raise ValueError("repeat must be a whole number")
            total += step["repeat"] * _step_minutes(step["steps"])
        else:
            total += step["duration_minutes"]
    return total


def parse_steps(steps_json) -> tuple[list[dict], float] | None:
    """The coros-mcp step list and its total minutes, or None if it's missing, unparseable or zero minutes long."""
    try:
        steps = json.loads(steps_json)
        minutes = _step_minutes(steps)
    except (TypeError, ValueError, KeyError):
        return None
    return (steps, minutes) if isinstance(steps, list) and minutes > 0 else None


def planned_minutes(row: dict) -> float | None:
    """A planned workout's minutes: its steps' total, else `planned_duration_s`, else None."""
    parsed = parse_steps(row.get("steps_json"))
    if parsed is not None:
        return parsed[1]
    seconds = row.get("planned_duration_s")
    return seconds / 60 if seconds else None
