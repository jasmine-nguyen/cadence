"""The Workout Detail reply: one of her plan's runs, with its watch steps as display blocks. Read-only.

Imports only the database and the workout readers, so the app server's cold start stays free of COROS and Claude.
"""

from datetime import date

from backend.db import Database
from backend.planned_workouts import parse_steps, plan_week_number, planned_minutes
from backend.workout_steps import step_blocks

_WORKOUT_SQL = (
    "SELECT w.id, w.title, w.scheduled_date, w.session_type, w.status, w.skip_reason, w.steps_json,"
    " w.planned_duration_s, w.planned_distance_km, p.start_date, p.weeks_total, p.status AS plan_status"
    " FROM workouts w JOIN plans p ON p.id = w.plan_id"
    " WHERE w.id = ? AND w.user_id = ? AND w.plan_id IS NOT NULL"
    " AND w.status IN ('planned', 'done', 'missed', 'skipped')"
)


def _can_skip(row: dict, today: date) -> bool:
    """Only a planned run of an active plan, today or later, can be skipped."""
    return row["status"] == "planned" and row["plan_status"] == "active" and row["scheduled_date"] >= today.isoformat()


def build_workout(database: Database, user_id: str, workout_id: str, today: date) -> dict | None:
    """The run's reply, its blocks rebuilt from the steps sent to COROS. None for a replaced, unplanned, unknown or
    other user's run."""
    rows = database.execute(_WORKOUT_SQL, (workout_id, user_id))
    if not rows:
        return None
    row = rows[0]
    minutes = planned_minutes(row)
    parsed = parse_steps(row["steps_json"])
    week = plan_week_number(row["start_date"], row["weeks_total"], date.fromisoformat(row["scheduled_date"]))
    return {
        "id": row["id"],
        "title": row["title"],
        "date": row["scheduled_date"],
        "sessionType": row["session_type"],
        "status": row["status"],
        "skipReason": row["skip_reason"],
        "minutes": round(minutes) if minutes is not None else None,
        "distanceKm": row["planned_distance_km"],
        "week": {"number": week, "total": row["weeks_total"]},
        "canSkip": _can_skip(row, today),
        "blocks": step_blocks(parsed[0]) if parsed else [],
    }
